#!/usr/bin/env bash
# Restaura en la Mac el ultimo respaldo de un cliente (o uno dado) y comprueba que cuadre. Es la restauracion por
# rotacion de docs/respaldos.md: la unica que tiene la llave privada de age.
#
#   restaurar.sh <cliente> [--respaldo NOMBRE] [--base-local NOMBRE] [--identidad ARCHIVO] [--borrar]
#                          [--tolerar-errores]
#   restaurar.sh <cliente> --archivos NOMBRE [--hasta AAAAMMDDTHHMMSSZ] [--destino CARPETA] [--identidad ARCHIVO]
#
# Pasos: baja el .dump.age y su .json -> tamano y sha256 contra el manifiesto -> descifra -> sha256 del volcado ->
# createdb + pg_restore en una base local nueva -> compara el conteo de cada tabla del manifiesto.
# Sale 0 solo si todo cuadra; 1 si algo no; 2 por uso o config invalida. Con --borrar tira la base local al terminar
# bien (para la rotacion mensual); sin ella la deja para inspeccionarla. Si algo falla, la deja siempre.
#
# Lee RESPALDO_BASE y RESPALDO_REMOTO de ~/.config/hatch-respaldos/<cliente>.env (HATCH_RESPALDOS_DIR). El remoto
# se lee con el rclone de la Mac (RESTAURAR_RCLONE_CONFIG o el default), con una llave de lectura. La llave privada
# es RESPALDO_IDENTIDAD o <dir>/llave-age.txt. Postgres local: las variables PG* de siempre; pg_restore 17 o mas.
# --tolerar-errores acepta los avisos de pg_restore (roles o extensiones de Supabase que no existen en local): los
# conteos siguen mandando, salvo los de tablas que no llegaron a crearse y son de un esquema gestionado por Supabase
# (RESTAURAR_ESQUEMAS_TOLERADOS, en el entorno o en el .env; separados por espacio o coma), que se listan. Una tabla
# que falta de cualquier otro esquema (public, el de la app) falla igual.
#
# --archivos reconstruye un par de RESPALDO_ARCHIVOS al momento --hasta (por defecto, el ultimo respaldo): el ultimo
# completo valido hasta ese momento y los incrementales que le siguen, cada uno verificado contra su manifiesto
# (tamano y sha256 del tar y de su lista de rutas cifrada, y que el tar traiga justo esas rutas), extraidos en orden en
# una carpeta local nueva (--destino, por defecto ./restaura_archivos_<base>_<nombre>_<marca>). Una pieza rota (que el
# bloqueo de objetos de B2 no deja borrar) se salta con un aviso si la siguiente la cubre; si queda un hueco, falla. Al
# final el arbol tiene que traer justo las rutas y tamanos de las listas. Si algo falla, la carpeta se queda.
set -Eeuo pipefail
umask 077

uso() {
  echo "uso: restaurar.sh <cliente> [--respaldo NOMBRE] [--base-local NOMBRE] [--identidad ARCHIVO] [--borrar] [--tolerar-errores]" >&2
  echo "     restaurar.sh <cliente> --archivos NOMBRE [--hasta AAAAMMDDTHHMMSSZ] [--destino CARPETA] [--identidad ARCHIVO]" >&2
  exit 2
}
fallo() { echo "restaurar: FALLO: $*" >&2; exit 1; }
invalido() { echo "restaurar: $*" >&2; exit 2; }

