#!/bin/sh
# Banco chico en local, sin Docker: SQLite, siembra a escala reducida y gunicorn en un puerto propio. Sirve para
# validar que una siembra y su escenario de k6 funcionan antes de medir en compose.yml.
#
#   herramientas/carga/local.sh <puerto> <directorio> <modulos> [escala=0.05]
#   k6 run -e BASE=http://127.0.0.1:<puerto> -e DATOS=<directorio> -e RESULTADOS=<directorio> \
#          -e VUS=5 -e DURACION=20s -e PAUSA_MIN=0.2 -e PAUSA_MAX=0.5 herramientas/carga/k6/<modulo>.js
#   kill "$(cat <directorio>/gunicorn.pid)"
set -eu
puerto=$1
dir=$(mkdir -p "$2" && cd "$2" && pwd)
modulos=$3
escala=${4:-0.05}
raiz=$(cd "$(dirname "$0")/../.." && pwd)
cd "$raiz/herramientas/carga/proyecto"

export DEBUG=0 SECRET_KEY=solo-banco-local DOMINIO=carga.invalid SECURE_SSL_REDIRECT=0 SECURE_COOKIES=0 \
    TRUST_X_FORWARDED_FOR=0 DATABASE_URL="sqlite:///$dir/carga.sqlite3" STATIC_ROOT_CARGA="$dir/estaticos"
# macOS mata al worker que, tras el fork de gunicorn, inicializa clases de Objective-C (las fuentes del PDF lo hacen):
# todo PDF salía con EOF. En Linux no aplica.
export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES
correr() { uv run --project "$raiz" --extra excel --extra pdf --with gunicorn --with whitenoise python "$@"; }

correr manage.py migrate --noinput -v 0
correr manage.py collectstatic --noinput -v 0
correr manage.py sembrar_carga --modulos "$modulos" --escala "$escala" --usuarios 20 --jefes 4 --salida "$dir"
uv run --project "$raiz" --extra excel --extra pdf --with gunicorn --with whitenoise \
    gunicorn carga.wsgi:application --bind "127.0.0.1:$puerto" --workers 1 --threads 4 --daemon \
    --pid "$dir/gunicorn.pid" --error-logfile "$dir/gunicorn.log" --access-logfile "$dir/acceso.log"
sleep 2
echo "listo: http://127.0.0.1:$puerto  datos en $dir  log $dir/gunicorn.log"
