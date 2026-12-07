#!/usr/bin/env bash
# Respaldo nocturno de la base de un cliente, para correr en su VPS (timer de systemd). Plan: docs/respaldos.md.
#
#   respaldar.sh [ARCHIVO_DE_CONFIG]        (o RESPALDO_CONFIG)
#
# La config es un archivo de variables con permisos 600 (ver ejemplo.env). Ningun secreto viaja por la linea de
# comandos: la contrasena de Postgres va en PGPASSWORD, la de rclone en su config o en RCLONE_CONFIG_*, la URL de
# Healthchecks por stdin de curl.
#
# Flujo: candado -> ping /start -> snapshot exportado y conteos -> pg_dump -Fc --snapshot -> pg_restore --list ->
# cifrado con age (solo llaves publicas) -> rclone copyto + verificar tamano y hash -> manifiesto -> archivos y
# volumenes (opcional, tambien cifrados) -> alarma de caida de tamano -> ping de exito. Nunca borra nada remoto: la
# retencion la pone el bucket.
#
# Contrato con djangom.despliegue (capa 2): <base>-<AAAAMMDDTHHMMSSZ>.dump.age y, al lado, <base>-<...>.json con
# el manifiesto; los mismos pings de Healthchecks (<url>/start, <url>, <url>/fail con el motivo en el cuerpo).
#
# Salidas: 0 bien; 1 fallo (con /fail); 2 config invalida (con /fail si ya hay URL); 75 otra corrida en curso (sin
# ping, porque la otra sigue viva).
#
# RESPALDO_SIN_DOCKER=1 usa pg_dump, psql y pg_restore del PATH en vez de `docker run postgres:17`. Es solo para
# las pruebas (tests/test_respaldo_vps.py): en una VPS se queda sin definir para no depender de la version instalada.

set -Eeuo pipefail
umask 077
# El tar de macOS mete los atributos extendidos como archivos ._* (solo pasa en las pruebas; GNU tar lo ignora).
export COPYFILE_DISABLE=1
trap '' PIPE

NOTIFICAR=0
TENGO_LOCK=0
MOTIVO=""
ULTLINEA=""
TMP=""
PSQL_PID=""
SESION_NOMBRE=""
ESTADO=""
trap 'ULTLINEA=$LINENO' ERR

log() { printf '%s respaldar[%s]: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${RESPALDO_BASE:-?}" "$*" >&2; }

fallar() {
  MOTIVO="$*"
  log "FALLO: $MOTIVO"
  exit 1
}

config_invalida() {
  MOTIVO="config invalida: $*"
  log "FALLO: $MOTIVO"
  exit 2
}

# curl -K - lee la URL por stdin: la URL de Healthchecks es un secreto y no debe verse en `ps`.
ping() {
  local sufijo="$1" cuerpo="${2:-}"
  [ -n "${RESPALDO_HC_URL:-}" ] || return 0
  cuerpo=$(printf '%s' "$cuerpo" | tr '\n\r' '  ' | tr -d '\042\134' | cut -c1-900)
  {
    printf 'url = "%s%s"\nmax-time = 15\nretry = 3\nsilent\nshow-error\nfail\n' "${RESPALDO_HC_URL%/}" "$sufijo"
    if [ -n "$cuerpo" ]; then printf 'data = "%s"\n' "$cuerpo"; fi
  } | curl -K - >/dev/null || log "aviso: no se pudo mandar el ping $sufijo"
  return 0
}

sha256_stdin() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d' ' -f1; else shasum -a 256 | cut -d' ' -f1; fi
}
tamano() { wc -c <"$1" | tr -d ' '; }

# Postgres: en una VPS corre dentro de postgres:17 (los datos viajan por stdin/stdout, sin montar nada).
pg() {
  if [ -n "${RESPALDO_SIN_DOCKER:-}" ]; then
    "$@"
  else
    docker run --rm -i ${PG_NOMBRE:+--name "$PG_NOMBRE"} ${RESPALDO_RED:+--network "$RESPALDO_RED"} \
      -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE -e PGSSLMODE \
      "${RESPALDO_IMAGEN:-postgres:17}" "$@"
  fi
}

