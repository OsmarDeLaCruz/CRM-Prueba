# Imagen de producción para Coolify (build pack: Dockerfile), de djangom.despliegue.
# Supone config/settings.py y config/wsgi.py, uv.lock y .python-version en la raíz; ajusta lo marcado con «PROYECTO».
# trixie: su postgresql-client es la 17, y pg_dump tiene que ser de la misma versión mayor que el servidor o más nueva.
FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# curl para el HEALTHCHECK; postgresql-client y age para respaldar_base (pg_dump, pg_restore, psql; cifra con age).
# PROYECTO: WeasyPrint (PDF) pide además libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl postgresql-client age \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

WORKDIR /app
# Primero solo las dependencias, para que la capa se reutilice mientras uv.lock no cambie.
# PROYECTO: los extras de producción (gunicorn, psycopg[binary,pool], whitenoise, django-storages[s3]…).
ARG UV_EXTRAS="--extra prod"
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev $UV_EXTRAS --no-install-project --python /usr/local/bin/python3

COPY . .
# MALLOC_ARENA_MAX: glibc abre una arena de malloc por hilo y la memoria liberada por un exporte queda repartida en
# ellas sin volver al sistema; con 2, un worker de 8 hilos no crece sin tope (banco de carga, 2026-10-31).
ENV PATH="/app/.venv/bin:$PATH" \
    DJANGO_SETTINGS_MODULE=config.settings \
    MALLOC_ARENA_MAX=2

# Con DEBUG=0 los settings exigen las variables de producción: aquí bastan valores de relleno, porque collectstatic
# no abre la base. Las reales llegan al arrancar, desde Coolify (variables de runtime, nunca de build).
RUN SECRET_KEY=solo-para-collectstatic DEBUG=0 DATABASE_URL=sqlite:///:memory: DOMINIO=build.invalid \
    python manage.py collectstatic --noinput

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/media \
    && chown -R app:app /app/media \
    && chmod +x /app/entrypoint.sh
USER app

EXPOSE 8000
# /salud/ (djangom.web) responde 200 «ok» sin sesión ni base, y es la única ruta exenta de la redirección a HTTPS.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS -o /dev/null -H "Host: localhost" "http://127.0.0.1:${PUERTO:-8000}/salud/" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
