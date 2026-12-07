"""Formularios de ventas: encabezado, partidas (formset con orden y quitar) y entrega.

Los formularios solo leen y validan la forma de los datos; las reglas viven en `servicios` (precio sugerido, copia del
producto, transiciones). `filas_de` convierte el formset en `servicios.DatosPartida`. El renglón de la captura, los
formularios de motivo y de correo y `repartir` (los errores del servicio al renglón que los causó) son de
djangom.documentos.forms, compartidos con compras.
"""

import uuid

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.urls import reverse_lazy
from django.utils.text import format_lazy

from djangom import permisos
from djangom.catalogo.models import ListaPrecios
from djangom.conf import ajuste
from djangom.contactos.models import Contacto, Direccion
from djangom.documentos.forms import FECHA, PartidaForm, UsuarioField, producto_de, renglones
from djangom.formato import CampoNumero
from djangom.sat import FormaPago, UsoCFDI
from djangom.ui.widgets import Autocompletar
from djangom.web.vistas import id_entero

from . import inventario
from .models import Venta
from .servicios import CAMPOS_VENTA, DatosPartida

# Banco de carga, 2026-10-31: el <select> con los 20 mil clientes hacía pesar la captura 1.1 MB y tardar ~600 ms en
# local (p50 23 s en el VPS bajo carga). Como el proveedor en compras, el cliente se elige con el autocompletar de
# contactos, que solo ofrece clientes activos que el usuario ve; el field sigue validando contra su queryset.
BUSCAR_CLIENTE = format_lazy("{}?tipo=cliente", reverse_lazy("djangom_contactos:buscar"))


class DireccionField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return obj.texto


class VentaForm(forms.ModelForm):
    """Encabezado de la venta. El cliente se elige con el autocompletar de contactos y el field solo acepta contactos
    activos marcados como cliente que el usuario ve (djangom.permisos); la dirección, de las del cliente elegido."""

    token = forms.UUIDField(required=False, widget=forms.HiddenInput)
    vendedor = UsuarioField(queryset=get_user_model().objects.none(), required=False, empty_label="Sin vendedor")
    direccion_entrega = DireccionField(
        queryset=Direccion.objects.none(), required=False, empty_label="Sin dirección", label="Dirección de entrega"
    )

    class Meta:
        model = Venta
        fields = list(CAMPOS_VENTA)
        widgets = {
            "fecha": FECHA,
            "vigencia": FECHA,
            "notas": forms.Textarea(attrs={"rows": 3}),
            "notas_internas": forms.Textarea(attrs={"rows": 3}),
            "tipo_cambio": CampoNumero(),
            "dias_credito": forms.NumberInput(attrs={"inputmode": "numeric", "min": 0}),
            "cliente": Autocompletar(BUSCAR_CLIENTE),
        }
        labels = {"notas": "Notas para el cliente", "notas_internas": "Notas internas", "vigencia": "Vigente hasta"}
        help_texts = {"notas": "Salen en el PDF.", "notas_internas": "Solo las ve el equipo."}

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        actual = self.instance
        clientes = Q(activo=True, es_cliente=True)
        if actual.cliente_id:
            clientes |= Q(pk=actual.cliente_id)
        self.fields["cliente"].queryset = permisos.visibles(usuario, Contacto.objects.filter(clientes)).order_by(
            "nombre"
        )
        usuarios = Q(is_active=True) | (Q(pk=actual.vendedor_id) if actual.vendedor_id else Q(pk__in=[]))
        self.fields["vendedor"].queryset = get_user_model().objects.filter(usuarios).order_by("first_name", "username")
        if ajuste("VENTAS_ALCANCE_POR_VENDEDOR", False) and not permisos.puede(usuario, "ventas.administrar"):
            # Con «solo mis ventas», quien no administra no se la puede pasar a otro: dejaría de verla.
            self.fields["vendedor"].disabled = True
        listas = Q(activa=True) | (Q(pk=actual.lista_id) if actual.lista_id else Q(pk__in=[]))
        self.fields["lista"].queryset = ListaPrecios.objects.filter(listas)
        self.fields["lista"].empty_label = "Precio base"
        # Solo las del cliente que el usuario puede elegir: `calcular` pinta este campo aunque el formulario sea
        # inválido, y con el id de un cliente ajeno enseñaba su dirección completa.
        cliente = self.cliente_id()
        if cliente is not None and self.fields["cliente"].queryset.filter(pk=cliente).exists():
            self.fields["direccion_entrega"].queryset = Direccion.objects.filter(contacto_id=cliente)
        else:
            self.fields["direccion_entrega"].queryset = Direccion.objects.none()
        self.fields["uso_cfdi"].choices = [("", "El del cliente")] + [
            (u.value, f"{u.value} · {u.label}") for u in UsoCFDI
        ]
        self.fields["forma_pago"].choices = [("", "Por definir al cobrar")] + [
            (f.value, f"{f.value} · {f.label}") for f in FormaPago
        ]
        self.fields["metodo_pago"].choices = [("", "Según la condición")] + list(self.fields["metodo_pago"].choices)[1:]
        self.fields["fecha"].required = True
        if not self.is_bound and actual.pk is None:
            self.initial.setdefault("token", uuid.uuid4())

    def cliente_id(self):
        """El cliente elegido (en lo enviado) o el de la venta, para las direcciones."""
        if self.is_bound:
            return id_entero(self.data.get(self.add_prefix("cliente")) or "")
        return self.initial.get("cliente") or self.instance.cliente_id

    def datos(self) -> dict:
        datos = {c: self.cleaned_data.get(c) for c in CAMPOS_VENTA}
        datos["metodo_pago"] = datos["metodo_pago"] or ""
        datos["forma_pago"] = datos["forma_pago"] or ""
        datos["uso_cfdi"] = datos["uso_cfdi"] or ""
        if self.fields["vendedor"].disabled:
            datos["vendedor"] = self.instance.vendedor or self.usuario
        if datos["dias_credito"] is None:
            datos["dias_credito"] = 0
        return datos


