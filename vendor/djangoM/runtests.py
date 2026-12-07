"""Corre la suite: `uv run python runtests.py [etiqueta ...]` (sin etiquetas, todas las pruebas de tests/).

En Postgres: `DJANGOM_PG=postgres://postgres@127.0.0.1:5432/djangom uv run --with "psycopg[binary]" python runtests.py`
(el servidor tiene que dejar crear bases: la suite crea test_djangom y test_djangom_hilos)."""

import os
import sys

import django
from django.conf import settings
from django.test.utils import get_runner

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")
    django.setup()
    corredor = get_runner(settings)()
    fallas = corredor.run_tests(sys.argv[1:] or ["tests"])
    sys.exit(bool(fallas))
