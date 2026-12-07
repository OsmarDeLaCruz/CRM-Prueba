"""Mover una tarjeta, sin HTTP: lo usan la acción tablero.<clave>.mover y, para un tablero sin acciones, la vista
directo. Va dentro de una transacción del que llama: la tarjeta queda bloqueada hasta el final.

Errores: Http404 (ajena o inexistente), `YaSeMovio` (ya no estaba en `desde`: 409), `FormularioInvalido` (la columna
`pide` datos y no sirven), MovimientoNegado o ValidationError (el proyecto se negó).
"""

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.http import Http404

from .nucleo import MovimientoNegado


class YaSeMovio(Exception):
    """Otra persona la movió con el tablero abierto: `columna` es donde está de verdad."""

    def __init__(self, mensaje: str, columna: str):
        super().__init__(mensaje)
        self.columna = columna


class FormularioInvalido(ValidationError):
    def __init__(self, form):
        self.form = form
        super().__init__(form.errors.as_data())


def mover(t, request, pk, columna: str, desde: str = "", datos=None) -> dict:
    """{"columna", "mensaje", "movido"}. `t.preparar(request)` ya corrió; `datos`, lo que llena el form de `pide`."""
    destino = t.columna(columna)
    if destino is None:
        raise MovimientoNegado("Esa columna no existe en el tablero. Recarga la página.")
    try:
        visible = t.consulta(request).get(pk=pk)
    except (ObjectDoesNotExist, ValueError, TypeError, ValidationError):
        raise Http404("Tarjeta no encontrada") from None
    # Bloqueada hasta el final: dos movimientos simultáneos de la misma tarjeta se forman y el segundo ve dónde la dejó
    # el primero.
    objeto = type(visible)._default_manager.select_for_update().get(pk=visible.pk)
    titulo = t.titulo_de(objeto)
    actual = t.columna_de(objeto)
    if desde and actual != desde:
        donde = t.columna(actual)
        texto = (
            f"«{titulo}» ya estaba en «{donde.titulo}»: alguien más la movió. Recarga para ver el tablero al día."
            if donde
            else f"«{titulo}» ya no está en este tablero: alguien más la movió. Recarga la página."
        )
        raise YaSeMovio(texto, actual)
    if actual == destino.valor:
        return {"columna": destino.valor, "mensaje": f"«{titulo}» ya estaba en «{destino.titulo}».", "movido": False}
    if not t.puede_mover(objeto, request.user):
        raise MovimientoNegado(f"«{titulo}» no se puede mover.")
    if destino.pide:
        # Después de ver dónde está: si otra persona ya la movió, el 409 importa más que un campo vacío.
        form = t.formulario_pide(destino, datos or {})
        if not form.is_valid():
            raise FormularioInvalido(form)
        mensaje = t.mover(objeto, destino.valor, request.user, datos=form.cleaned_data)
    else:
        mensaje = t.mover(objeto, destino.valor, request.user)
    return {"columna": destino.valor, "mensaje": mensaje or f"«{titulo}» pasó a «{destino.titulo}».", "movido": True}
