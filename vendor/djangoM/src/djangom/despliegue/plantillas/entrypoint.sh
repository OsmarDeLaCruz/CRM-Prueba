#!/bin/sh
# Arranque del contenedor (djangom.despliegue): espera la base, migra, verifica y arranca gunicorn.
# Si algo falla, el contenedor no arranca y Coolify conserva el anterior; el log dice qué faltó.
#
# Variables: ESPERA_BASE_SEG (60), VERIFICAR_AL_ARRANCAR (1), WSGI_APP (config.wsgi:application), PUERTO (8000),
# GUNICORN_WORKERS (2), GUNICORN_THREADS (8), GUNICORN_TIMEOUT (60), GUNICORN_MAX_REQUESTS (1000),
# RESPALDO_ANTES_DE_MIGRAR (1: con migraciones pendientes se respalda antes; 0 lo salta, ver abajo).
# Tope de conexiones a la base: GUNICORN_WORKERS x DB_POOL_MAX (por defecto 2 x 8 = 16, una por hilo).
set -eu

# Un `docker exec` o un comando dado al contenedor (p. ej. «python manage.py shell») corre tal cual.
if [ "$#" -gt 0 ]; then
    exec "$@"
fi

python - <<'PY'
import os
import sys
import time

import django

django.setup()
from django.db import OperationalError, connection

limite = time.monotonic() + int(os.environ.get("ESPERA_BASE_SEG", "60"))
while True:
    try:
        connection.ensure_connection()
        break
    except OperationalError as error:
        if time.monotonic() > limite:
            sys.exit(f"La base no respondió a tiempo: {error}")
        print("Esperando la base…", flush=True)
        connection.close()
        time.sleep(2)
PY

# Falla cerrada: con migraciones pendientes se respalda primero y, si el respaldo falla, no se migra y el contenedor no
# arranca (Coolify conserva el anterior). RESPALDO_ANTES_DE_MIGRAR=0 lo salta en el primer despliegue o una emergencia.
# La lógica vive en respaldar_base --antes-de-migrar, la misma que corre desplegar.sh en un VPS sin Coolify.
python manage.py respaldar_base --antes-de-migrar

python manage.py migrate --noinput

# PROYECTO: comandos idempotentes de arranque (catálogos base, etc.), uno por línea.
# python manage.py sembrar_catalogos

if [ "${VERIFICAR_AL_ARRANCAR:-1}" = "1" ]; then
    python manage.py verificar_produccion --sin-latencia
fi

# Hilos y no workers sync: una conexión lenta no deja sin servicio al sistema.
# max-requests recicla cada worker: un export grande deja la memoria de Python fragmentada y no la devuelve
# (banco de carga, 2026-10-31: el worker llegó a 1 GB y lo mató el OOM).
exec gunicorn "${WSGI_APP:-config.wsgi:application}" \
    --bind "0.0.0.0:${PUERTO:-8000}" \
    --workers "${GUNICORN_WORKERS:-2}" \
    --worker-class gthread \
    --threads "${GUNICORN_THREADS:-8}" \
    --timeout "${GUNICORN_TIMEOUT:-60}" \
    --max-requests "${GUNICORN_MAX_REQUESTS:-1000}" \
    --max-requests-jitter "$(( ${GUNICORN_MAX_REQUESTS:-1000} / 10 ))" \
    --access-logfile -
