"""Formularios que comparten los documentos con partidas (ventas, compras).

El renglón de la captura (`PartidaForm`) es el contrato de `captura.js` y de `_partida.html`: el campo del monto se
llama `precio_unitario` aunque en compras guarde el costo (ahí se cambia su etiqueta). `renglones` ordena el formset
como lo dejó el JS y `repartir` devuelve los errores del servicio («partidas-<i>-<campo>») al renglón que los causó.
"""

from django import forms
from django.core.exceptions import ValidationError

from djangom.catalogo.models import Producto
from djangom.formato import CampoNumero

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def nombre_de_usuario(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


class UsuarioField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return nombre_de_usuario(obj)


class PartidaForm(forms.Form):
    """Un renglón de la captura. `producto` es el id que deja el autocompletar; sin JS, `buscar` con el código exacto
    también lo encuentra. Sin producto, es una partida libre con su descripción."""

    id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    producto = forms.IntegerField(required=False, widget=forms.HiddenInput)
    buscar = forms.CharField(
        label="Producto", required=False, max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "placeholder": "Código o nombre"}),
    )  # fmt: skip
    descripcion = forms.CharField(
        label="Descripción", required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 1})
    )
    cantidad = forms.DecimalField(
        label="Cantidad", required=False, max_digits=14, decimal_places=4,
        widget=CampoNumero(attrs={"min": "0"}),
    )  # fmt: skip
    precio_unitario = forms.DecimalField(
        label="Precio unitario", required=False, max_digits=14, decimal_places=4,
        widget=CampoNumero(attrs={"min": "0"}, minimo=2),
    )  # fmt: skip
    descuento_porcentaje = forms.DecimalField(
        label="Desc. %", required=False, max_digits=5, decimal_places=2, min_value=0, max_value=100,
        widget=CampoNumero(attrs={"min": "0", "max": "100"}),
    )  # fmt: skip

    def vacia(self) -> bool:
        datos = getattr(self, "cleaned_data", {})
        return not any(datos.get(c) not in (None, "") for c in ("producto", "buscar", "descripcion", "precio_unitario"))


def producto_de(datos: dict):
    """El producto del renglón: el id que dejó el autocompletar o, sin él, el código exacto escrito en `buscar`.
    None si no se eligió ninguno (partida libre); False si se escribió un código que no existe."""
    if datos.get("producto"):
        return Producto.objects.filter(pk=datos["producto"]).first()
    texto = (datos.get("buscar") or "").strip()
    if texto:
        codigo = texto.split(" · ", 1)[0].strip()
        return Producto.objects.filter(codigo__iexact=codigo).first() or False
    return None


def renglones(formset) -> list:
    """Los renglones en el orden de ORDER (el que deja el JS al mover), sin los quitados. A diferencia de
    `formset.ordered_forms`, funciona también con renglones inválidos: la vista previa los necesita."""
    vivos = []
    for indice, form in enumerate(formset.forms):
        datos = getattr(form, "cleaned_data", {})
        if datos.get("DELETE"):
            continue
        orden = datos.get("ORDER")
        vivos.append((orden if orden is not None else 10**6 + indice, indice, form))
    return [form for *_, form in sorted(vivos, key=lambda v: v[:2])]


def repartir(error: ValidationError, form, filas) -> None:
    """Los errores del servicio al campo que los causó: «partidas-<i>-<campo>» al renglón i de `filas`; los del
    encabezado a su campo; los generales al formulario."""
    if not hasattr(error, "error_dict"):
        form.add_error(None, error)
        return
    for llave, errores in error.message_dict.items():
        if llave.startswith("partidas-"):
            _, indice, campo = llave.split("-", 2)
            renglon = filas[int(indice)][0]
            renglon.add_error(campo if campo in renglon.fields else None, errores)
        elif llave in form.fields:
            form.add_error(llave, errores)
        else:
            form.add_error(None, errores)


class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))


class CorreoForm(forms.Form):
    para = forms.CharField(label="Para", max_length=500, help_text="Varios, separados por coma.")
    copia = forms.CharField(label="Con copia", required=False, max_length=500)
    asunto = forms.CharField(label="Asunto", max_length=200)
    mensaje = forms.CharField(
        label="Mensaje", required=False, max_length=5000, widget=forms.Textarea(attrs={"rows": 6})
    )
