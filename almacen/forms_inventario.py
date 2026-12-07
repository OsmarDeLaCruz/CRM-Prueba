"""Formularios de las pantallas de almacén: filtros, ajuste manual, traspaso, liberar, conteo y catálogos internos.

Validan forma; las reglas (sin negativos, motivo, claves únicas) las aplican los servicios.
"""

from datetime import date, timedelta

from django import forms
from django.contrib.auth import get_user_model
from djangom.catalogo.models import Producto
from djangom.inventario.models import Almacen, EstadoConteo, Tipo
from djangom.inventario.servicios import a_cantidad, a_costo

from nucleo.models import RazonSocial

from .models import EstadoApartado, Etapa, Marca, Ubicacion

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]  # fmt: skip


class CampoProducto(forms.CharField):
    """El producto inventariable por su clave (sin importar mayúsculas); la plantilla propone claves con <datalist>."""

    def __init__(self, **kwargs):
        kwargs.setdefault("label", "Producto")
        kwargs.setdefault("max_length", 60)
        super().__init__(**kwargs)
        self.widget.attrs.update({"autocomplete": "off", "spellcheck": "false", "list": "almacen-claves",
                                  "placeholder": "Clave del producto"})  # fmt: skip

    def clean(self, valor):
        clave = " ".join((super().clean(valor) or "").split())
        if not clave:
            return None
        producto = Producto.objects.filter(codigo__iexact=clave).first()
        if producto is None:
            raise forms.ValidationError(f"No hay un producto con la clave «{clave}».")
        if not producto.inventariable:
            raise forms.ValidationError(f"{producto.codigo} no lleva inventario.")
        return producto


class CampoCantidad(forms.CharField):
    def __init__(self, *, positiva=True, **kwargs):
        self.positiva = positiva
        kwargs.setdefault("max_length", 24)
        super().__init__(**kwargs)
        self.widget.attrs.update({"inputmode": "decimal", "autocomplete": "off"})

    def clean(self, valor):
        valor = super().clean(valor)
        if valor in (None, ""):
            return None
        return a_cantidad(valor.replace(",", ""), self.label or "La cantidad", positiva=self.positiva)


class CampoCosto(forms.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 24)
        super().__init__(**kwargs)
        self.widget.attrs.update({"inputmode": "decimal", "autocomplete": "off"})

    def clean(self, valor):
        valor = super().clean(valor)
        return None if valor in (None, "") else a_costo(valor.replace(",", ""))


def _opciones(qs, vacio: str):
    return [("", vacio), *[(str(o.pk), str(o)) for o in qs]]


class FiltroInventario(forms.Form):
    MODOS = [("", "Todas las claves"), ("con", "Con existencia"), ("bajo_minimo", "Bajo mínimo"),
             ("apartados", "Con apartado")]  # fmt: skip
    q = forms.CharField(required=False, max_length=120, label="Buscar")
    modo = forms.ChoiceField(choices=MODOS, required=False, label="Mostrar")
    marca = forms.ModelChoiceField(Marca.objects.all(), required=False, empty_label="Todas las marcas")
    ubicacion = forms.ModelChoiceField(
        Ubicacion.objects.select_related("almacen"), required=False, empty_label="Todas las ubicaciones",
        label="Ubicación",
    )  # fmt: skip

    def __init__(self, *args, almacen=None, **kwargs):
        super().__init__(*args, **kwargs)
        if almacen is not None:
            self.fields["ubicacion"].queryset = self.fields["ubicacion"].queryset.filter(almacen=almacen)
        for campo in self.fields.values():
            campo.widget.attrs.setdefault("data-autosubmit", "")


class CampoEmpresa(forms.ModelChoiceField):
    """La empresa en cuyo almacén se registra. Con empresa activa es solo ésa; con «Todas», hay que elegirla."""

    def __init__(self, **kwargs):
        super().__init__(RazonSocial.objects.activas(), label="Empresa", empty_label="Elige la empresa", **kwargs)


def _fijar_empresa(form, empresa) -> None:
    if empresa is not None:
        campo = form.fields["empresa"]
        campo.queryset, campo.empty_label, campo.initial = RazonSocial.objects.filter(pk=empresa.pk), None, empresa


class AjusteForm(forms.Form):
    MODOS = [("nueva", "Existencia nueva"), ("diferencia", "Diferencia (+/−)")]
    producto = CampoProducto()
    empresa = CampoEmpresa()
    modo = forms.ChoiceField(choices=MODOS, label="Tipo de captura", initial="nueva")
    cantidad = CampoCantidad(positiva=False, label="Cantidad")
    motivo = forms.CharField(
        label="Motivo", max_length=200,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Material dañado, conteo cíclico, corrección de captura…"}),
    )  # fmt: skip

    def __init__(self, *args, empresa=None, **kwargs):
        super().__init__(*args, **kwargs)
        _fijar_empresa(self, empresa)

    def clean_motivo(self):
        motivo = " ".join(self.cleaned_data["motivo"].split())
        if not motivo:
            raise forms.ValidationError("Escribe el motivo del ajuste.")
        return motivo


