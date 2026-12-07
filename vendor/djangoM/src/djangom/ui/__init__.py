"""Marco de página y componentes visuales que comparten todos los módulos de dominio.

Estado: en incubación (docs/dominio.md).

App de Django: va en INSTALLED_APPS como `djangom.ui`, con el context processor `djangom.ui.contexto.ui` en TEMPLATES.
Trae `djangom/base.html` (bloques title, cabeza, navegacion, encabezado, acciones y contenido; los mensajes de Django
arriba del contenido) y `static/djangom/ui/ui.css` (tokens --dm-* y las clases dm- del contrato).
`djangom/ui/_campo.html` es el campo de formulario de todos los módulos (`with campo=form.x`, opcional
`ancho="completo"`): etiqueta, control, ayuda, errores con aria-describedby y el grupo de opciones en fieldset.
Las plantillas de los módulos usan `{% extends plantilla_base %}`; el proyecto pone la suya con
`DJANGOM = {"PLANTILLA_BASE": "crm/base.html"}`, que debe tener los mismos bloques.

Preferencias de la persona (`djangom.ui.preferencias`): `preferencia(request, clave)` y
`fijar_preferencia(request, clave, valor, vence=None)` sobre el modelo `Preferencia` (modo de vista por página, posponer
un aviso). Trae migración: `migrate` antes de usarlas.
"""

from djangom.conf import ajuste


def plantilla_base() -> str:
    """La plantilla que extienden las páginas de los módulos: la del proyecto o `djangom/base.html`."""
    return ajuste("PLANTILLA_BASE", "djangom/base.html")
