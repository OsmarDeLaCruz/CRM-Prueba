"""Formularios de las pantallas de compras: solicitud manual, generar órdenes, captura de la orden con su ficha,
recepción con los datos de COEBSA y autorizadores.

El proveedor se elige en un select de proveedores activos, no con el autocompletar de djangom.contactos: esas rutas
no están montadas en COEBSA (los proveedores son de catalogos).
"""

import uuid

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q
from djangom.compras.forms import PartidaCompraForm, PartidasBase, RecepcionForm, inicial_de
from djangom.compras.models import OrdenCompra
from djangom.compras.servicios import CAMPOS_ORDEN
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.forms import FECHA
from djangom.formato import CampoNumero

from comercial.models import Cotizacion
from nucleo.models import RazonSocial
from operacion.models import OrdenTrabajo

from .models import Autorizador, FichaOrdenCompra, FichaPartidaCompra, MedioRecepcion, Urgencia


class ContactoField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return f"{obj.nombre}{f' · {obj.rfc}' if obj.rfc else ''}"


class OTField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return f"{obj.folio} · {obj.cliente}" if obj.cliente_id else obj.folio


class UsuarioField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return obj.get_full_name() or obj.get_username()


def proveedores(actual_id=None):
    filtro = Q(activo=True, es_proveedor=True) | (Q(pk=actual_id) if actual_id else Q(pk__in=[]))
    return Contacto.objects.filter(filtro).order_by("nombre")


def clientes():
    return Contacto.objects.filter(activo=True, es_cliente=True).order_by("nombre")


class SolicitudForm(forms.Form):
    """Alta manual de una solicitud: encabezado y hasta 10 renglones libres o de catálogo (`codigo_<i>`)."""

    RENGLONES = 10
    razon_social = forms.ModelChoiceField(label="Razón social", queryset=RazonSocial.objects.activas())
    cliente = ContactoField(label="Para el cliente", queryset=Contacto.objects.none(), required=False,
                            empty_label="Inventario o uso interno")  # fmt: skip
    orden_trabajo = OTField(label="Orden de trabajo", queryset=OrdenTrabajo.objects.none(), required=False,
                            empty_label="Ninguna")  # fmt: skip
    proveedor_sugerido = ContactoField(label="Proveedor sugerido", queryset=Contacto.objects.none(), required=False,
                                       empty_label="Sin proveedor sugerido")  # fmt: skip
    urgencia = forms.ChoiceField(choices=Urgencia.choices, initial=Urgencia.NORMAL)
    notas = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = clientes()
        self.fields["orden_trabajo"].queryset = (
            OrdenTrabajo.objects.select_related("cliente").exclude(estado__in=["cerrada", "cancelada"]).order_by("-pk")
        )
        self.fields["proveedor_sugerido"].queryset = proveedores()
        self.renglones = []
        for i in range(self.RENGLONES):
            self.fields[f"codigo_{i}"] = forms.CharField(label="Código", required=False, max_length=40)
            self.fields[f"descripcion_{i}"] = forms.CharField(label="Descripción", required=False, max_length=300)
            self.fields[f"cantidad_{i}"] = forms.DecimalField(
                label="Cantidad", required=False, max_digits=14, decimal_places=4, min_value=0,
                widget=CampoNumero(attrs={"min": "0"}),
            )  # fmt: skip
            self.renglones.append((self[f"codigo_{i}"], self[f"descripcion_{i}"], self[f"cantidad_{i}"]))

    def clean(self):
        from djangom.catalogo.models import Producto

        datos = super().clean()
        partidas = []
        for i in range(self.RENGLONES):
            codigo = (datos.get(f"codigo_{i}") or "").strip()
            descripcion = (datos.get(f"descripcion_{i}") or "").strip()
            cantidad = datos.get(f"cantidad_{i}")
            if not (codigo or descripcion or cantidad):
                continue
            producto = Producto.objects.filter(codigo__iexact=codigo).first() if codigo else None
            if codigo and producto is None and not descripcion:
                self.add_error(f"codigo_{i}", f"No hay un producto con el código «{codigo}»; escribe la descripción.")
            elif not (producto or descripcion):
                self.add_error(f"descripcion_{i}", "Escribe la descripción.")
            if not cantidad:
                self.add_error(f"cantidad_{i}", "Escribe la cantidad.")
            partidas.append({"producto": producto, "codigo": codigo, "descripcion": descripcion, "cantidad": cantidad})
        if not partidas and not self.errors:
            raise forms.ValidationError("Escribe al menos una partida.")
        datos["partidas"] = partidas
        return datos