class TraspasoForm(forms.Form):
    producto = CampoProducto()
    origen = forms.ModelChoiceField(Almacen.objects.filter(activo=True), label="Sale de")
    destino = forms.ModelChoiceField(Almacen.objects.filter(activo=True), label="Entra a")
    cantidad = CampoCantidad(label="Cantidad")
    motivo = forms.CharField(label="Motivo", max_length=200, required=False)

    def __init__(self, *args, almacen=None, **kwargs):
        super().__init__(*args, **kwargs)
        if almacen is not None:
            # Con empresa activa solo sus almacenes: entre empresas no se traspasa.
            for campo in ("origen", "destino"):
                self.fields[campo].queryset = Almacen.objects.filter(activo=True, razon_social=almacen.razon_social)

    def clean(self):
        datos = super().clean()
        if datos.get("origen") and datos.get("origen") == datos.get("destino"):
            self.add_error("destino", "Elige un almacén distinto al de salida.")
        return datos


class FiltroApartados(forms.Form):
    ESTADOS = [("activo", "Activos"), ("consumido", "Consumidos"), ("liberado", "Liberados"),
               ("vencido", "Vencidos"), ("todos", "Todos")]  # fmt: skip
    q = forms.CharField(required=False, max_length=120, label="Buscar")
    estado = forms.ChoiceField(choices=ESTADOS, required=False, label="Estado")
    etapa = forms.ChoiceField(choices=[("", "Todas las etapas"), *Etapa.choices], required=False, label="Etapa")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.widget.attrs.setdefault("data-autosubmit", "")


class LiberarForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo", max_length=500,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "El cliente no lo tomó, se regresó de préstamo, se canceló la remisión…"}),
    )  # fmt: skip


class ConteoNuevoForm(forms.Form):
    empresa = CampoEmpresa(help_text="Se cuenta el almacén de esa empresa.")
    notas = forms.CharField(label="Nombre o notas", max_length=200, required=False,
                            widget=forms.TextInput(attrs={"placeholder": "Inventario anual 2026"}))  # fmt: skip

    def __init__(self, *args, empresa=None, **kwargs):
        super().__init__(*args, **kwargs)
        _fijar_empresa(self, empresa)


class CapturaForm(forms.Form):
    clave = forms.CharField(label="Clave", max_length=60, widget=forms.TextInput(attrs={
        "autofocus": True, "autocomplete": "off", "spellcheck": "false", "list": "almacen-claves",
        "placeholder": "Escanea o escribe la clave",
    }))  # fmt: skip
    contado = CampoCantidad(positiva=False, label="Contado")

    def clean_contado(self):
        valor = self.cleaned_data["contado"]
        if valor is not None and valor < 0:
            raise forms.ValidationError("Lo contado no puede ser negativo.")
        return valor


class CancelarConteoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=200)


def ultimo_dia_mes_anterior(hoy: date) -> date:
    return hoy.replace(day=1) - timedelta(days=1)


class CorteForm(forms.Form):
    """Fecha de corte: un mes (su último día) o un día exacto."""

    mes = forms.TypedChoiceField(choices=[(i, m.capitalize()) for i, m in enumerate(MESES, 1)], coerce=int,
                                 label="Mes")  # fmt: skip
    anio = forms.TypedChoiceField(choices=[], coerce=int, label="Año")
    dia = forms.DateField(label="O un día exacto", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, hoy: date, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["anio"].choices = [(a, str(a)) for a in range(hoy.year, hoy.year - 6, -1)]
        self.hoy = hoy

    def corte(self) -> date:
        datos = self.cleaned_data
        if datos.get("dia"):
            return datos["dia"]
        siguiente = date(datos["anio"] + (datos["mes"] == 12), datos["mes"] % 12 + 1, 1)
        return siguiente - timedelta(days=1)


class MarcaForm(forms.Form):
    nombre = forms.CharField(label="Nombre", max_length=80)
    activa = forms.BooleanField(label="Activa", required=False, initial=True)


class UbicacionForm(forms.Form):
    almacen = forms.ModelChoiceField(Almacen.objects.filter(activo=True), label="Almacén", empty_label=None)
    clave = forms.CharField(label="Clave", max_length=30, widget=forms.TextInput(attrs={"placeholder": "A-03"}))
    descripcion = forms.CharField(label="Descripción", max_length=120, required=False)
    activa = forms.BooleanField(label="Activa", required=False, initial=True)

    def __init__(self, *args, almacen=None, **kwargs):
        super().__init__(*args, **kwargs)
        if almacen is not None:
            self.fields["almacen"].queryset = Almacen.objects.filter(pk=almacen.pk)


ESTADOS_APARTADO = dict(EstadoApartado.choices)


class FiltroMovimientos(forms.Form):
    """Solo describe los filtros GET de movimientos para {% chips_filtros %}: la vista los lee a mano."""

    q = forms.CharField(required=False, label="Buscar")
    tipo = forms.ChoiceField(choices=[("entradas", "Entradas"), ("salidas", "Salidas"), *Tipo.choices],
                             required=False, label="Tipo")  # fmt: skip
    usuario = forms.ModelChoiceField(get_user_model().objects.all(), required=False, label="Usuario")
    producto = forms.ModelChoiceField(Producto.objects.all(), required=False, label="Producto")


class FiltroConteos(forms.Form):
    estado = forms.ChoiceField(choices=[("", "Todos"), *EstadoConteo.choices], required=False, label="Estado")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].widget.attrs["data-autosubmit"] = ""
