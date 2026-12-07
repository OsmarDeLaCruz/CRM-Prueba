# Imagen del proyecto de carga: djangoM desde este repo más lo que pide la plantilla de producción.
# Contexto de build: la raíz del repo (compose.yml lo fija), para instalar src/ tal como está en la rama.
FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv venv /venv --python /usr/local/bin/python3 \
    && VIRTUAL_ENV=/venv uv pip install ".[excel,pdf,automatizaciones]" gunicorn "psycopg[binary,pool]" whitenoise "redis[hiredis]"
# Igual que la plantilla de djangom.despliegue: pocas arenas de malloc para los hilos de gunicorn.
ENV PATH="/venv/bin:$PATH" DJANGO_SETTINGS_MODULE=carga.settings MALLOC_ARENA_MAX=2

COPY herramientas/carga/proyecto ./proyecto
WORKDIR /app/proyecto
RUN SECRET_KEY=x DEBUG=0 DATABASE_URL=sqlite:///:memory: DOMINIO=build.invalid python manage.py collectstatic --noinput

EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn carga.wsgi:application --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS:-2} --worker-class gthread --threads ${GUNICORN_THREADS:-8} --timeout 60 --max-requests ${GUNICORN_MAX_REQUESTS:-1000} --max-requests-jitter 100 --access-logfile ${ACCESS_LOG:--}"]
