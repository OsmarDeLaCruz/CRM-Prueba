# CRM/ERP (prueba)

Django 6.1 + htmx sobre `djangom` (incluido en `vendor/djangoM`). Base SQLite local (`db.sqlite3`), sin variables de entorno.

    uv sync
    uv run python manage.py migrate
    uv run python manage.py sembrar_demo
    uv run python manage.py runserver

Pruebas: `uv run python manage.py test <app>`
