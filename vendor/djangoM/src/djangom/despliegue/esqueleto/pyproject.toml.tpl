[project]
name = "$nombre"
version = "0.1.0"
requires-python = ">=3.13,<3.14"
# djangom se fija por etiqueta y se sube con djangoM/herramientas/actualizar-djangom.sh; nunca por sha ni editable.
dependencies = [
    "djangom @ git+https://github.com/v01c/djangoM@$version",
]

[project.optional-dependencies]
prod = ["gunicorn", "psycopg[binary,pool]", "whitenoise", "django-storages[s3]", "django-axes", "redis"]

[dependency-groups]
dev = ["ruff>=0.15"]

[tool.uv]
package = false

[tool.ruff]
line-length = 120
target-version = "py313"