[ "$#" -ge 1 ] || uso
CLIENTE="$1"
shift
RESPALDO=""
BASE_LOCAL=""
BORRAR=0
TOLERAR=0
ARCHIVOS=""
HASTA=""
DESTINO=""
IDENTIDAD="${RESPALDO_IDENTIDAD:-}"
while [ "$#" -gt 0 ]; do
  case $1 in
    --respaldo) [ "$#" -ge 2 ] || uso; RESPALDO="$2"; shift 2 ;;
    --base-local) [ "$#" -ge 2 ] || uso; BASE_LOCAL="$2"; shift 2 ;;
    --identidad) [ "$#" -ge 2 ] || uso; IDENTIDAD="$2"; shift 2 ;;
    --borrar) BORRAR=1; shift ;;
    --tolerar-errores) TOLERAR=1; shift ;;
    --archivos) [ "$#" -ge 2 ] || uso; ARCHIVOS="$2"; shift 2 ;;
    --hasta) [ "$#" -ge 2 ] || uso; HASTA="$2"; shift 2 ;;
    --destino) [ "$#" -ge 2 ] || uso; DESTINO="$2"; shift 2 ;;
    *) uso ;;
  esac
done
case $CLIENTE in
  "" | [!A-Za-z0-9]* | *[!A-Za-z0-9_-]*) invalido "cliente invalido" ;;
esac
if [ -n "$ARCHIVOS" ]; then
  case $ARCHIVOS in "" | [!A-Za-z0-9]* | *[!A-Za-z0-9_-]*) invalido "nombre de archivos invalido" ;; esac
  case $HASTA in "" | [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;; *) invalido "--hasta va como AAAAMMDDTHHMMSSZ" ;; esac
  if [ -n "$RESPALDO$BASE_LOCAL" ] || [ "$BORRAR$TOLERAR" != 00 ]; then
    invalido "--archivos no se combina con las opciones de la base"
  fi
elif [ -n "$HASTA$DESTINO" ]; then
  invalido "--hasta y --destino solo van con --archivos"
fi

DIR="${HATCH_RESPALDOS_DIR:-$HOME/.config/hatch-respaldos}"
ENV="$DIR/$CLIENTE.env"
[ -f "$ENV" ] || invalido "no existe $ENV"
IDENTIDAD="${IDENTIDAD:-$DIR/llave-age.txt}"
[ -f "$IDENTIDAD" ] || invalido "no existe la llave privada $IDENTIDAD"
grep -q 'AGE-SECRET-KEY' "$IDENTIDAD" || invalido "$IDENTIDAD no trae una llave secreta de age"
command -v python3 >/dev/null 2>&1 || invalido "falta python3"
if [ -n "$ARCHIVOS" ]; then BINARIOS="age rclone"; else BINARIOS="age rclone pg_restore psql createdb dropdb"; fi
for b in $BINARIOS; do
  command -v "$b" >/dev/null 2>&1 || invalido "falta $b"
done

