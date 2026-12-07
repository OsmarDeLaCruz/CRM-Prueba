"""Salida a producción de un CRM en un VPS con Coolify: settings desde el entorno, imagen, arranque, verificación
y respaldo cifrado de Postgres. Sacado de lo que corre en producción en cimejal y Creativo.

App de Django (`djangom.despliegue`, label `djangom_despliegue`) solo por sus comandos; no tiene modelos.

1. Dependencias del CRM. Extra de producción en su pyproject.toml (djangoM no las exige; se detectan instaladas):

       prod = ["gunicorn", "psycopg[binary,pool]", "whitenoise", "django-storages[s3]", "django-axes", "redis"]

   dj-database-url es opcional: sin él, `base_de_datos` usa su propio parser de postgres:// y sqlite://.

2. settings.py:

       import os
       from djangom.despliegue import almacenamiento, axes, base_de_datos, cache, registro, seguridad

       globals().update(seguridad(os.environ))        # DEBUG, SECRET_KEY, hosts, HTTPS, HSTS, cookies, CSP
       globals().update(cache(os.environ))            # CACHES compartida (Redis con REDIS_URL) y sesiones cached_db
       DATABASES = base_de_datos(os.environ, BASE_DIR)
       STORAGES = almacenamiento(os.environ)
       LOGGING = registro(os.environ)
       globals().update(axes(os.environ))             # {} sin django-axes
       INSTALLED_APPS += ["djangom.web", "djangom.despliegue"]   # y "axes" si se usa
       MIDDLEWARE = [
           "django.middleware.security.SecurityMiddleware",
           "django.middleware.csp.ContentSecurityPolicyMiddleware",
           "whitenoise.middleware.WhiteNoiseMiddleware",
           ...,                                       # el orden de djangom.web
       ]
       # TEMPLATES[0]["OPTIONS"]["context_processors"] += ["django.template.context_processors.csp"]
       STATIC_ROOT = BASE_DIR / "staticfiles"
       MEDIA_ROOT = BASE_DIR / "media"

   Cada función documenta sus variables. Con DEBUG distinto de 1 es producción y faltar SECRET_KEY, DOMINIO o
   DATABASE_URL detiene el arranque con el nombre de la variable. En urls: path("", include("djangom.web.urls")),
   que da /salud/ al HEALTHCHECK, y el admin fuera de /admin/ (o sin montar) en producción.

3. Plantillas: `python manage.py djangom_desplegar_plantillas .` copia Dockerfile, entrypoint.sh, .dockerignore,
   .env.ejemplo y .github/workflows/pruebas.yml (pruebas en SQLite y en Postgres 17 con GitHub Actions) sin
   sobrescribir. Ajustar lo marcado «PROYECTO» (extras, librerías del sistema, comandos de arranque).

4. Coolify: recurso desde el repo con build pack Dockerfile; las variables de .env.ejemplo con valores reales como
   variables de runtime; dominio con HTTPS. La base, de preferencia un Postgres de Coolify en el mismo VPS: con la base
   en otro proveedor cada consulta paga la red (cimejal: 19 ms por consulta y páginas de 1 s con carga).
   Sin S3_BUCKET, un volumen persistente en /app/media. El entrypoint espera la base, migra, corre
   `verificar_produccion --sin-latencia` y arranca gunicorn; si la verificación falla el contenedor no arranca.
   Después del primer despliegue, en la terminal del contenedor: `python manage.py verificar_produccion` (con latencia).

5. Respaldo (plan en docs/respaldos.md, capa 2): `respaldar_base` hace pg_dump, lo valida con `pg_restore --list`, lo
   cifra con age (RESPALDO_AGE_DESTINATARIOS: solo llaves públicas; la app no puede descifrar) y lo sube con un
   manifiesto JSON a RESPALDO_S3_*, un bucket de R2 propio de respaldos: sin ese storage falla, no cae al de archivos.
   Nunca borra: la retención es una regla del bucket y la llave de la app no lleva permiso de borrar. RESPALDO_PING_URL
   avisa a Healthchecks (/start, éxito tras verificar el tamaño, /fail con el motivo). El entrypoint y desplegar.sh
   corren `respaldar_base --antes-de-migrar`: con migraciones pendientes respalda y, si falla, no se migra
   (RESPALDO_ANTES_DE_MIGRAR=0 lo salta en el primer despliegue o una emergencia). desplegar.sh instala age y el
   cliente de Postgres 17 en el VPS. Además, una Scheduled Task diaria con `python manage.py respaldar_base`, que se
   revisa en el panel de cada Coolify. Restaurar se hace en la Mac, con la llave privada. Supabase Storage no tiene
   versionado y sus archivos no entran en los respaldos de la base (cimejal): respaldar el bucket aparte (rclone).

   CRM ya desplegados: copiaron la plantilla vieja (`djangom_desplegar_plantillas` no sobrescribe), así que su
   Dockerfile y entrypoint.sh no traen age ni el respaldo previo, y ninguno tiene el storage `respaldos`. Al subir esta
   versión: recopiar Dockerfile y entrypoint.sh a mano, crear el bucket de R2 y las variables RESPALDO_S3_*,
   RESPALDO_AGE_DESTINATARIOS y RESPALDO_PING_URL en Coolify, y revisar o crear la Scheduled Task en cada panel. Con
   el entrypoint nuevo y sin ese storage, el despliegue se detiene al migrar: es a propósito.

6. VPS propio sin Coolify (gunicorn en systemd, Postgres y Redis en compose, Caddy): `djangom_desplegar_plantillas .
   --vps` deja herramientas/desplegar.sh; se llena su bloque «PROYECTO» (usuario, host de ssh, dominio, puertos) y se
   corre desde el repo. Construye la rueda de djangom del commit fijado en uv.lock, genera en el servidor las claves y el
   entorno la primera vez (umask), migra, colecta estáticos y al final comprueba /salud/ y que el CSS responda.
   Las tareas periódicas van en DJANGOM["TAREAS_PERIODICAS"] (lista de {nombre, comando, cuando}; ver
   djangom.despliegue.tareas) y salen como .service y .timer de systemd en cada despliegue.

7. `python manage.py djangom_check`: por cada app de djangom instalada, las llaves de DJANGOM que requiere y faltan, y
   los middleware recomendados que no están; cada app los declara en su AppConfig (`djangom_requiere`,
   `djangom_middleware`; ver djangom.despliegue.requisitos). verificar_produccion los reporta como avisos.

8. Demo: `sembrar_demo [--reiniciar]` y `limpiar_demo [--confirmar]` con los sembradores del CRM y la marca
   `extra.demo` (DEMO_SEMBRADORES, DEMO_MODELOS, DEMO_PERMITIDA; ver djangom.despliegue.demo).

9. CRM nuevo: `djangom_nuevo_crm <destino> v0.9.0 [--paquete crm] [--app djangom.contactos]` deja un proyecto con
   settings desde el entorno, periodo, permisos, folios, hoja, acciones y despliegue instalados, el middleware de
   djangom.web, /cuenta/, /media/ con servir_media, AGENTS.md de Chamba y djangom fijado por etiqueta (ver
   djangom.despliegue.nuevo_crm). Se niega si el destino existe y no está vacío.

Lo que este módulo no cierra y cada CRM revisa a mano: SSH solo con llave y puertos de administración cerrados
(también en IPv6), el panel de Coolify por túnel SSH, la red de la base limitada al VPS con SSL forzado, pasar la CSP de
reporte a aplicar, Permissions-Policy (Django no la manda), HSTS de un año con el dominio definitivo, rotar todo
secreto que haya pasado por un chat, y verificación en dos pasos para administradores.
"""

from .ajustes import almacenamiento, axes, base_de_datos, cache, registro, seguridad

__all__ = ["almacenamiento", "axes", "base_de_datos", "cache", "registro", "seguridad"]
