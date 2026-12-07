"""El formulario de caja. Las demás pantallas capturan pocos campos y los revisa la acción."""

from django import forms

from djangom.catalogo.models import ListaPrecios
from djangom.contactos.models import Contacto
from djangom.inventario.models import Almacen
from djangom.sat import Moneda

MONEDAS = [(m, m) for m, _ in Moneda.choices[:3]]


class CajaForm(forms.Form):
    nombre = forms.CharField(max_length=80)
    almacen = forms.ModelChoiceField(Almacen.objects.filter(activo=True), label="Almacén")
    lista = forms.ModelChoiceField(ListaPrecios.objects.all(), label="Lista de precios", required=False)
    cliente = forms.ModelChoiceField(
        Contacto.objects.filter(activo=True, es_cliente=True), label="Cliente de mostrador", required=False
    )
    moneda = forms.ChoiceField(choices=MONEDAS, initial="MXN")
    activa = forms.BooleanField(required=False, initial=True)

    def datos(self) -> dict:
        d = self.cleaned_data
        return {
            "nombre": d["nombre"], "almacen": d["almacen"].pk, "lista": d["lista"].pk if d["lista"] else None,
            "cliente": d["cliente"].pk if d["cliente"] else None, "moneda": d["moneda"], "activa": d["activa"],
        }  # fmt: skip