# El .env es de la VPS: solo se toman dos valores, para que sus PG* no apunten los clientes locales a la base remota.
# Se lee como datos, igual que en respaldar.sh (NOMBRE=valor, comillas opcionales): nada se expande ni se ejecuta.
valor_env() {
  local linea v=""
  while IFS= read -r linea || [ -n "$linea" ]; do
    linea="${linea%$'\r'}"
    linea="${linea#"${linea%%[![:space:]]*}"}"
    linea="${linea%"${linea##*[![:space:]]}"}"
    case $linea in "$1="*) v="${linea#*=}" ;; esac
  done <"$ENV"
  case $v in \"*\" | \'*\') v="${v:1:${#v}-2}" ;; esac
  printf '%s' "$v"
}
BASE=$(valor_env RESPALDO_BASE)
REMOTO=$(valor_env RESPALDO_REMOTO)
[ -n "$BASE" ] && [ -n "$REMOTO" ] || invalido "$ENV no trae RESPALDO_BASE y RESPALDO_REMOTO"
REMOTO="${REMOTO%/}"
# Los esquemas que Supabase gestiona y que no viajan a un Postgres comun: solo una tabla de estos puede faltar.
TOLERADOS_DEFECTO="auth storage realtime supabase_functions supabase_migrations graphql graphql_public vault pgsodium net extensions cron pgbouncer"
TOLERADOS="${RESTAURAR_ESQUEMAS_TOLERADOS:-$(valor_env RESTAURAR_ESQUEMAS_TOLERADOS)}"
TOLERADOS=" $(printf '%s' "${TOLERADOS:-$TOLERADOS_DEFECTO}" | tr ',' ' ') "
if [ -n "${RESTAURAR_RCLONE_CONFIG:-}" ]; then export RCLONE_CONFIG="$RESTAURAR_RCLONE_CONFIG"; else unset RCLONE_CONFIG; fi

sha256() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

# Piezas de archivos (manifiesto en claro, lista de rutas y tar cifrados). campos: lee el manifiesto y da tamanos,
# hashes y las marcas creado/desde en segundos epoch. extraer: la lista trae los archivos que dice el manifiesto, el tar
# trae justo esas rutas y tamanos, y solo archivos y carpetas relativas; luego, si la pieza es incremental, su desde no
# deja hueco tras la pieza valida anterior; al final la extrae con permisos saneados. comparar: el arbol final tiene las
# rutas de todas las listas usadas, con el tamano de la ultima. Salidas: 1 pieza invalida (se salta), 3 entrada
# peligrosa en el tar, 4 hueco en la cadena, 5 error al extraer; las tres ultimas tumban la restauracion.
py_archivos() {
  python3 -I - "$@" <<'PY'
import calendar, json, os, sys, tarfile, time

modo, args = sys.argv[1], sys.argv[2:]


def salir(msg, codigo=1):
    print(msg, file=sys.stderr)
    sys.exit(codigo)


def epoch(iso):
    return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))


def rutas_de(ruta):
    return {r["Path"]: int(r["Size"]) for r in json.load(open(ruta))}


if modo == "campos":
    ruta, base, nombre, tipo, archivo, rutas = args
    try:
        m = json.load(open(ruta))
        esperado = {"base": base, "nombre": nombre, "tipo": tipo, "archivo": archivo, "rutas_archivo": rutas}
        for k, v in esperado.items():
            if m[k] != v:
                salir(f"el manifiesto dice {k}={m[k]} y se esperaba {v}")
        desde = "-" if m["desde"] is None else epoch(m["desde"])
        if (tipo == "incremental") == (desde == "-"):
            salir("el desde del manifiesto no va con su tipo")
        campos = (
            ("tamano", int(m["tamano_bytes"])), ("sha256", m["sha256"]), ("rutas_tamano", int(m["rutas_tamano_bytes"])),
            ("rutas_sha256", m["rutas_sha256"]), ("archivos", int(m["archivos"])), ("creado", epoch(m["creado"])),
            ("desde", desde),
        )  # fmt: skip
    except (OSError, ValueError, KeyError, TypeError) as e:
        salir(f"el manifiesto no se puede leer: {type(e).__name__} {e}")
    for k, v in campos:
        print(k, v)
elif modo == "extraer":
    rutas_f, cuenta, tar, destino, desde, limite = args
    try:
        rutas = rutas_de(rutas_f)
    except (OSError, ValueError, KeyError, TypeError) as e:
        salir(f"la lista de rutas no se puede leer: {type(e).__name__} {e}")
    if len(rutas) != int(cuenta):
        salir(f"el manifiesto dice {cuenta} archivos y la lista trae {len(rutas)}")
    vistos = {}
    try:
        t = tarfile.open(tar)
        miembros = t.getmembers()
    except (OSError, tarfile.TarError) as e:
        salir(f"el tar no se puede leer: {e}")
    for x in miembros:
        nombre = os.path.normpath(x.name)
        if os.path.isabs(x.name) or nombre == ".." or nombre.startswith("../") or not (x.isfile() or x.isdir()):
            salir(f"el tar trae una entrada no permitida: {x.name!r}", 3)
        if x.isfile():
            vistos[nombre] = x.size
    if vistos != rutas:
        faltan = sorted(set(rutas) - set(vistos))[:5]
        sobran = sorted(set(vistos) - set(rutas))[:5]
        salir(f"el tar no cuadra con su lista de rutas (faltan {faltan}, sobran {sobran} o cambia un tamano)")
    if desde != "-" and limite != "-" and int(desde) > int(limite):
        salir("hueco en la cadena: este incremental empieza despues de la pieza valida anterior", 4)
    # Python 3.9 (el de la Mac) no tiene filter="data": los permisos se sanean a mano, sin setuid ni modos raros.
    for x in miembros:
        x.mode = 0o755 if x.isdir() else 0o644
    # Un error ya a media extraccion (una ruta que choca en un volumen sin mayusculas, archivo contra carpeta, disco
    # lleno) deja el destino a medias: no se salta, tumba la restauracion.
    try:
        if hasattr(tarfile, "data_filter"):
            t.extractall(destino, members=miembros, filter="data")
        else:
            t.extractall(destino, members=miembros)
    except (OSError, tarfile.TarError) as e:
        salir(f"no se pudo extraer: {type(e).__name__} {e}", 5)
    # filter="data" deja las carpetas con el umask (077): se igualan a 0755 en las dos versiones.
    for x in miembros:
        if x.isdir():
            os.chmod(os.path.join(destino, x.name), 0o755)
else:
    destino, *listas = args
    esperado = {}
    for ruta in listas:
        esperado.update(rutas_de(ruta))
    real = {}
    for raiz, _, nombres in os.walk(destino):
        for n in nombres:
            p = os.path.join(raiz, n)
            real[os.path.relpath(p, destino)] = os.path.getsize(p)
    if real != esperado:
        salir(f"el arbol restaurado trae {len(real)} archivos y los manifiestos dicen {len(esperado)}, o cambia un tamano")
    print(len(real))
PY
}

