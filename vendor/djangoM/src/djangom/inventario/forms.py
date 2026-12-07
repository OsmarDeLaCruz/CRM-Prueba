"""Formularios del inventario. Validan lo que ve el usuario; los números y la escritura los revisa `servicios`."""

from django import forms
from django.core.exceptions import ValidationError

from djangom.catalogo.forms import CategoriaChoice
from djangom.catalogo.models import Producto

from . import servicios
from .models import Almacen, Tipo

TEXTOS_TIPO = {
    Tipo.ENTRADA: ("Nueva entrada", "Piezas que llegan a un almacén, a su costo unitario."),
    Tipo.SALIDA: ("Nueva salida", "Piezas que salen de un almacén; salen a su costo promedio."),
    Tipo.TRASPASO: ("Nuevo traspaso", "Piezas que pasan de un almacén a otro, con su costo promedio."),
    Tipo.AJUSTE: ("Nuevo ajuste", "Corrige la existencia: una cantidad positiva suma y una negativa resta."),
}
NUMERO = {"inputmode": "decimal", "autocomplete": "off"}


def almacenes_activos():
    return Almacen.objects.filter(activo=True)


class CampoProducto(forms.CharField):
    """El producto por su código (sin importar mayúsculas). inventario.js propone códigos desde el JSON de búsqueda
    del catálogo; sin JS se escribe el código y basta."""

    def __init__(self, **kwargs):
        kwargs.setdefault("label", "Producto")
        kwargs.setdefault("max_length", 40)
        kwargs.setdefault("help_text", "Escribe el código o parte del nombre y elige de la lista.")
        super().__init__(**kwargs)
        self.widget.attrs.update({"autocomplete": "off", "data-dm-inv-producto": "", "spellcheck": "false"})

    def clean(self, valor):
        codigo = " ".join((super().clean(valor) or "").split())
        if not codigo:
            return None
        producto = Producto.objects.filter(codigo__iexact=codigo).first()
        if producto is None:
            raise ValidationError(f"No hay un producto con el código «{codigo}».")
        if not producto.inventariable:
            raise ValidationError(f"«{producto}» no lleva inventario: en el catálogo no es inventariable.")
        return producto


class CampoCantidad(forms.CharField):
    """Un número de hasta 4 decimales, revisado con la misma regla que el servicio."""

    def __init__(self, *, positiva=True, **kwargs):
        self.positiva = positiva
        kwargs.setdefault("max_length", 24)
        super().__init__(**kwargs)
        self.widget.attrs.update(NUMERO)

    def clean(self, valor):
        valor = super().clean(valor)
        if valor in (None, ""):
            return None
        return servicios.a_cantidad(valor, self.label or "La cantidad", positiva=self.positiva)