# Una sesion de psql que sigue abierta mientras corre pg_dump: sostiene la transaccion cuyo snapshot se exporta.
sesion_abrir() {
  mkfifo "$TMP/in"
  : >"$TMP/out"
  : >"$TMP/err"
  # El pid solo no basta: un contenedor que quedo de una corrida matada con SIGKILL chocaria con el mismo pid reusado.
  SESION_NOMBRE="respaldo-$RESPALDO_BASE-$$-$TS-sesion"
  PG_NOMBRE="$SESION_NOMBRE" pg psql -X -q -A -t -w -v ON_ERROR_STOP=1 <"$TMP/in" >"$TMP/out" 2>"$TMP/err" &
  PSQL_PID=$!
  exec 9>"$TMP/in"
  FIN=0
  OFFSET=0
}

# Deja el resultado en $RES. No se llama dentro de $(...): FIN y OFFSET tienen que sobrevivir.
consulta() {
  local n limite=$((SECONDS + CONSULTA_SEG))
  FIN=$((FIN + 1))
  kill -0 "$PSQL_PID" 2>/dev/null || fallar "la sesion de psql termino: $(head -c 300 "$TMP/err")"
  printf '%s\n\\echo @@FIN%d@@\n' "$1" "$FIN" >&9 || fallar "no se pudo escribir en la sesion de psql"
  until grep -q "^@@FIN$FIN@@\$" "$TMP/out"; do
    kill -0 "$PSQL_PID" 2>/dev/null || fallar "la sesion de psql termino: $(head -c 300 "$TMP/err")"
    [ "$SECONDS" -lt "$limite" ] || fallar "la consulta tardo mas de $CONSULTA_SEG s (RESPALDO_CONSULTA_SEG)"
    sleep 0.1
  done
  n=$(grep -n "^@@FIN$FIN@@\$" "$TMP/out" | cut -d: -f1)
  RES=$(sed -n "$((OFFSET + 1)),$((n - 1))p" "$TMP/out")
  OFFSET=$n
}

# Con \\q y EOF psql sale solo. Si sigue vivo (una consulta colgada), $! es el subshell de la funcion pg: matarlo deja
# huerfano a su hijo con la conexion y la transaccion abiertas. Se mata lo que la tiene: el contenedor o el psql hijo.
sesion_cerrar() {
  local i=0
  [ -n "$PSQL_PID" ] || return 0
  printf '\\q\n' >&9 2>/dev/null || true
  { exec 9>&-; } 2>/dev/null || true
  while kill -0 "$PSQL_PID" 2>/dev/null && [ "$i" -lt 30 ]; do
    sleep 0.1
    i=$((i + 1))
  done
  if kill -0 "$PSQL_PID" 2>/dev/null; then
    if [ -z "${RESPALDO_SIN_DOCKER:-}" ]; then docker rm -f "$SESION_NOMBRE" >/dev/null 2>&1 || true; fi
    pkill -P "$PSQL_PID" 2>/dev/null || true
    kill "$PSQL_PID" 2>/dev/null || true
  fi
  wait "$PSQL_PID" 2>/dev/null || true
  PSQL_PID=""
}

adquirir_lock() {
  local dir="$ESTADO/lock" otro
  if ! mkdir "$dir" 2>/dev/null; then
    otro=$(cat "$dir/pid" 2>/dev/null || true)
    if [ -n "$otro" ] && ! kill -0 "$otro" 2>/dev/null; then
      log "candado huerfano del proceso $otro: se recupera"
      rm -rf "$dir"
      mkdir "$dir" 2>/dev/null || { log "otra corrida tomo el candado"; NOTIFICAR=0; exit 75; }
    else
      log "ya hay una corrida en curso (${otro:-pid desconocido}); esta sale sin hacer nada"
      NOTIFICAR=0
      exit 75
    fi
  fi
  TENGO_LOCK=1
  echo $$ >"$dir/pid"
}

