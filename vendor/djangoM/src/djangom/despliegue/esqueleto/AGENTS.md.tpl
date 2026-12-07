# $nombre

Hereda `~/Chamba/AGENTS.md`. Aquí solo lo propio.

- **Modo de entrega**: `no-mistakes` (PROYECTO: remoto y rama).
- **djangom** fijado en `$version` por etiqueta en `pyproject.toml`; se sube con `djangoM/herramientas/actualizar-djangom.sh`.
- Lo que djangom ya trae (periodo, permisos, folios, hoja, cuenta, media) no se reimplementa aquí: un arreglo a esos módulos se sube a djangoM.
- `python manage.py djangom_check` tras instalar una app de djangom: dice qué llaves de `DJANGOM` y qué middleware faltan.
