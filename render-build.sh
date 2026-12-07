#!/usr/bin/env bash
# Build de Render: dependencias con uv (respeta uv.lock), estáticos y migraciones.
set -o errexit

pip install uv
uv export --frozen --no-dev --extra prod --no-hashes --no-emit-project -o requirements-render.txt
pip install -r requirements-render.txt

python manage.py collectstatic --noinput
python manage.py migrate --noinput

# Primer administrador (solo si las variables existen); si ya existe, no pasa nada.
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  python manage.py createsuperuser --noinput || true
fi