class MovimientoForm(forms.Form):
    """Alta manual de una entrada, salida, traspaso o ajuste. Los campos dependen del `tipo`."""

    producto = CampoProducto()
    almacen = forms.ModelChoiceField(almacenes_activos(), label="Almacén", empty_label=None)
    origen = forms.ModelChoiceField(almacenes_activos(), label="Sale de", empty_label=None)
    destino = forms.ModelChoiceField(almacenes_activos(), label="Entra a", empty_label=None)
    cantidad = CampoCantidad(label="Cantidad")
    costo = CampoCantidad(label="Costo unitario", positiva=False, required=False)
    motivo = forms.CharField(label="Motivo", max_length=200, required=False)

    def __init__(self, tipo: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tipo = tipo
        quitar = {"origen", "destino"} if tipo != Tipo.TRASPASO else {"almacen"}
        if tipo not in (Tipo.ENTRADA, Tipo.AJUSTE):
            quitar.add("costo")
        for campo in quitar:
            del self.fields[campo]
        defecto = Almacen.objects.filter(por_defecto=True, activo=True).first()
        if "almacen" in self.fields and defecto is not None:
            self.fields["almacen"].initial = defecto.pk
        if tipo == Tipo.ENTRADA:
            self.fields["costo"].required = True
            self.fields["costo"].help_text = "Sin impuestos; 0 si no costó."
        if tipo == Tipo.AJUSTE:
            self.fields["cantidad"] = CampoCantidad(label="Cantidad", positiva=False, help_text="Negativa para restar.")
            self.fields["costo"].help_text = "Solo si suma; vacío: al costo promedio."
            self.fields["motivo"].required = True
        self.order_fields(["producto", "almacen", "origen", "destino", "cantidad", "costo", "motivo"])

    def clean_cantidad(self):
        cantidad = self.cleaned_data.get("cantidad")
        if self.tipo == Tipo.AJUSTE and cantidad == 0:
            raise ValidationError("Un ajuste de cero no mueve nada.")
        return cantidad

    def clean_costo(self):
        costo = self.cleaned_data.get("costo")
        if costo is not None and costo < 0:
            raise ValidationError("El costo unitario no puede ser negativo.")
        return costo

    def clean(self):
        datos = super().clean()
        if self.tipo == Tipo.TRASPASO and datos.get("origen") and datos.get("origen") == datos.get("destino"):
            self.add_error("destino", "Elige un almacén distinto del de salida.")
        return datos

    def accion(self) -> tuple[str, dict]:
        """(nombre, datos) de la acción que registra el movimiento: «inventario.entrada», «inventario.salida»…"""
        d = self.cleaned_data
        datos = {"producto": d["producto"].pk, "cantidad": d["cantidad"], "motivo": d.get("motivo", "")}
        if self.tipo == Tipo.TRASPASO:
            datos.update(origen=d["origen"].pk, destino=d["destino"].pk)
        else:
            datos["almacen"] = d["almacen"].pk
        if self.tipo == Tipo.ENTRADA:
            datos["costo"] = d["costo"]
        elif self.tipo == Tipo.AJUSTE:
            datos["costo"] = d.get("costo")
        return f"inventario.{self.tipo}", datos


class RevertirForm(forms.Form):
    motivo = forms.CharField(label="Por qué se revierte", max_length=200)


class FiltroExistencias(forms.Form):
    ESTADOS = [
        ("", "Todos"), ("con_existencia", "Con existencia"), ("bajo_minimo", "Bajo mínimo"),
        ("negativos", "Negativos"), ("apartados", "Con apartado"),
    ]  # fmt: skip

    q = forms.CharField(label="Buscar", required=False, max_length=120)
    almacen = forms.ModelChoiceField(Almacen.objects.all(), label="Almacén", required=False, empty_label="Todos")
    categoria = CategoriaChoice(required=False, label="Categoría", empty_label="Todas")
    estado = forms.ChoiceField(label="Mostrar", required=False, choices=ESTADOS)


class FiltroKardex(forms.Form):
    almacen = forms.ModelChoiceField(Almacen.objects.all(), label="Almacén", required=False, empty_label="Todos")


class AlmacenForm(forms.ModelForm):
    class Meta:
        model = Almacen
        fields = ["nombre", "clave", "por_defecto", "activo", "notas"]
        widgets = {"notas": forms.Textarea(attrs={"rows": 2})}

    # Unicidad y restricciones las revisa el servicio: normaliza nombre y clave, y quita la marca de por defecto al
    # anterior antes de validar (aquí la restricción de «uno solo por defecto» rechazaría el cambio).
    def validate_unique(self):
        pass

    def validate_constraints(self):
        pass

    def datos(self) -> dict:
        return {campo: self.cleaned_data[campo] for campo in self.Meta.fields}


class ConteoNuevoForm(forms.Form):
    almacen = forms.ModelChoiceField(almacenes_activos(), label="Almacén", empty_label=None)
    categoria = CategoriaChoice(
        required=False, label="Categoría", empty_label="Todas", help_text="Solo los productos de esa categoría."
    )
    notas = forms.CharField(label="Notas", required=False, widget=forms.Textarea(attrs={"rows": 2}))