# Margen de relojes de respaldar.sh (MARGEN_ARCHIVOS_SEG): el desde de un incremental es el creado de la pieza anterior
# menos este margen. Si cambia alla, cambia aqui.
MARGEN_ARCHIVOS_SEG=3600

# Baja, verifica y extrae una pieza. Sale 0 si quedo extraida y 1 si es invalida (motivo en $MOTIVO; la siguiente
# corrida de respaldar.sh cubre lo suyo porque el estado no avanzo). Una entrada peligrosa, un hueco en la cadena o un
# descifrado que falla con el hash correcto (la llave equivocada) tumban la restauracion. Deja el creado en $CREADO.
pieza() {
  local m="$1" limite="$2" base="${1%.json}" tipo rc=0
  N=$((N + 1))
  tipo="${base##*-}"
  rclone copyto "$DIR_ARCHIVOS/$m" "$T/m.json" 2>"$T/err" || { MOTIVO="no se pudo bajar: $(head -c 200 "$T/err")"; return 1; }
  py_archivos campos "$T/m.json" "$BASE" "$ARCHIVOS" "$tipo" "$base.tar.age" "$base.rutas.age" >"$T/campos.txt" 2>"$T/err" ||
    { MOTIVO="$(head -c 300 "$T/err")"; return 1; }
  bajar_objeto "$base.rutas.age" "$T/r.age" rutas_tamano rutas_sha256 || return 1
  bajar_objeto "$base.tar.age" "$T/a.age" tamano sha256 || return 1
  age -d -i "$IDENTIDAD" -o "$T/rutas$N.json" "$T/r.age" 2>"$T/err" || fallo "no se pudo descifrar $base.rutas.age: $(head -c 300 "$T/err")"
  age -d -i "$IDENTIDAD" -o "$T/a.tar" "$T/a.age" 2>"$T/err" || fallo "no se pudo descifrar $base.tar.age: $(head -c 300 "$T/err")"
  py_archivos extraer "$T/rutas$N.json" "$(campo_pieza archivos)" "$T/a.tar" "$DESTINO" "$(campo_pieza desde)" "$limite" 2>"$T/err" || rc=$?
  rm -f "$T/a.age" "$T/a.tar" "$T/r.age"
  case $rc in
    0) ;;
    1) MOTIVO="$(head -c 300 "$T/err")"; return 1 ;;
    *) fallo "$m: $(head -c 300 "$T/err") (la carpeta queda para revisar)" ;;
  esac
  CREADO=$(campo_pieza creado)
  USADAS+=("$T/rutas$N.json")
  echo "restaurar: $m cuadra y quedo extraido"
}
campo_pieza() { grep "^$1 " "$T/campos.txt" | cut -d' ' -f2; }
bajar_objeto() {
  rclone copyto "$DIR_ARCHIVOS/$1" "$2" 2>"$T/err" || { MOTIVO="no se pudo bajar $1: $(head -c 200 "$T/err")"; return 1; }
  [ "$(wc -c <"$2" | tr -d ' ')" = "$(campo_pieza "$3")" ] || { MOTIVO="el tamano de $1 no coincide con su manifiesto"; return 1; }
  [ "$(sha256 "$2")" = "$(campo_pieza "$4")" ] || { MOTIVO="el sha256 de $1 no coincide con su manifiesto"; return 1; }
}
saltar() { echo "restaurar: AVISO: se salta $1, no es valida: $MOTIVO" >&2; }

