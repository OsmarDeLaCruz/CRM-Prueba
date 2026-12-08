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

# Datos de prueba (solo si SEMBRAR_DEMO=1): la demo base y los datos con tema Atlas FC. Son idempotentes: un deploy
# posterior no duplica nada ni cambia contraseñas. Las contraseñas de las cuentas recién creadas salen UNA vez en este
# log (búscalas bajo "USUARIOS DE DEMO"). Quita SEMBRAR_DEMO del panel cuando ya no quieras datos de prueba.
if [ "${SEMBRAR_DEMO:-}" = "1" ]; then
  echo "=== USUARIOS DE DEMO ==="
  python manage.py sembrar_demo
  python manage.py sembrar_atlas --salida /tmp/accesos_atlas.txt
  [ -f /tmp/accesos_atlas.txt ] && cat /tmp/accesos_atlas.txt && rm -f /tmp/accesos_atlas.txt
  # Con DEMO_PASSWORD, todas las cuentas de demo (@demo.coebsa.mx y @atlas.demo.mx) quedan con esa contraseña común,
  # para no depender del log. Se reaplica en cada deploy.
  if [ -n "${DEMO_PASSWORD:-}" ]; then
    python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
U = get_user_model()
n = 0
for u in U.objects.filter(username__endswith='@demo.coebsa.mx') | U.objects.filter(username__endswith='@atlas.demo.mx'):
    u.set_password(os.environ['DEMO_PASSWORD']); u.is_active = True; u.save(); n += 1
print('DEMO: contraseña común aplicada a', n, 'cuentas (variable DEMO_PASSWORD)')
from django.contrib.auth import authenticate
for correo in ('direccion@atlas.demo.mx', 'direccion@demo.coebsa.mx'):
    ok = authenticate(username=correo, password=os.environ['DEMO_PASSWORD']) is not None
    print('DEMO: comprobación de acceso', correo, 'OK' if ok else 'FALLA', '| largo de la contraseña:', len(os.environ['DEMO_PASSWORD']))
"
  fi
  echo "=== FIN USUARIOS DE DEMO ==="
else
  echo "DEMO: SEMBRAR_DEMO no es 1; no se siembran datos de prueba"
fi
