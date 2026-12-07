#!/usr/bin/env bash
# Despliega el CRM en un VPS propio: gunicorn gthread como servicio systemd de un usuario del sistema, Postgres 17 (y
# Redis si se pide) en contenedores de /srv/$PROYECTO/compose.yml publicados solo en 127.0.0.1, Caddy delante con
# HTTPS y las tareas periódicas de DJANGOM["TAREAS_PERIODICAS"] como timers de systemd.
# Plantilla de djangom (djangom_desplegar_plantillas --vps); unión de lo probado en cuatro CRM.
#
# Uso, desde cualquier carpeta del repo:  herramientas/desplegar.sh
# Antes de migrar corre respaldar_base --antes-de-migrar, igual que el entrypoint de Coolify: con migraciones pendientes
# respalda y, si falla, no migra. En el primer despliegue (base vacía, sin bucket) o en una emergencia:
#   RESPALDO_ANTES_DE_MIGRAR=0 herramientas/desplegar.sh   (o la misma línea en /srv/$PROYECTO/entorno; quitarla después)
# Requisitos en el VPS: root por ssh con llave, docker con compose, uv, caddy con un Caddyfile que haga
# `import $CADDY_SITIOS/*`. La app sale de HEAD: con cambios sin commitear no despliega.
#
# djangoM es privado: el servidor no lo clona. Se construye aquí la rueda del commit fijado en uv.lock y se instala allá
# desde archivo, así el servidor corre exactamente lo que probaron las pruebas.
set -euo pipefail

# PROYECTO: todo lo propio del CRM va en este bloque (o en el entorno al llamar). Nada de secretos aquí: las claves se
# generan en el servidor la primera vez y se quedan allá.
PROYECTO=${PROYECTO:-}                 # PROYECTO: usuario del sistema, carpeta /srv/$PROYECTO y prefijo de los units
HOST=${HOST:-}                         # PROYECTO: alias de ssh del VPS
DOMINIO=${DOMINIO:-}                   # PROYECTO: dominio principal (con su DNS ya apuntando al VPS)
DOMINIOS_EXTRA=${DOMINIOS_EXTRA:-}     # PROYECTO: otros hosts del mismo sitio (p. ej. un portal), separados por espacio
PUERTO=${PUERTO:-}                     # PROYECTO: puerto local de gunicorn, distinto por CRM en el mismo VPS
PUERTO_DB=${PUERTO_DB:-}               # PROYECTO: puerto local de Postgres, distinto por CRM
PUERTO_REDIS=${PUERTO_REDIS:-}         # PROYECTO: vacío, sin Redis; con puerto, Redis y REDIS_URL en el entorno
CARPETA_APP=${CARPETA_APP:-}           # PROYECTO: subcarpeta del repo con manage.py y uv.lock (vacío: la raíz)
EXTRAS_DJANGOM=${EXTRAS_DJANGOM:-}     # PROYECTO: extras de djangom, p. ej. "excel,pdf"
REPO_DJANGOM=${REPO_DJANGOM:-}         # PROYECTO: clon local de djangoM (por defecto ../djangoM junto al repo)
PAQUETES_APT=${PAQUETES_APT:-}         # PROYECTO: librerías del sistema, p. ej. "libpango-1.0-0 libpangoft2-1.0-0"
COMANDOS_TRAS_MIGRAR=${COMANDOS_TRAS_MIGRAR:-}  # PROYECTO: comandos de manage.py tras migrar, separados por «;»
PAGINA_CSS=${PAGINA_CSS:-/}            # PROYECTO: página pública (sin sesión) cuyo CSS se comprueba al final
CADDY_SITIOS=${CADDY_SITIOS:-/etc/caddy/sitios}
WORKERS=${WORKERS:-2}
HILOS=${HILOS:-8}
RESPALDO_ANTES_DE_MIGRAR=${RESPALDO_ANTES_DE_MIGRAR:-}  # vacío: lo que diga el entorno del servidor (por defecto, 1)