restaurar_archivos() {
  local lista m ts i u c=-1 piezas=()
  DIR_ARCHIVOS="$REMOTO/archivos/$ARCHIVOS"
  N=0
  USADAS=()
  lista=$(rclone lsf --files-only "$DIR_ARCHIVOS") || fallo "no se pudo listar $DIR_ARCHIVOS"
  while IFS= read -r m; do
    [ -n "$m" ] || continue
    ts="${m#"$BASE"-}"
    ts="${ts%%-*}"
    if [ -n "$HASTA" ] && [[ $ts > $HASTA ]]; then continue; fi
    piezas+=("$m")
  done < <(printf '%s\n' "$lista" | grep -E "^$BASE-[0-9]{8}T[0-9]{6}Z-(completo|incremental)\.json\$" | sort || true)
  for i in "${!piezas[@]}"; do
    case ${piezas[$i]} in *-completo.json) c=$i ;; esac
  done
  [ "$c" -ge 0 ] || fallo "no hay un respaldo completo de $ARCHIVOS en $DIR_ARCHIVOS${HASTA:+ hasta $HASTA}"
  m="${piezas[${#piezas[@]} - 1]}"
  ts="${m#"$BASE"-}"
  DESTINO="${DESTINO:-$PWD/restaura_archivos_${BASE}_${ARCHIVOS}_${ts%%-*}}"
  [ ! -e "$DESTINO" ] || invalido "ya existe $DESTINO: se restaura en una carpeta nueva"
  mkdir -p "$DESTINO" || fallo "no se pudo crear $DESTINO"
  echo "restaurar: archivos $ARCHIVOS en $DESTINO"
  # El ultimo completo valido es la base; uno roto se salta hacia atras.
  while :; do
    if pieza "${piezas[$c]}" -; then break; fi
    saltar "${piezas[$c]}"
    while :; do
      c=$((c - 1))
      [ "$c" -ge 0 ] || fallo "no hay un completo valido de $ARCHIVOS${HASTA:+ hasta $HASTA}"
      case ${piezas[$c]} in *-completo.json) break ;; esac
    done
  done
  u=$c
  for ((i = c + 1; i < ${#piezas[@]}; i++)); do
    m="${piezas[$i]}"
    case $m in
      *-completo.json) MOTIVO="un completo posterior que no se pudo usar"; saltar "$m"; continue ;;
    esac
    if pieza "$m" $((CREADO - MARGEN_ARCHIVOS_SEG)); then u=$i; else saltar "$m"; fi
  done
  i=$(py_archivos comparar "$DESTINO" "${USADAS[@]}" 2>"$T/err") || fallo "$(head -c 300 "$T/err") (la carpeta queda para revisar)"
  echo "restaurar: ${#USADAS[@]} partes, $i archivos, rutas y tamanos cuadran"
  # Una pieza rota solo se salta si una posterior la cubre: si las rotas son las ultimas, nada las cubre y el arbol
  # llega a un momento anterior al pedido. Sale distinto de 0 para que nadie lo tome por completo.
  if [ "$u" -lt $((${#piezas[@]} - 1)) ]; then
    m="${piezas[$u]}"
    ts="${m#"$BASE"-}"
    echo "restaurar: las piezas posteriores a ${ts%%-*} estan rotas y ninguna las cubre: $DESTINO llega solo hasta ${ts%%-*}, no hasta ${HASTA:-el ultimo respaldo}" >&2
    exit 6
  fi
  echo "restaurar: LISTO archivos $ARCHIVOS hasta ${HASTA:-el ultimo respaldo}"
}

if [ -n "$ARCHIVOS" ]; then
  restaurar_archivos
  exit 0
fi

LISTA=$(rclone lsf --files-only "$REMOTO") || fallo "no se pudo listar $REMOTO"
if [ -n "$RESPALDO" ]; then
  NOMBRE="${RESPALDO%.json}"
  NOMBRE="${NOMBRE%.dump.age}"
else
  NOMBRE=$(printf '%s\n' "$LISTA" | grep -E "^$BASE-[0-9]{8}T[0-9]{6}Z\.json\$" | sort | tail -1 | sed 's/\.json$//' || true)
  [ -n "$NOMBRE" ] || fallo "no hay respaldos de $BASE en $REMOTO"
fi
case $NOMBRE in "$BASE"-*) ;; *) fallo "'$NOMBRE' no es un respaldo de $BASE" ;; esac
echo "restaurar: $NOMBRE"

rclone copyto "$REMOTO/$NOMBRE.json" "$T/m.json" || fallo "no se pudo bajar el manifiesto"
rclone copyto "$REMOTO/$NOMBRE.dump.age" "$T/r.age" || fallo "no se pudo bajar el respaldo"

python3 -I - "$T/m.json" >"$T/manifiesto.txt" <<'PY' || fallo "el manifiesto no se pudo leer"
import json, sys

m = json.load(open(sys.argv[1]))
print("base", m["base"])
print("archivo", m["archivo"])
print("tamano", m["tamano_bytes"])
print("sha256", m["sha256"])
print("sha256_volcado", m["sha256_volcado"])
for tabla, filas in m["tablas"].items():
    print("tabla", filas, tabla, sep="\t")
PY
campo() { grep "^$1 " "$T/manifiesto.txt" | cut -d' ' -f2; }
[ "$(campo base)" = "$BASE" ] || fallo "el manifiesto es de otra base: $(campo base)"
[ "$(campo archivo)" = "$NOMBRE.dump.age" ] || fallo "el manifiesto es de otro archivo: $(campo archivo)"
[ "$(wc -c <"$T/r.age" | tr -d ' ')" = "$(campo tamano)" ] || fallo "el tamano del respaldo no coincide con el manifiesto"
[ "$(sha256 "$T/r.age")" = "$(campo sha256)" ] || fallo "el sha256 del respaldo no coincide con el manifiesto"
echo "restaurar: tamano y sha256 del archivo cuadran"

age -d -i "$IDENTIDAD" -o "$T/volcado.dump" "$T/r.age" 2>"$T/err" || fallo "no se pudo descifrar: $(head -c 300 "$T/err")"
[ "$(sha256 "$T/volcado.dump")" = "$(campo sha256_volcado)" ] || fallo "el sha256 del volcado descifrado no coincide con el manifiesto"
echo "restaurar: descifrado y sha256 del volcado cuadran"

if [ -z "$BASE_LOCAL" ]; then BASE_LOCAL="restaura_$(printf '%s' "$NOMBRE" | tr 'A-Z-' 'a-z_')"; fi
createdb "$BASE_LOCAL" || fallo "no se pudo crear la base local $BASE_LOCAL"
echo "restaurar: base local $BASE_LOCAL"
if ! pg_restore --no-owner --no-privileges -d "$BASE_LOCAL" "$T/volcado.dump" 2>"$T/err"; then
  if [ "$TOLERAR" = 1 ]; then echo "restaurar: pg_restore con avisos (tolerados): $(head -c 300 "$T/err")" >&2
  else fallo "pg_restore fallo (la base $BASE_LOCAL queda para revisar): $(head -c 600 "$T/err")"; fi
fi

MAL=0
TOTAL=0
FALTAN=0
# Con --tolerar-errores, una tabla que pg_restore no pudo crear y es de un esquema de $TOLERADOS se lista y no cuenta
# como falla; una que existe y no cuadra, o que falta de otro esquema, falla siempre. FALTA da el esquema si la tabla
# no existe (to_regclass da null) y nada si existe; un nombre ilegible da error y cae como tabla que no cuadra.
FALTA="select i[1] from parse_ident(:'tabla') as i where to_regclass(format('%I.%I', i[1], i[2])) is null"
# El nombre del manifiesto nunca se pega en el SQL: va como literal (:'tabla'), parse_ident lo parte en esquema y tabla
# (respaldar.sh lo escribe con format('%I.%I')) y format('%I.%I') lo vuelve a citar. Uno con texto de más falla aquí
# como tabla que no cuadra, en vez de correr lo que traiga.
CONTEO="select format('select count(*) from %I.%I', i[1], i[2]) from parse_ident(:'tabla') as i \\gexec"
while IFS=$'\t' read -r _ esperadas tabla; do
  TOTAL=$((TOTAL + 1))
  reales=$(printf '%s\n' "$CONTEO" | psql -X -qAt -v ON_ERROR_STOP=1 -v tabla="$tabla" -d "$BASE_LOCAL" 2>"$T/err") ||
    reales="error: $(head -c 120 "$T/err")"
  esquema=""
  if [ "$reales" != "$esperadas" ] && [ "$TOLERAR" = 1 ]; then
    esquema=$(printf '%s\n' "$FALTA" | psql -X -qAt -v ON_ERROR_STOP=1 -v tabla="$tabla" -d "$BASE_LOCAL" 2>/dev/null || true)
  fi
  if [ -n "$esquema" ] && [[ $TOLERADOS == *" $esquema "* ]]; then
    echo "restaurar: $tabla no se restauro (tolerada por --tolerar-errores; el manifiesto dice $esperadas)" >&2
    FALTAN=$((FALTAN + 1))
  elif [ -n "$esquema" ]; then
    echo "restaurar: $tabla no se restauro y $esquema no es un esquema de Supabase (RESTAURAR_ESQUEMAS_TOLERADOS)" >&2
    MAL=$((MAL + 1))
  elif [ "$reales" != "$esperadas" ]; then
    echo "restaurar: $tabla tiene $reales y el manifiesto dice $esperadas" >&2
    MAL=$((MAL + 1))
  fi
done < <(grep "^tabla"$'\t' "$T/manifiesto.txt")
[ "$MAL" -eq 0 ] || fallo "$MAL de $TOTAL tablas no cuadran (la base $BASE_LOCAL queda para revisar)"
if [ "$FALTAN" -gt 0 ]; then
  echo "restaurar: $((TOTAL - FALTAN)) tablas cuadran; $FALTAN del manifiesto no se restauraron (listadas arriba)"
else
  echo "restaurar: $TOTAL tablas, todos los conteos cuadran"
fi

if [ "$BORRAR" = 1 ]; then dropdb "$BASE_LOCAL"; echo "restaurar: base $BASE_LOCAL borrada"; fi
echo "restaurar: LISTO $NOMBRE"