terminar() {
  local rc=$?
  trap - EXIT ERR
  sesion_cerrar
  [ -z "$TMP" ] || rm -rf "$TMP"
  if [ "$rc" -ne 0 ] && [ "$NOTIFICAR" = 1 ]; then
    ping /fail "${MOTIVO:-fallo inesperado (linea ${ULTLINEA:-?}, codigo $rc)}"
  fi
  if [ "$TENGO_LOCK" = 1 ]; then rm -rf "$ESTADO/lock"; fi
  exit "$rc"
}
trap terminar EXIT
# systemd manda SIGTERM a todo el grupo (TimeoutStartSec, stop, apagado): sin trampa propia, bash corre el EXIT con el
# codigo de la senal pero sin motivo, y la corrida cortada no siempre llegaba a avisar /fail.
trap 'MOTIVO="interrumpido por SIGTERM"; exit 143' TERM
trap 'MOTIVO="interrumpido por SIGINT"; exit 130' INT
trap 'MOTIVO="interrumpido por SIGHUP"; exit 129' HUP

# La config se lee como datos, nunca como shell: un $, una comilla invertida o $(...) en una contrasena llegan tal
# cual y nada se ejecuta. Cada linea es NOMBRE=valor, con el valor opcionalmente entre comillas dobles o simples (se
# quitan sin interpretar nada); las vacias y las que empiezan con # se saltan. Una linea invalida no aborta aqui: se
# anota para fallar despues de saber si hay URL de Healthchecks, y asi avisar /fail.
cargar_config() {
  local linea clave valor n=0
  ERROR_CONFIG=""
  while IFS= read -r linea || [ -n "$linea" ]; do
    n=$((n + 1))
    linea="${linea%$'\r'}"
    linea="${linea#"${linea%%[![:space:]]*}"}"
    linea="${linea%"${linea##*[![:space:]]}"}"
    case $linea in "" | "#"*) continue ;; esac
    clave="${linea%%=*}"
    valor="${linea#*=}"
    case $clave in
      "$linea" | "" | [!A-Za-z_]* | *[!A-Za-z0-9_]*)
        ERROR_CONFIG="${ERROR_CONFIG:-la linea $n de $CONFIG no es NOMBRE=valor}"
        continue
        ;;
    esac
    case $valor in \"*\" | \'*\') valor="${valor:1:${#valor}-2}" ;; esac
    export "$clave=$valor"
  done <"$CONFIG"
}

# Confirma en el remoto el tamano y el hash de lo recien subido. Si el backend no da sha256, baja el objeto.
verificar_remoto() {
  local local_f="$1" remoto="$2" tam_l tam_r hash_l hash_r
  tam_l=$(tamano "$local_f")
  tam_r=$(rclone size --json "$remoto" | grep -o '"bytes": *[0-9]*' | grep -o '[0-9]*$') || return 1
  [ "$tam_r" = "$tam_l" ] || { log "tamano remoto $tam_r distinto de $tam_l en $remoto"; return 1; }
  hash_l=$(sha256_stdin <"$local_f")
  hash_r=$(rclone hashsum sha256 "$remoto" 2>/dev/null | awk '{print $1}' | head -1 || true)
  case $hash_r in
    *[!0-9a-f]* | "") hash_r=$(rclone cat "$remoto" | sha256_stdin) ;;
  esac
  [ "${#hash_r}" = 64 ] || { log "no se pudo obtener el hash remoto de $remoto"; return 1; }
  [ "$hash_r" = "$hash_l" ] || { log "hash remoto distinto en $remoto"; return 1; }
}

leer_epoch() {
  local v
  v=$(cat "$1" 2>/dev/null || true)
  case $v in "" | *[!0-9]*) v=0 ;; esac
  printf '%s' "$v"
}
guardar_epoch() { printf '%s\n' "$2" >"$1.nuevo" && mv -f "$1.nuevo" "$1"; }
iso_de() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -r "$1" +%Y-%m-%dT%H:%M:%SZ; }
numero_json() { printf '%s' "$1" | grep -o "\"$2\": *[0-9]*" | grep -o '[0-9]*$'; }

subir() {
  local local_f="$1" remoto="$2" ya
  ya=$(rclone lsf --files-only "$remoto" 2>/dev/null || true)
  [ -z "$ya" ] || fallar "ya existe $remoto: no se sobreescribe un respaldo"
  rclone copyto "$local_f" "$remoto" || fallar "fallo la subida de $remoto"
  verificar_remoto "$local_f" "$remoto" || fallar "la verificacion remota de $remoto fallo"
}

