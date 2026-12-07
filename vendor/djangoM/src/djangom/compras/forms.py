"""Formularios de compras: encabezado de la orden, partidas, recepción, factura del proveedor y pago.

Las partidas usan el renglón común de la captura (`documentos.forms.PartidaForm`) con otra etiqueta: el campo se sigue
llamando `precio_unitario` porque es el contrato de `djangom/documentos/captura.js`; aquí guarda el costo unitario.
"""

import uuid

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import reverse_lazy
from django.utils.text import format_lazy

from djangom import permisos
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.forms import FECHA, PartidaForm, UsuarioField, producto_de, renglones
from djangom.formato import CampoNumero
from djangom.organizacion.activa import de_organizacion
from djangom.sat import FormaPago, MetodoPago, Moneda
from djangom.ui.widgets import Autocompletar

from . import inventario
from .models import OrdenCompra
from .servicios import CAMPOS_ORDEN, DatosPartida

# El autocompletar del proveedor ofrece solo proveedores, los mismos que acepta ProveedorField.
BUSCAR_PROVEEDOR = format_lazy("{}?tipo=proveedor", reverse_lazy("djangom_contactos:buscar"))


class ProveedorField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return f"{obj.nombre}{f' · {obj.rfc}' if obj.rfc else ''}"


def _proveedores(usuario, actual_id=None):
    filtro = Q(activo=True, es_proveedor=True) | (Q(pk=actual_id) if actual_id else Q(pk__in=[]))
    return permisos.visibles(usuario, Contacto.objects.filter(filtro)).order_by("nombre")


class OrdenForm(forms.ModelForm):
    """Encabezado de la orden. El proveedor se elige con el autocompletar de contactos (su JSON ya respeta lo que el
    usuario ve); el field solo acepta proveedores activos."""

    token = forms.UUIDField(required=False, widget=forms.HiddenInput)
    proveedor = ProveedorField(
        queryset=Contacto.objects.none(), widget=Autocompletar(BUSCAR_PROVEEDOR),
        error_messages={"invalid_choice": "Elige un proveedor activo de la lista."},
    )  # fmt: skip
    comprador = UsuarioField(queryset=get_user_model().objects.none(), required=False, empty_label="Sin comprador")
    almacen_id = forms.TypedChoiceField(label="Almacén de destino", coerce=int, required=False, empty_value=None)

    class Meta:
        model = OrdenCompra
        fields = [c for c in CAMPOS_ORDEN if c != "almacen_id"]
        widgets = {
            "fecha": FECHA,
            "fecha_esperada": FECHA,
            "notas": forms.Textarea(attrs={"rows": 3}),
            "notas_internas": forms.Textarea(attrs={"rows": 3}),
            "tipo_cambio": CampoNumero(),
            "dias_credito": forms.NumberInput(attrs={"inputmode": "numeric", "min": 0}),
        }
        labels = {"notas": "Notas para el proveedor", "notas_internas": "Notas internas"}
        help_texts = {"notas": "Salen en el PDF.", "notas_internas": "Solo las ve el equipo."}

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        actual = self.instance
        self.fields["proveedor"].queryset = _proveedores(usuario, actual.proveedor_id)
        usuarios = Q(is_active=True) | (Q(pk=actual.comprador_id) if actual.comprador_id else Q(pk__in=[]))
        self.fields["comprador"].queryset = get_user_model().objects.filter(usuarios).order_by("first_name", "username")
        if ajuste("COMPRAS_ALCANCE_POR_COMPRADOR", False) and not permisos.puede(usuario, "compras.administrar"):
            # Con «solo mis compras», quien no administra no se la puede pasar a otro: dejaría de verla.
            self.fields["comprador"].disabled = True
        opciones = inventario.almacenes()
        if opciones:
            self.fields["almacen_id"].choices = [("", "El almacén por defecto")] + [(a.pk, str(a)) for a in opciones]
            self.initial.setdefault("almacen_id", actual.almacen_id)
        else:
            del self.fields["almacen_id"]
        self.fields["fecha"].required = True
        if not self.is_bound and actual.pk is None:
            self.initial.setdefault("token", uuid.uuid4())

    def datos(self) -> dict:
        datos = {c: self.cleaned_data.get(c) for c in CAMPOS_ORDEN if c in self.fields}
        if self.fields["comprador"].disabled:
            datos["comprador"] = self.instance.comprador or self.usuario
        if datos.get("dias_credito") is None:
            datos["dias_credito"] = 0
        return datos