class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=1000, widget=forms.Textarea(attrs={"rows": 3}))


class OrdenForm(forms.ModelForm):
    """Encabezado de djangoM (CAMPOS_ORDEN sin almacén ni comprador, que pone el servicio)."""

    token = forms.UUIDField(required=False, widget=forms.HiddenInput)
    proveedor = ContactoField(queryset=Contacto.objects.none(), label="Proveedor", empty_label="Elige el proveedor",
                              error_messages={"invalid_choice": "Elige un proveedor activo de la lista."})  # fmt: skip

    class Meta:
        model = OrdenCompra
        fields = [c for c in CAMPOS_ORDEN if c not in ("almacen_id", "comprador")]
        widgets = {
            "fecha": FECHA, "fecha_esperada": FECHA, "tipo_cambio": CampoNumero(),
            "notas": forms.Textarea(attrs={"rows": 3}), "notas_internas": forms.Textarea(attrs={"rows": 3}),
            "dias_credito": forms.NumberInput(attrs={"inputmode": "numeric", "min": 0}),
        }  # fmt: skip
        labels = {"notas": "Notas para el proveedor", "notas_internas": "Notas internas",
                  "fecha_esperada": "Entrega estimada"}  # fmt: skip
        help_texts = {"notas": "Salen en el PDF.", "notas_internas": "Solo las ve el equipo."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proveedor"].queryset = proveedores(self.instance.proveedor_id)
        self.fields["fecha"].required = True
        self.fields["dias_credito"].required = False
        if not self.is_bound and self.instance.pk is None:
            self.initial.setdefault("token", uuid.uuid4())

    def datos(self) -> dict:
        datos = {c: self.cleaned_data.get(c) for c in self.Meta.fields}
        datos["dias_credito"] = datos.get("dias_credito") or 0
        return datos


class FichaOrdenForm(forms.ModelForm):
    """Lo de COEBSA sobre la orden. La razón social no se cambia al editar."""

    para_cliente = ContactoField(label="Para el cliente", queryset=Contacto.objects.none(), required=False,
                                 empty_label="Para inventario")  # fmt: skip
    orden_trabajo = OTField(label="Orden de trabajo", queryset=OrdenTrabajo.objects.none(), required=False,
                            empty_label="Ninguna")  # fmt: skip

    class Meta:
        model = FichaOrdenCompra
        fields = ["razon_social", "para_cliente", "orden_trabajo", "cotizacion", "referencia_cotizacion_proveedor",
                  "link_cotizacion_proveedor", "condiciones_pago", "tiempo_entrega"]  # fmt: skip
        labels = {"cotizacion": "Cotización al cliente", "link_cotizacion_proveedor": "Enlace a su cotización"}
        widgets = {"tiempo_entrega": forms.TextInput(attrs={"placeholder": "6 semanas"})}

    def __init__(self, *args, editar=False, **kwargs):
        super().__init__(*args, **kwargs)
        actual = self.instance if editar else None
        self.fields["razon_social"].queryset = RazonSocial.objects.filter(
            Q(activo=True) | Q(pk=getattr(actual, "razon_social_id", None))
        )
        self.fields["razon_social"].disabled = editar
        self.fields["para_cliente"].queryset = Contacto.objects.filter(
            Q(activo=True, es_cliente=True) | Q(pk=getattr(actual, "para_cliente_id", None))
        ).order_by("nombre")
        self.fields["orden_trabajo"].queryset = OrdenTrabajo.objects.select_related("cliente").order_by("-pk")
        self.fields["cotizacion"].queryset = Cotizacion.objects.order_by("-pk")
        self.fields["cotizacion"].empty_label = "Ninguna"

    def datos(self) -> dict:
        return dict(self.cleaned_data)


class PartidaOrdenForm(PartidaCompraForm):
    """El renglón de djangoM más su tiempo de entrega. En una orden nueva, el descuento sin escribir es el fijo del
    proveedor; un 0 escrito lo quita. Va aquí y no solo en el navegador para que vista previa y guardado coincidan."""

    tiempo_entrega = forms.CharField(label="Tiempo de entrega de esta partida", max_length=120, required=False,
                                     widget=forms.TextInput(attrs={"placeholder": "Opcional: inmediato, 4 semanas…"}))  # fmt: skip

    def __init__(self, *args, descuento_fijo=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.descuento_fijo = descuento_fijo

    def clean_descuento_porcentaje(self):
        valor = self.cleaned_data.get("descuento_porcentaje")
        return self.descuento_fijo if valor is None and self.descuento_fijo else valor


def partidas_orden_formset(*args, descuento_fijo=None, **kwargs):
    """El de djangom.compras.forms.partidas_formset con el renglón de COEBSA."""
    tope = ajuste("COMPRAS_MAX_PARTIDAS", 200)
    clase = forms.formset_factory(
        PartidaOrdenForm, formset=PartidasBase, extra=0, can_delete=True, can_order=True, max_num=tope,
        absolute_max=tope + 1,
    )  # fmt: skip
    kwargs.setdefault("prefix", "partidas")
    return clase(*args, form_kwargs={"descuento_fijo": descuento_fijo}, **kwargs)


def inicial_con_entregas(orden) -> list[dict]:
    entregas = dict(FichaPartidaCompra.objects.filter(partida__orden=orden).values_list("partida_id", "tiempo_entrega"))
    return [{**fila, "tiempo_entrega": entregas.get(fila["id"], "")} for fila in inicial_de(orden)]


class RecepcionCoebsaForm(RecepcionForm):
    """La recepción de djangoM (cantidad por partida pendiente, fecha, notas) más guía, medio, factura y el costo unitario
    de cada partida, que se corrige si la factura llegó con otro precio. Sin almacén: entra al almacén por defecto.
    Sin `ver_costos` no hay campos de costo: lo que llegue por POST no se lee y entra al costo de la orden."""

    folio_guia = forms.CharField(label="Guía o remisión", required=False, max_length=60)
    medio = forms.ChoiceField(label="Medio de recepción", choices=MedioRecepcion.choices,
                              initial=MedioRecepcion.PAQUETERIA)  # fmt: skip
    factura = forms.CharField(label="Factura del proveedor", required=False, max_length=60,
                              help_text="Serie y folio.")  # fmt: skip
    folio_fiscal = forms.CharField(label="Folio fiscal", required=False, max_length=36)
    factura_registrada = forms.ModelChoiceField(
        label="Factura registrada", required=False, queryset=None, empty_label="Sin factura registrada",
        help_text="Liga esta entrada física con la factura ya capturada en Compras › Facturas.",
    )  # fmt: skip

    def __init__(self, *args, ver_costos, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("almacen", None)
        from djangom.compras.models import FacturaProveedor

        from .servicios_facturas import facturas_para_recibir

        orden = kwargs.get("orden")
        opciones = facturas_para_recibir(orden) if orden is not None and ver_costos else []
        self.fields["factura_registrada"].queryset = FacturaProveedor.objects.filter(pk__in=[f.pk for f in opciones])
        self.fields["factura_registrada"].label_from_instance = lambda f: f"{f.numero} · {f.fecha:%d/%m/%Y}"
        if not opciones:
            del self.fields["factura_registrada"]
        renglones = []
        for partida, pendiente, cantidad in self.renglones:
            if not ver_costos:
                renglones.append((partida, pendiente, cantidad, None))
                continue
            nombre = f"costo_{partida.pk}"
            self.fields[nombre] = forms.DecimalField(
                label=f"Costo de {partida.descripcion[:60]}", required=False, max_digits=14, decimal_places=4,
                initial=partida.costo_unitario, widget=CampoNumero(attrs={"min": "0"}, minimo=2),
            )  # fmt: skip
            renglones.append((partida, pendiente, cantidad, self[nombre]))
        self.renglones = renglones

    def costos(self) -> dict:
        return {int(n.split("_", 1)[1]): v for n, v in self.cleaned_data.items() if n.startswith("costo_")}


class AutorizadorForm(forms.ModelForm):
    usuario = UsuarioField(queryset=get_user_model().objects.none(), label="Usuario")

    class Meta:
        model = Autorizador
        fields = ["usuario", "monto_maximo", "activo"]
        widgets = {"monto_maximo": CampoNumero(minimo=2)}
        help_texts = {"monto_maximo": "En pesos. Vacío: sin tope."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        usuarios = get_user_model().objects.filter(is_active=True).order_by("first_name", "username")
        self.fields["usuario"].queryset = usuarios
        if self.instance.pk:
            self.fields["usuario"].disabled = True
