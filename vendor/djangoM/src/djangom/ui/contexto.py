"""Context processor de djangom.ui: expone `plantilla_base` para `{% extends plantilla_base %}`."""

from . import plantilla_base


def ui(request):
    return {"plantilla_base": plantilla_base()}