class PartidaCompraForm(PartidaForm):
    precio_unitario = forms.DecimalField(
        label="Costo unitario", required=False, max_digits=14, decimal_places=4,
        widget=CampoNumero(attrs={"min": "0"}, minimo=2),
    )  # fmt: skip


class PartidasBase(forms.BaseFormSet):
    def clean(self):
        tope = ajuste("COMPRAS_MAX_PARTIDAS", 200)
        if self.total_form_count() > tope:
            raise ValidationError(f"Una orden lleva hasta {tope} partidas.")


def partidas_formset(*args, **kwargs):
    tope = ajuste("COMPRAS_MAX_PARTIDAS", 200)
    clase = forms.formset_factory(
        PartidaCompraForm, formset=PartidasBase, extra=0, can_delete=True, can_order=True, max_num=tope,
        absolute_max=tope + 1,
    )  # fmt: skip
    kwargs.setdefault("prefix", "partidas")
    return clase(*args, **kwargs)


def inicial_de(orden) -> list[dict]:
    """Los renglones de una orden guardada, para la captura."""
    return [
        {
            "id": p.pk, "producto": p.producto_id, "buscar": f"{p.codigo} · {p.producto.nombre}" if p.producto_id else "",
            "descripcion": p.descripcion, "cantidad": p.cantidad.normalize(), "precio_unitario": p.costo_unitario,
            "descuento_porcentaje": p.descuento_porcentaje or None, "ORDER": i, "unidad": p.unidad_texto,
        }
        for i, p in enumerate(orden.partidas.select_related("producto"), start=1)
    ]  # fmt: skip


def filas_de(formset) -> list[tuple]:
    """[(form, DatosPartida)] en orden, sin los quitados, los vacíos ni los que ya traen errores de forma. Llamar
    después de `formset.is_valid()`."""
    filas = []
    for form in renglones(formset):
        datos = getattr(form, "cleaned_data", {})
        if form.errors or not datos or form.vacia():
            continue
        producto = producto_de(datos)
        if producto is False:
            form.add_error("buscar", f"No hay un producto con el código «{datos['buscar'].strip()}».")
            producto = None
        if datos.get("cantidad") is None:
            form.add_error("cantidad", "Escribe la cantidad.")
        if form.errors:
            continue
        filas.append((form, DatosPartida(
            producto=producto, descripcion=datos.get("descripcion") or "", cantidad=datos.get("cantidad") or 0,
            costo_unitario=datos.get("precio_unitario"), descuento_porcentaje=datos.get("descuento_porcentaje") or 0,
            id=datos.get("id"),
        )))  # fmt: skip
    return filas


class RecepcionForm(forms.Form):
    """Cuánto llegó de cada partida pendiente (`cantidad_<pk>`, con lo pendiente de inicial)."""

    fecha = forms.DateField(widget=FECHA)
    notas = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, orden, pendientes: dict, **kwargs):
        super().__init__(*args, **kwargs)
        self.renglones = []
        for partida in orden.partidas.all():
            if partida.pk not in pendientes:
                continue
            nombre = f"cantidad_{partida.pk}"
            self.fields[nombre] = forms.DecimalField(
                label=partida.descripcion[:80], required=False, max_digits=14, decimal_places=4, min_value=0,
                initial=pendientes[partida.pk].normalize(), widget=CampoNumero(attrs={"min": "0"}),
            )  # fmt: skip
            self.renglones.append((partida, pendientes[partida.pk], self[nombre]))
        opciones = inventario.almacenes()
        if opciones:
            defecto = orden.almacen_id or next((a.pk for a in opciones if a.por_defecto), None)
            self.fields["almacen"] = forms.TypedChoiceField(
                label="Almacén", coerce=int, choices=[(a.pk, str(a)) for a in opciones], initial=defecto
            )

    def cantidades(self) -> dict:
        return {int(n.split("_", 1)[1]): v for n, v in self.cleaned_data.items() if n.startswith("cantidad_")}