class PartidasBase(forms.BaseFormSet):
    def clean(self):
        tope = ajuste("VENTAS_MAX_PARTIDAS", 200)
        if self.total_form_count() > tope:
            raise ValidationError(f"Una venta lleva hasta {tope} partidas.")


def partidas_formset(*args, **kwargs):
    tope = ajuste("VENTAS_MAX_PARTIDAS", 200)
    clase = forms.formset_factory(
        PartidaForm, formset=PartidasBase, extra=0, can_delete=True, can_order=True, max_num=tope, absolute_max=tope + 1
    )
    kwargs.setdefault("prefix", "partidas")
    return clase(*args, **kwargs)


def inicial_de(venta) -> list[dict]:
    """Los renglones de una venta guardada, para la captura."""
    return [
        {
            "id": p.pk, "producto": p.producto_id, "buscar": f"{p.codigo} · {p.producto.nombre}" if p.producto_id else "",
            "descripcion": p.descripcion, "cantidad": p.cantidad.normalize(), "precio_unitario": p.precio_unitario,
            "descuento_porcentaje": p.descuento_porcentaje or None, "ORDER": i, "unidad": p.unidad_texto,
        }
        for i, p in enumerate(venta.partidas.select_related("producto"), start=1)
    ]  # fmt: skip


def filas_de(formset) -> list[tuple]:
    """[(form, DatosPartida)] en orden, sin los quitados, los vacíos ni los que ya traen errores de forma. Un código
    escrito sin producto que no existe queda como error en su renglón. Llamar después de `formset.is_valid()`."""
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
            precio_unitario=datos.get("precio_unitario"), descuento_porcentaje=datos.get("descuento_porcentaje") or 0,
            id=datos.get("id"),
        )))  # fmt: skip
    return filas


class EntregaForm(forms.Form):
    """Cuánto sale de cada partida pendiente (`cantidad_<pk>`, con lo pendiente de inicial)."""

    fecha = forms.DateField(widget=FECHA)
    notas = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, venta, pendientes: dict, **kwargs):
        super().__init__(*args, **kwargs)
        self.renglones = []
        for partida in venta.partidas.all():
            if partida.pk not in pendientes:
                continue
            nombre = f"cantidad_{partida.pk}"
            self.fields[nombre] = forms.DecimalField(
                label=partida.descripcion[:80], required=False, max_digits=14, decimal_places=4, min_value=0,
                initial=pendientes[partida.pk].normalize(),
                widget=CampoNumero(attrs={"min": "0"}),
            )  # fmt: skip
            self.renglones.append((partida, pendientes[partida.pk], self[nombre]))
        opciones = inventario.almacenes()
        if opciones:
            self.fields["almacen"] = forms.TypedChoiceField(
                label="Almacén", coerce=int, choices=[(a.pk, str(a)) for a in opciones],
                initial=next((a.pk for a in opciones if a.por_defecto), None),
            )  # fmt: skip

    def cantidades(self) -> dict:
        return {int(n.split("_", 1)[1]): v for n, v in self.cleaned_data.items() if n.startswith("cantidad_")}