# Archivos de un origen rclone: un tar cifrado con age por corrida en <remoto>/archivos/<nombre>/, completo si no hay
# uno de los ultimos COMPLETO_DIAS dias e incremental (lo modificado desde la ultima pieza subida) si lo hay. El
# estado (archivos-<nombre>.completo y .ultima, segundos epoch del inicio de la corrida) solo avanza tras subir y
# verificar una pieza; una corrida sin cambios no lo mueve, para que el «desde» de cada incremental sea siempre el
# «creado» de la pieza anterior menos el margen y restaurar.sh pueda comprobar que la cadena no tiene huecos. El margen
# cubre la diferencia entre el reloj de la VPS y el del origen: repetir un archivo en dos incrementales no estorba,
# perderlo si. El arbol en claro vive solo en $TMP y se borra al cifrarlo. La lista de rutas lleva nombres de archivo
# (datos personales): viaja cifrada en <pieza>.rutas.age y el manifiesto en claro solo trae su tamano y su sha256.
respaldar_archivos() {
  local nombre="$1" origen="$2" ahora completo ultima tipo desde=null datos bytes cuenta libre necesita arbol rutas
  local archivo cifrado lista manifiesto tam sha tam_rutas sha_rutas filtro=()
  ahora=$(date -u +%s)
  completo=$(leer_epoch "$ESTADO/archivos-$nombre.completo")
  ultima=$(leer_epoch "$ESTADO/archivos-$nombre.ultima")
  if [ "$completo" -eq 0 ] || [ "$ultima" -eq 0 ] || [ "$ultima" -gt "$ahora" ] ||
    [ $((ahora - completo)) -ge $((COMPLETO_DIAS * 86400)) ]; then
    tipo=completo
  else
    tipo=incremental
    filtro=(--max-age "$((ahora - ultima + MARGEN_ARCHIVOS_SEG))s")
    desde="\"$(iso_de $((ultima - MARGEN_ARCHIVOS_SEG)))\""
  fi
  datos=$(rclone size --json ${filtro[@]+"${filtro[@]}"} "$origen") || fallar "no se pudo medir el origen de archivos $nombre"
  bytes=$(numero_json "$datos" bytes) || fallar "rclone size ilegible para $nombre"
  cuenta=$(numero_json "$datos" count) || fallar "rclone size ilegible para $nombre"
  if [ "$tipo" = incremental ] && [ "$cuenta" -eq 0 ]; then
    log "archivos $nombre: sin cambios"
    return 0
  fi
  # Caben el arbol bajado y su tar cifrado a la vez (mas las cabeceras de tar y un MiB de holgura).
  libre=$(df -Pk "$TMP" | awk 'NR == 2 {print $4}')
  case $libre in "" | *[!0-9]*) fallar "no se pudo medir el espacio libre en $TMP" ;; esac
  necesita=$((2 * bytes + 1024 * cuenta + 1048576))
  [ $((libre * 1024)) -ge "$necesita" ] ||
    fallar "sin espacio para los archivos $nombre ($tipo): hacen falta $necesita bytes en $TMP y hay $((libre * 1024))"
  arbol="$TMP/arch-$nombre"
  mkdir "$arbol"
  rclone copy ${filtro[@]+"${filtro[@]}"} "$origen" "$arbol" || fallar "no se pudieron bajar los archivos $nombre"
  rutas=$(rclone lsjson -R --files-only --no-mimetype --no-modtime "$arbol") || fallar "no se pudo listar $nombre"
  # lsjson da un objeto por linea (los saltos de linea de un nombre van escapados): contar lineas es contar archivos.
  cuenta=$(printf '%s\n' "$rutas" | grep -c '^{' || true)
  archivo="$RESPALDO_BASE-$TS-$tipo"
  cifrado="$TMP/$archivo.tar.age"
  tar -C "$arbol" -cf - . | age "${AGE_ARGS[@]}" -o "$cifrado" || fallar "fallo el tar cifrado de los archivos $nombre"
  rm -rf "$arbol"
  lista="$TMP/$archivo.rutas.age"
  printf '%s\n' "$rutas" | age "${AGE_ARGS[@]}" -o "$lista" || fallar "no se pudo cifrar la lista de rutas de $nombre"
  tam=$(tamano "$cifrado")
  sha=$(sha256_stdin <"$cifrado")
  tam_rutas=$(tamano "$lista")
  sha_rutas=$(sha256_stdin <"$lista")
  manifiesto="$TMP/$archivo.json"
  printf '{"manifiesto_version": 1, "base": "%s", "nombre": "%s", "tipo": "%s", "creado": "%s", "desde": %s, "archivo": "%s.tar.age", "archivos": %s, "tamano_bytes": %s, "sha256": "%s", "rutas_archivo": "%s.rutas.age", "rutas_tamano_bytes": %s, "rutas_sha256": "%s"}\n' \
    "$RESPALDO_BASE" "$nombre" "$tipo" "$(iso_de "$ahora")" "$desde" "$archivo" "$cuenta" "$tam" "$sha" "$archivo" "$tam_rutas" "$sha_rutas" >"$manifiesto"
  # El manifiesto va al final: sin el, restaurar.sh no ve la pieza.
  subir "$cifrado" "$REMOTO/archivos/$nombre/$archivo.tar.age"
  subir "$lista" "$REMOTO/archivos/$nombre/$archivo.rutas.age"
  subir "$manifiesto" "$REMOTO/archivos/$nombre/$archivo.json"
  rm -f "$cifrado" "$lista" "$manifiesto"
  guardar_epoch "$ESTADO/archivos-$nombre.ultima" "$ahora" || fallar "no se pudo guardar el estado de $nombre"
  if [ "$tipo" = completo ]; then
    guardar_epoch "$ESTADO/archivos-$nombre.completo" "$ahora" || fallar "no se pudo guardar el estado de $nombre"
  fi
  log "archivos $nombre: $tipo con $cuenta archivos ($tam bytes)"
}

