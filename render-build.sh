#!/usr/bin/env bash
# Build de Render: dependencias con uv (respeta uv.lock), estáticos y migraciones.
set -o errexit

pip install uv
uv export --frozen --no-dev --extra prod --no-hashes --no-emit-project -o requirements-render.txt
pip install -r requirements-render.txt

python manage.py collectstatic --noinput
python manage.py migrate --noinput

# Administrador desde las variables DJANGO_SUPERUSER_* (solo si existen): lo crea, o si ya existe le pone esa
# contraseña y lo deja activo. Imprime qué hizo, para verlo en el log del build. Borra DJANGO_SUPERUSER_PASSWORD
# del panel una vez que entres, para que un deploy no te la vuelva a poner.
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
U = get_user_model()
nombre = os.environ['DJANGO_SUPERUSER_USERNAME'].strip()
u, creado = U.objects.get_or_create(username=nombre, defaults={'email': os.environ.get('DJANGO_SUPERUSER_EMAIL', '').strip()})
u.is_staff = u.is_superuser = u.is_active = True
u.set_password(os.environ['DJANGO_SUPERUSER_PASSWORD'])
u.save()
print('ADMIN:', 'creado' if creado else 'actualizado', repr(nombre))
"
else
  echo "ADMIN: faltan DJANGO_SUPERUSER_USERNAME o DJANGO_SUPERUSER_PASSWORD; no se crea usuario"
fi