class FacturaForm(forms.Form):
    """Alta de la factura del proveedor. Con XML basta subirlo (el proveedor sale del RFC del emisor); sin él se
    capturan folio, fecha y montos. Las órdenes se eligen entre las del proveedor que ya son compromiso."""

    xml = forms.FileField(label="XML del CFDI", required=False, help_text="Con el XML se llena todo lo demás.")
    pdf = forms.FileField(label="PDF de la factura", required=False)
    proveedor = ProveedorField(
        queryset=Contacto.objects.none(), required=False,
        widget=Autocompletar(BUSCAR_PROVEEDOR),
        error_messages={"invalid_choice": "Elige un proveedor activo de la lista."},
    )  # fmt: skip
    ordenes = forms.ModelMultipleChoiceField(
        label="Órdenes de compra", queryset=OrdenCompra.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
    )  # fmt: skip
    serie = forms.CharField(required=False, max_length=25)
    folio = forms.CharField(required=False, max_length=40)
    uuid = forms.CharField(label="Folio fiscal (UUID)", required=False, max_length=36)
    fecha = forms.DateField(label="Fecha de la factura", required=False, widget=FECHA)
    vencimiento = forms.DateField(
        label="Vence el", required=False, widget=FECHA, help_text="Vacío: la fecha más los días de crédito de la orden."
    )
    subtotal = forms.DecimalField(required=False, max_digits=14, decimal_places=2, widget=CampoNumero(minimo=2))
    descuento = forms.DecimalField(required=False, max_digits=14, decimal_places=2, widget=CampoNumero(minimo=2))
    traslados = forms.DecimalField(
        label="Impuestos trasladados", required=False, max_digits=14, decimal_places=2, widget=CampoNumero(minimo=2)
    )
    retenciones = forms.DecimalField(
        label="Impuestos retenidos", required=False, max_digits=14, decimal_places=2, widget=CampoNumero(minimo=2)
    )
    total = forms.DecimalField(required=False, max_digits=14, decimal_places=2, widget=CampoNumero(minimo=2))
    moneda = forms.ChoiceField(choices=Moneda.choices, initial=Moneda.MXN, required=False)
    tipo_cambio = forms.DecimalField(
        label="Tipo de cambio", required=False, max_digits=14, decimal_places=6, widget=CampoNumero()
    )
    metodo_pago = forms.ChoiceField(
        label="Método de pago", required=False, choices=[("", "—")] + list(MetodoPago.choices)
    )
    forma_pago = forms.ChoiceField(
        label="Forma de pago",
        required=False,
        choices=[("", "—")] + [(f.value, f"{f.value} · {f.label}") for f in FormaPago],
    )
    notas = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proveedor"].queryset = _proveedores(usuario)
        ordenes = de_organizacion(permisos.visibles(usuario, OrdenCompra)).filter(
            estado__in=["enviada", "recibida_parcial", "recibida"]
        )
        self.fields["ordenes"].queryset = ordenes.select_related("proveedor").order_by("-fecha", "-pk")

    def datos(self) -> dict:
        """Lo capturado para servicios.registrar_factura (sin vacíos: con XML manda el CFDI)."""
        campos = ("proveedor", "serie", "folio", "uuid", "fecha", "vencimiento", "subtotal", "descuento", "traslados",
                  "retenciones", "total", "moneda", "tipo_cambio", "metodo_pago", "forma_pago", "notas")  # fmt: skip
        return {c: self.cleaned_data[c] for c in campos if self.cleaned_data.get(c) not in (None, "")}


class PagoForm(forms.Form):
    monto = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0, widget=CampoNumero(minimo=2))
    fecha = forms.DateField(label="Fecha de pago", widget=FECHA)
    forma_pago = forms.ChoiceField(
        label="Forma de pago",
        required=False,
        choices=[("", "—")] + [(f.value, f"{f.value} · {f.label}") for f in FormaPago],
    )
    referencia = forms.CharField(label="Referencia bancaria", required=False, max_length=100)
    notas = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))
    grupo = forms.UUIDField(required=False, widget=forms.HiddenInput)
