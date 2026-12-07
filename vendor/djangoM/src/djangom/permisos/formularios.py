"""Campos de formulario que solo llena quien tiene un permiso: costos, precios de proveedor, márgenes.

    class PartidaForm(permisos.CamposPorPermiso, forms.ModelForm):
        campos_por_permiso = {"costo": "compras.editar", "margen": "reportes.ver"}

    form = PartidaForm(request.POST or None, instance=partida, usuario=request.user)

Origen: coebsa 3610174, 9deda51, 70b16d3 y 147cd4a, cuatro arreglos caso por caso de lo mismo: quien no ve costos de
compra recibía el formulario con el campo escondido en la plantilla, y un POST armado a mano lo cambiaba igual.
"""

from django.core.exceptions import ImproperlyConfigured

from .nucleo import puede


class CamposPorPermiso:
    """Quita del formulario cada campo de `campos_por_permiso` ({campo: "modulo.nivel"}) que `usuario` no puede llenar.

    Fuera de `fields`, el campo no se pinta, no se valida y su POST no llega a `cleaned_data`: un ModelForm conserva lo
    que el registro ya tenía (o el default del modelo al crear). Sin `usuario` se quitan todos: un formulario que olvida
    pasarlo no debe mostrar costos. Si la subclase recibe `usuario` en su `__init__`, se lo pasa a `super()`.
    `campos_quitados` dice cuáles salieron, para no pintar sus columnas.
    """

    campos_por_permiso: dict[str, str] = {}

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        quitados = []
        for campo, permiso in self.campos_por_permiso.items():
            if campo not in self.fields:
                raise ImproperlyConfigured(f"{type(self).__name__}.campos_por_permiso: no hay campo {campo!r}.")
            if not puede(usuario, permiso):
                del self.fields[campo]
                quitados.append(campo)
        self.campos_quitados = tuple(quitados)