# --- config -----------------------------------------------------------------------------------------------------
CONFIG="${1:-${RESPALDO_CONFIG:-}}"
[ -n "$CONFIG" ] || config_invalida "falta el archivo de config (argumento o RESPALDO_CONFIG)"
[ -f "$CONFIG" ] || config_invalida "no existe $CONFIG"
PERMISOS=$(stat -c %a "$CONFIG" 2>/dev/null || stat -f %Lp "$CONFIG")
case $PERMISOS in 600 | 400) ;; *) config_invalida "$CONFIG tiene permisos $PERMISOS y debe ser 600" ;; esac

cargar_config
[ -z "${RESPALDO_HC_URL:-}" ] || NOTIFICAR=1
[ -z "$ERROR_CONFIG" ] || config_invalida "$ERROR_CONFIG"
for v in RESPALDO_BASE PGHOST PGUSER PGDATABASE RESPALDO_REMOTO; do
  [ -n "${!v:-}" ] || config_invalida "falta $v"
done
case $RESPALDO_BASE in
  [A-Za-z0-9]*) ;;
  *) config_invalida "RESPALDO_BASE debe empezar con letra o numero" ;;
esac
case $RESPALDO_BASE in
  *[!A-Za-z0-9_-]*) config_invalida "RESPALDO_BASE solo admite letras, numeros, guion y guion bajo" ;;
esac

AGE_ARGS=()
for k in ${RESPALDO_AGE_LLAVES:-}; do
  case $k in
    age1*) AGE_ARGS+=(-r "$k") ;;
    *) config_invalida "RESPALDO_AGE_LLAVES solo admite llaves publicas age1... (nunca una identidad secreta)" ;;
  esac
done
if [ -n "${RESPALDO_AGE_ARCHIVO:-}" ]; then
  [ -f "$RESPALDO_AGE_ARCHIVO" ] || config_invalida "no existe RESPALDO_AGE_ARCHIVO"
  if grep -q 'AGE-SECRET-KEY' "$RESPALDO_AGE_ARCHIVO"; then config_invalida "RESPALDO_AGE_ARCHIVO trae una llave secreta"; fi
  AGE_ARGS+=(-R "$RESPALDO_AGE_ARCHIVO")
fi
[ "${#AGE_ARGS[@]}" -gt 0 ] || config_invalida "falta RESPALDO_AGE_LLAVES o RESPALDO_AGE_ARCHIVO"