falta() { echo "falta $1 (bloque PROYECTO de $0)" >&2; exit 1; }
for VAR in PROYECTO HOST DOMINIO PUERTO PUERTO_DB; do [ -n "${!VAR}" ] || falta "$VAR"; done
[[ "$PROYECTO" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "PROYECTO: minúsculas, dígitos y guiones" >&2; exit 1; }
[[ "$RESPALDO_ANTES_DE_MIGRAR" =~ ^[01]?$ ]] || { echo "RESPALDO_ANTES_DE_MIGRAR: 0, 1 o vacío" >&2; exit 1; }

RAIZ=$(git rev-parse --show-toplevel)
cd "$RAIZ"
APP_DIR=${CARPETA_APP:-.}
[ -z "$(git status --porcelain -- "$APP_DIR")" ] || { echo "hay cambios sin commitear en $APP_DIR: el despliegue sale de HEAD" >&2; exit 1; }
REPO_DJANGOM=${REPO_DJANGOM:-$RAIZ/../djangoM}

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

REV=$(grep -io 'djangom[^"]*#[0-9a-f]\{40\}' "$APP_DIR/uv.lock" | head -1 | sed 's/.*#//')
[ -n "$REV" ] || { echo "no encontré el commit de djangoM en $APP_DIR/uv.lock (¿sigue editable?)" >&2; exit 1; }
echo "djangoM $REV -> rueda"
mkdir -p "$TMP/djangom-src"
git -C "$REPO_DJANGOM" archive "$REV" | tar -x -C "$TMP/djangom-src"
uv build --wheel --quiet --out-dir "$TMP/ruedas" "$TMP/djangom-src"
RUEDA=$(basename "$TMP"/ruedas/*.whl)

(cd "$APP_DIR" && uv export --frozen --extra prod --no-dev --no-hashes --no-emit-project --quiet) \
  | grep -v -i '^djangom' > "$TMP/requisitos.txt"
echo "djangom${EXTRAS_DJANGOM:+[$EXTRAS_DJANGOM]} @ file:///srv/$PROYECTO/ruedas/$RUEDA" >> "$TMP/requisitos.txt"
if [ "$APP_DIR" = . ]; then git archive --format=tar HEAD > "$TMP/app.tar"; else git archive --format=tar "HEAD:$APP_DIR" > "$TMP/app.tar"; fi

echo "subiendo"
ssh -o BatchMode=yes "$HOST" "mkdir -p /srv/$PROYECTO/ruedas && rm -rf /srv/$PROYECTO/app.nueva && mkdir -p /srv/$PROYECTO/app.nueva"
scp -q "$TMP/ruedas/$RUEDA" "$HOST:/srv/$PROYECTO/ruedas/"
scp -q "$TMP/requisitos.txt" "$HOST:/srv/$PROYECTO/requisitos.txt"
scp -q "$TMP/app.tar" "$HOST:/srv/$PROYECTO/app.tar"

# Las variables viajan citadas: un valor con espacios (DOMINIOS_EXTRA, PAQUETES_APT) no se parte en el servidor.
VARIABLES=$(printf '%q ' P="$PROYECTO" DOMINIO="$DOMINIO" DOMINIOS_EXTRA="$DOMINIOS_EXTRA" PUERTO="$PUERTO" \
  PUERTO_DB="$PUERTO_DB" PUERTO_REDIS="$PUERTO_REDIS" PAQUETES_APT="$PAQUETES_APT" \
  COMANDOS_TRAS_MIGRAR="$COMANDOS_TRAS_MIGRAR" CADDY_SITIOS="$CADDY_SITIOS" WORKERS="$WORKERS" HILOS="$HILOS" \
  RESPALDO_ANTES_DE_MIGRAR="$RESPALDO_ANTES_DE_MIGRAR")
ssh -o BatchMode=yes "$HOST" "$VARIABLES bash -s" <<'REMOTO'
set -euo pipefail
R=/srv/$P
cd "$R"
export DEBIAN_FRONTEND=noninteractive
# >>> paquetes-apt (tests/test_despliegue_vps.py corre este bloque)
# Sin update, un VPS recién creado tiene índices vacíos o viejos y el install no encuentra el paquete.
if [ -n "$PAQUETES_APT" ]; then
  set -f
  if ! dpkg -s $PAQUETES_APT >/dev/null 2>&1; then
    apt-get update -qq >/dev/null
    apt-get install -y -qq $PAQUETES_APT >/dev/null
  fi
  set +f
fi
# <<< paquetes-apt
# >>> clientes-respaldo (tests/test_despliegue_vps.py corre este bloque)
# respaldar_base corre en el venv del servidor y llama a pg_dump, pg_restore, psql y age del sistema. pg_dump tiene que
# ser de la versión mayor del Postgres del compose (o más nueva): si el apt de la distribución no la trae, se agrega el
# repositorio oficial de PostgreSQL (PGDG) con el script de postgresql-common.
PG_MAYOR=17  # la misma que image: postgres:17-alpine, abajo
PGDG=${PGDG:-/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh}
PG_ACTUAL=$( (pg_dump --version 2>/dev/null || true) | awk '{split($3, v, "."); print v[1] + 0}')
if ! command -v age >/dev/null 2>&1 || [ "${PG_ACTUAL:-0}" -lt "$PG_MAYOR" ]; then
  apt-get update -qq >/dev/null
  apt-get install -y -qq age postgresql-common >/dev/null
  apt-cache show "postgresql-client-$PG_MAYOR" >/dev/null 2>&1 || "$PGDG" -y >/dev/null
  apt-get install -y -qq "postgresql-client-$PG_MAYOR" >/dev/null
fi
# <<< clientes-respaldo
id "$P" >/dev/null 2>&1 || useradd --system --home "$R" --shell /usr/sbin/nologin "$P"
# uv necesita su Python y su caché en carpetas del usuario: el home del sistema no es escribible.
mkdir -p datos media static venv .python .cache-uv
chown "$P:$P" venv .python .cache-uv

tar -x -f app.tar -C app.nueva && rm app.tar
rm -rf app.anterior; [ -d app ] && mv app app.anterior; mv app.nueva app

# Postgres (y Redis) solo en 127.0.0.1: Docker se salta ufw si publica en 0.0.0.0. Las claves se generan una vez.
if [ ! -f entorno-db ]; then
  (umask 077; printf 'POSTGRES_USER=%s\nPOSTGRES_DB=%s\nPOSTGRES_PASSWORD=%s\n' "$P" "$P" \
    "$(head -c 24 /dev/urandom | base64 | tr -d '/+=\n')" > entorno-db)
fi
# >>> redis-clave (tests/test_despliegue_vps.py corre este bloque)
# Redis con clave: guarda sesiones y caché en pickle, y 127.0.0.1 no separa a otros procesos del mismo VPS.
# redis-cli toma REDISCLI_AUTH del entorno, así que el healthcheck también entra.
# La clave llega a redis-server por stdin (echo es builtin de sh): en argv quedaría en /proc/<pid>/cmdline.
if [ -n "$PUERTO_REDIS" ] && [ ! -f "$R/entorno-redis" ]; then
  (umask 077; printf 'REDISCLI_AUTH=%s\n' "$(head -c 32 /dev/urandom | base64 | tr -d '/+=\n')" > "$R/entorno-redis")
fi
# <<< redis-clave
{
  cat <<EOF
services:
  db:
    image: postgres:17-alpine
    restart: unless-stopped
    env_file: entorno-db
    ports: ["127.0.0.1:$PUERTO_DB:5432"]
    volumes: ["db:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $P -d $P"]
      interval: 5s
EOF
  if [ -n "$PUERTO_REDIS" ]; then cat <<EOF
  redis:
    image: redis:7-alpine
    restart: unless-stopped
    env_file: entorno-redis
    command: ["sh", "-c", "echo \"requirepass \$\$REDISCLI_AUTH\" | exec redis-server - --save '' --appendonly no"]
    ports: ["127.0.0.1:$PUERTO_REDIS:6379"]
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
EOF
  fi
  printf 'volumes:\n  db:\n'
} > compose.yml
docker compose up -d --wait >/dev/null

HOSTS=$DOMINIO; ORIGENES=https://$DOMINIO
for H in $DOMINIOS_EXTRA; do HOSTS="$HOSTS,$H"; ORIGENES="$ORIGENES,https://$H"; done
ENTORNO=$R/entorno
if [ ! -f "$ENTORNO" ]; then
  . "$R/entorno-db"
  (umask 027
  cat > "$ENTORNO" <<EOF
DEBUG=0
SECRET_KEY=$(head -c 48 /dev/urandom | base64 | tr -d '/+=\n')
DOMINIO=$DOMINIO
ALLOWED_HOSTS=$HOSTS
CSRF_TRUSTED_ORIGINS=$ORIGENES
DATABASE_URL=postgres://$POSTGRES_USER:$POSTGRES_PASSWORD@127.0.0.1:$PUERTO_DB/$POSTGRES_DB
STATIC_ROOT=$R/static
MEDIA_ROOT=$R/media
TRUST_X_FORWARDED_FOR=1
GUNICORN_THREADS=$HILOS
EMAIL_FILE_PATH=$R/datos/correos
EOF
  )
  chown "root:$P" "$ENTORNO"
fi
# >>> redis-entorno (tests/test_despliegue_vps.py corre este bloque)
# Redis agregado después del primer despliegue, o un despliegue anterior sin clave: el entorno ya existe y no se
# regenera (perdería SECRET_KEY); solo se le agrega lo que falta. djangom.despliegue.cache mete REDIS_PASSWORD en la URL.
if [ -n "$PUERTO_REDIS" ]; then
  grep -q '^REDIS_URL=' "$ENTORNO" || echo "REDIS_URL=redis://127.0.0.1:$PUERTO_REDIS/0" >> "$ENTORNO"
  if ! grep -q '^REDIS_PASSWORD=' "$ENTORNO"; then
    . "$R/entorno-redis"
    echo "REDIS_PASSWORD=$REDISCLI_AUTH" >> "$ENTORNO"
  fi
fi
# <<< redis-entorno
chown -R "$P:$P" "$R/app" "$R/ruedas" "$R/datos" "$R/static" "$R/media"

como_app() { sudo -u "$P" -H bash -c "cd $R/app && set -a && . $ENTORNO && set +a && $*"; }
sudo -u "$P" -H bash -c "cd $R && export UV_PYTHON_INSTALL_DIR=$R/.python UV_CACHE_DIR=$R/.cache-uv && \
  ([ -x venv/bin/python ] || uv venv --quiet --allow-existing --python 3.13 venv) && \
  uv pip install --quiet --python venv/bin/python -r requisitos.txt"
# >>> migrar (tests/test_despliegue_vps.py corre este bloque)
# Falla cerrada, igual que el entrypoint: si el respaldo previo falla, set -e corta aquí y no se migra ni se reinicia el
# servicio. RESPALDO_ANTES_DE_MIGRAR dado al desplegar manda sobre el del entorno del servidor.
como_app "${RESPALDO_ANTES_DE_MIGRAR:+RESPALDO_ANTES_DE_MIGRAR=$RESPALDO_ANTES_DE_MIGRAR }$R/venv/bin/python manage.py respaldar_base --antes-de-migrar"
como_app "$R/venv/bin/python manage.py migrate --noinput"
# <<< migrar
IFS=';' read -r -a TRAS <<< "$COMANDOS_TRAS_MIGRAR"
for C in "${TRAS[@]}"; do [ -n "${C// /}" ] && como_app "$R/venv/bin/python manage.py $C"; done
como_app "$R/venv/bin/python manage.py collectstatic --noinput -v 0"
# Caddy sirve /static/ directo: pasa por $R (solo x) y lee static/. Entorno, datos y media quedan cerrados (media solo
# sale por Django, con permiso por fila).
chmod 751 "$R" && chmod -R o+rX "$R/static" && chmod 750 "$R/datos" "$R/media"

cat > "/etc/systemd/system/$P.service" <<EOF
[Unit]
Description=$P (gunicorn)
After=network.target docker.service

[Service]
User=$P
Group=$P
WorkingDirectory=$R/app
EnvironmentFile=$R/entorno
ExecStart=$R/venv/bin/gunicorn config.wsgi --bind 127.0.0.1:$PUERTO --worker-class gthread --workers $WORKERS --threads $HILOS --timeout 60 --max-requests 1000 --max-requests-jitter 100
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$R/datos $R/media
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

# Tareas periódicas: los units los genera djangom desde DJANGOM["TAREAS_PERIODICAS"] (sin pasar el calendario por el
# shell). Los de una tarea que ya no está se apagan y se borran.
SD=/etc/systemd/system
UNITS=$(sudo -u "$P" mktemp -d)
como_app "$R/venv/bin/python manage.py djangom_desplegar_plantillas --systemd $UNITS --proyecto $P"
# >>> units-periodicos (tests/test_despliegue_vps.py corre este bloque)
# Solo se borra lo que este proyecto instaló, según su manifiesto: un comodín "$P"-*.timer apagaba los timers de otro
# CRM del mismo VPS cuyo nombre empezara igual (crm y crm-demo). Sin manifiesto (primer despliegue con él) no se borra
# nada; un timer viejo de una tarea quitada antes se apaga a mano.
MANIFIESTO=$R/units-periodicos
if [ -f "$MANIFIESTO" ]; then
  while IFS= read -r U; do
    case "$U" in "$P"-*.timer | "$P"-*.service) ;; *) continue ;; esac
    case "$U" in */*) continue ;; esac
    [ -e "$UNITS/$U" ] && continue
    case "$U" in *.timer) systemctl disable --quiet --now "$U" || true ;; esac
    rm -f "$SD/$U"
  done < "$MANIFIESTO"