CAIDA_PCT="${RESPALDO_CAIDA_PCT:-30}"
case $CAIDA_PCT in "" | *[!0-9]*) config_invalida "RESPALDO_CAIDA_PCT debe ser un entero" ;; esac
CONSULTA_SEG="${RESPALDO_CONSULTA_SEG:-1800}"
case $CONSULTA_SEG in "" | *[!0-9]* | 0*) config_invalida "RESPALDO_CONSULTA_SEG debe ser un entero de segundos mayor que 0" ;; esac
COMPLETO_DIAS="${RESPALDO_ARCHIVOS_COMPLETO_DIAS:-7}"
case $COMPLETO_DIAS in "" | *[!0-9]* | 0*) config_invalida "RESPALDO_ARCHIVOS_COMPLETO_DIAS debe ser un entero de dias mayor que 0" ;; esac
MARGEN_ARCHIVOS_SEG=3600
for par in ${RESPALDO_ARCHIVOS:-} ${RESPALDO_VOLUMENES:-}; do
  case $par in
    [A-Za-z0-9]*=?*) ;;
    *) config_invalida "'$par' debe ser nombre=origen" ;;
  esac
done
# El nombre va en rutas remotas y en el estado; volumenes es la carpeta de RESPALDO_VOLUMENES.
for par in ${RESPALDO_ARCHIVOS:-}; do
  case ${par%%=*} in
    *[!A-Za-z0-9_-]* | volumenes) config_invalida "'${par%%=*}' no sirve de nombre de archivos (letras, numeros, - y _; no volumenes)" ;;
  esac
done

ESTADO="${RESPALDO_ESTADO:-/var/lib/respaldo-vps/$RESPALDO_BASE}"
mkdir -p "$ESTADO" || config_invalida "no se pudo crear $ESTADO"
chmod 700 "$ESTADO"

adquirir_lock
# Un SIGKILL (TimeoutStopSec, OOM) no deja correr ningun trap: con el candado en la mano, todo tmp.* es de una corrida
# muerta y puede traer un volcado completo sin cifrar.
rm -rf "$ESTADO"/tmp.*
TMP="$ESTADO/tmp.$$"
mkdir "$TMP"
# Lo mismo con el contenedor de la sesion: el de una corrida muerta sostiene su conexion y su transaccion abiertas. El
# patron exacto (pid y marca de tiempo) evita tocar el de otra base cuyo nombre empiece igual (cliente y cliente-2).
if [ -z "${RESPALDO_SIN_DOCKER:-}" ]; then
  for c in $(docker ps -a --filter "name=^respaldo-$RESPALDO_BASE-" --format '{{.Names}}' 2>/dev/null || true); do
    if printf '%s\n' "$c" | grep -Eq "^respaldo-$RESPALDO_BASE-[0-9]+-[0-9]{8}T[0-9]{6}Z-sesion\$"; then
      log "contenedor huerfano $c de una corrida muerta: se borra"
      docker rm -f "$c" >/dev/null 2>&1 || true
    fi
  done
fi

# --- corrida ----------------------------------------------------------------------------------------------------
TS=$(date -u +%Y%m%dT%H%M%SZ)
NOMBRE="$RESPALDO_BASE-$TS"
REMOTO="${RESPALDO_REMOTO%/}"
log "inicio $NOMBRE"
ping /start

pg psql -X -q -A -t -w -c 'select 1' </dev/null >/dev/null 2>"$TMP/err" || fallar "base inalcanzable: $(head -c 300 "$TMP/err")"

sesion_abrir
# El servidor corta por su lado la consulta que pase del tope: aunque muera el cliente, no sigue contando en producción.
consulta "SET statement_timeout = '${CONSULTA_SEG}s';"
# La sesion queda inactiva dentro de la transaccion mientras corre pg_dump: un idle_in_transaction_session_timeout del
# servidor, la base o el rol (Supabase lo pone por rol) la mataria y pg_dump fallaria con «snapshot does not exist».
consulta "SET idle_in_transaction_session_timeout = 0;"
consulta "BEGIN ISOLATION LEVEL REPEATABLE READ;"
consulta "SELECT pg_export_snapshot();"
SNAP="$RES"
case $SNAP in "" | *[!0-9A-F-]*) fallar "snapshot invalido: '$SNAP'" ;; esac