fi
for U in "$UNITS"/*; do [ -e "$U" ] && install -m 644 -o root -g root "$U" "$SD/"; done
for U in "$UNITS"/*; do [ -e "$U" ] && basename "$U"; done > "$MANIFIESTO.nuevo"
mv "$MANIFIESTO.nuevo" "$MANIFIESTO"
# <<< units-periodicos
rm -rf "$UNITS"

systemctl daemon-reload
systemctl enable --quiet "$P"
systemctl restart "$P"
while IFS= read -r U; do case "$U" in *.timer) systemctl enable --quiet --now "$U" ;; esac; done < "$MANIFIESTO"

mkdir -p "$CADDY_SITIOS"
cat > "$CADDY_SITIOS/$P.caddy" <<EOF
$DOMINIO${DOMINIOS_EXTRA:+, ${DOMINIOS_EXTRA// /, }} {
	encode zstd gzip
	handle_path /static/* {
		root * $R/static
		file_server
	}
	handle {
		reverse_proxy 127.0.0.1:$PUERTO
	}
}
EOF
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
systemctl reload caddy

sleep 2
systemctl is-active "$P"
REMOTO

# Con reintentos: el certificado de un dominio nuevo tarda unos segundos en emitirse.
codigo() { curl -sL -o /dev/null --retry 6 --retry-all-errors --max-time 20 -w '%{http_code}' "$1" || echo 000; }
FALLAS=0
revisar() {  # etiqueta, url
  local C; C=$(codigo "$2"); echo "$1: $C"
  [ "$C" = 200 ] || FALLAS=1
}
revisar salud "https://$DOMINIO/salud/"
for H in $DOMINIOS_EXTRA; do revisar "$H" "https://$H/"; done
# Un 200 de la página no dice que traiga estilos: una preview salió sin CSS por un STATIC_ROOT mal leído.
CSS=$(curl -sL --max-time 20 "https://$DOMINIO$PAGINA_CSS" | grep -o '/static/[^"]*\.css' | head -1 || true)
if [ -n "$CSS" ]; then revisar estaticos "https://$DOMINIO$CSS"; else echo "estaticos: $PAGINA_CSS no enlaza CSS"; FALLAS=1; fi
exit "$FALLAS"