consulta "SELECT json_build_object('version_postgres', current_setting('server_version'), 'extensiones', (SELECT coalesce(json_agg(json_build_object('nombre', extname, 'version', extversion) ORDER BY extname), '[]'::json) FROM pg_extension), 'tamano_base_bytes', pg_database_size(current_database()), 'tablas', (SELECT coalesce(json_object_agg(n, (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %s', n), false, true, '')))[1]::text::bigint ORDER BY n), '{}'::json) FROM (SELECT format('%I.%I', schemaname, tablename) AS n FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') AND schemaname !~ '^pg_(toast|temp_)') t));"
FRAGMENTO="$RES"
case $FRAGMENTO in "{"*"}") ;; *) fallar "manifiesto de la base ilegible" ;; esac

VOLCADO="$TMP/volcado.dump"
pg pg_dump -Fc -w --snapshot="$SNAP" >"$VOLCADO" 2>"$TMP/err" || fallar "pg_dump fallo: $(head -c 300 "$TMP/err")"
sesion_cerrar

pg pg_restore --list <"$VOLCADO" >/dev/null 2>"$TMP/err" || fallar "el volcado no pasa pg_restore --list: $(head -c 300 "$TMP/err")"
TAM_VOLCADO=$(tamano "$VOLCADO")
[ "$TAM_VOLCADO" -gt 0 ] || fallar "el volcado salio vacio"
SHA_VOLCADO=$(sha256_stdin <"$VOLCADO")

CIFRADO="$TMP/$NOMBRE.dump.age"
age "${AGE_ARGS[@]}" -o "$CIFRADO" "$VOLCADO" || fallar "age no pudo cifrar"
rm -f "$VOLCADO"
TAM=$(tamano "$CIFRADO")
SHA=$(sha256_stdin <"$CIFRADO")

# El manifiesto es el JSON de la base con los datos del archivo pegados al final (sin depender de jq ni de python).
MANIFIESTO="$TMP/$NOMBRE.json"
printf '%s, "manifiesto_version": 1, "base": "%s", "creado": "%s", "archivo": "%s.dump.age", "tamano_bytes": %s, "sha256": "%s", "tamano_volcado_bytes": %s, "sha256_volcado": "%s"}\n' \
  "${FRAGMENTO%\}}" "$RESPALDO_BASE" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$NOMBRE" "$TAM" "$SHA" "$TAM_VOLCADO" "$SHA_VOLCADO" >"$MANIFIESTO"

subir "$CIFRADO" "$REMOTO/$NOMBRE.dump.age"
subir "$MANIFIESTO" "$REMOTO/$NOMBRE.json"
log "subido $NOMBRE ($TAM bytes)"

# Archivos: un borrado en el origen no llega al respaldo (el archivo sigue en los tar anteriores).
for par in ${RESPALDO_ARCHIVOS:-}; do
  respaldar_archivos "${par%%=*}" "${par#*=}"
done
for par in ${RESPALDO_VOLUMENES:-}; do
  vol="${par%%=*}"
  [ -d "${par#*=}" ] || fallar "no existe el volumen ${par#*=}"
  tar -C "${par#*=}" -cf - . | age "${AGE_ARGS[@]}" -o "$TMP/vol-$vol.tar.age" || fallar "fallo el tar cifrado de $vol"
  subir "$TMP/vol-$vol.tar.age" "$REMOTO/archivos/volumenes/$RESPALDO_BASE-vol-$vol-$TS.tar.age"
  rm -f "$TMP/vol-$vol.tar.age"
done

# Alarma de caida: se compara con la corrida anterior y se guarda el nuevo tamano antes de avisar, para que la
# alarma suene una vez y no cada noche si la base de veras se achico.
if [ -f "$ESTADO/ultimo_tamano" ]; then
  PREVIO=$(cat "$ESTADO/ultimo_tamano")
  case $PREVIO in "" | *[!0-9]*) PREVIO=0 ;; esac
else
  PREVIO=0
fi
echo "$TAM" >"$ESTADO/ultimo_tamano"
if [ "$PREVIO" -gt 0 ] && [ $((TAM * 100)) -lt $((PREVIO * (100 - CAIDA_PCT))) ]; then
  fallar "el respaldo cayo de $PREVIO a $TAM bytes (umbral $CAIDA_PCT %); quedo subido como $NOMBRE"
fi

NOTIFICAR=0
ping ""
log "listo $NOMBRE"
