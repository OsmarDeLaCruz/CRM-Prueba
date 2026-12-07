"""Lecturas del CRM: filtros del listado y del tablero, la cotización ligada a cada oportunidad y sus importes por
marca (venta contra costo). Las escrituras van por comercial.servicios.

La cotización ligada es el documento del embudo (`Oportunidad.documento`), que apunta a la Venta de djangoM; la
cotización COEBSA es `venta.coebsa`. Venta por partida = importe menos descuento (sin impuestos); costo por partida =
finanzas.servicios.costo_estimado_unitario × cantidad (el acoplamiento si lo tiene). Todo en la moneda de la
cotización.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Exists, OuterRef, Q
from django.db.models.functions import Cast
from django.utils import timezone
from djangom import permisos
from djangom.embudo.models import Etapa, Oportunidad, TipoEtapa
from djangom.periodo import periodo_de
from djangom.texto.busqueda import buscar
from djangom.ventas.models import PartidaVenta, Venta

from nucleo.empresa import filtrar_por_empresa
from nucleo.montos import equivalente_mxn as equivalente_mxn_de
from nucleo.roles import puede_accion, solo_lo_propio

from .models import CategoriaForecast, Cotizacion

CERO = Decimal("0")
SIN_MARCA = "Sin marca"
ESTADOS = [("abierta", "Abiertas"), ("ganada", "Ganadas"), ("perdida", "Perdidas"), ("todas", "Todas")]
TIPO_DE_ESTADO = {"abierta": TipoEtapa.ABIERTA, "ganada": TipoEtapa.GANADA, "perdida": TipoEtapa.PERDIDA}
PREFIJO_CIERRE = "cierre"


@dataclass
class ImporteMarca:
    marca: str
    venta: Decimal = CERO
    costo: Decimal = CERO

    @property
    def alerta(self) -> bool:
        """Venta menor que el costo, o venta en cero con costo (defecto 10 del original)."""
        return self.costo > 0 and self.venta < self.costo


@dataclass
class Importes:
    moneda: str
    marcas: list[ImporteMarca] = field(default_factory=list)

    @property
    def venta(self) -> Decimal:
        return sum((m.venta for m in self.marcas), CERO)

    @property
    def costo(self) -> Decimal:
        return sum((m.costo for m in self.marcas), CERO)

    @property
    def alerta(self) -> bool:
        return self.costo > 0 and self.venta < self.costo

    def de(self, marca: str) -> ImporteMarca | None:
        return next((m for m in self.marcas if m.marca == marca), None)


def tipo_venta() -> ContentType:
    return ContentType.objects.get_for_model(Venta)


def ligadas(oportunidades) -> dict[int, Cotizacion]:
    """{pk de oportunidad: cotización ligada} en una consulta."""
    tipo = tipo_venta()
    ids = {o.pk: o.documento_id for o in oportunidades if o.documento_tipo_id == tipo.pk and o.documento_id}
    cotizaciones = Cotizacion.objects.filter(venta_id__in=[int(v) for v in ids.values() if v.isdigit()])
    por_venta = {str(c.venta_id): c for c in cotizaciones.select_related("venta")}
    return {pk: por_venta[v] for pk, v in ids.items() if v in por_venta}


def marca_filtrada(form) -> str:
    """La marca que el listado está filtrando (vacía si no hay): con ella, cada cotización muestra solo su parte."""
    form.is_valid()
    return getattr(form, "cleaned_data", {}).get("marca") or ""


def importes(cotizaciones, marca: str = "") -> dict[int, Importes]:
    """{pk de cotización: Importes por marca}, con las partidas de todas en una consulta. Con `marca`, solo cuentan las
    partidas de esa marca: una cotización con varias muestra únicamente su componente y su costo."""
    from finanzas.servicios import costo_estimado_unitario

    cotizaciones = list(cotizaciones)
    salida = {c.pk: Importes(c.venta.moneda) for c in cotizaciones}
    de_venta = {c.venta_id: c for c in cotizaciones}
    partidas = (
        PartidaVenta.objects.filter(venta_id__in=de_venta, **({"coebsa__marca": marca} if marca else {}))
        .select_related("coebsa")
        .prefetch_related("componentes")
        .order_by("venta_id", "orden", "pk")
    )
    por_marca: dict[int, dict[str, ImporteMarca]] = defaultdict(dict)
    for p in partidas:
        cot = de_venta[p.venta_id]
        extension = getattr(p, "coebsa", None)
        marca = (extension.marca if extension else "") or SIN_MARCA
        fila = por_marca[cot.pk].setdefault(marca, ImporteMarca(marca))
        fila.venta += p.importe - p.descuento
        fila.costo += (costo_estimado_unitario(p, cot.venta.moneda) * p.cantidad).quantize(Decimal("0.01"))
    for pk, marcas in por_marca.items():
        salida[pk].marcas = sorted(marcas.values(), key=lambda m: (m.marca == SIN_MARCA, m.marca.lower()))
    return salida


def marcas_disponibles() -> list[str]:
    from .models import PartidaCotizacion

    return list(
        PartidaCotizacion.objects.exclude(marca="").order_by("marca").values_list("marca", flat=True).distinct()
    )


def ve_todo(usuario) -> bool:
    """Ventas («P» en crm) solo ve lo suyo: el filtro de vendedor se oculta."""
    rol = permisos.rol_de(usuario)
    partes = rol.partes if rol else ()
    return not any(solo_lo_propio(r.clave, "crm") for r in partes)


def puede_crear(usuario) -> bool:
    return puede_accion(usuario, "crm", "crear")


def puede_editar(usuario) -> bool:
    return puede_accion(usuario, "crm", "editar")


def vendedores():
    """Quien es responsable de alguna oportunidad (no toda la tabla de usuarios)."""
    ids = Oportunidad.objects.exclude(responsable=None).values("responsable")
    return get_user_model().objects.filter(pk__in=ids, is_active=True).order_by("first_name", "last_name")


class FiltrosCrm(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    vendedor = forms.ChoiceField(label="Vendedor", required=False)
    etapa = forms.ModelChoiceField(label="Etapa", queryset=Etapa.objects.none(), required=False, empty_label="Todas")
    categoria = forms.ChoiceField(label="Categoría", required=False,
                                  choices=[("", "Todas"), *CategoriaForecast.choices])  # fmt: skip
    estado = forms.ChoiceField(label="Estado", required=False, choices=ESTADOS)
    marca = forms.ChoiceField(label="Marca o línea", required=False)
    monto_min = forms.DecimalField(label="Monto mínimo", required=False, min_value=0, decimal_places=2)
    vencidas = forms.BooleanField(label="Solo acciones vencidas", required=False)

    def __init__(self, datos, *, usuario):
        super().__init__(datos)
        self.fields["etapa"].queryset = Etapa.objects.filter(activa=True).order_by("orden", "pk")
        self.fields["marca"].choices = [("", "Todas"), *((m, m) for m in marcas_disponibles())]
        if ve_todo(usuario):
            self.fields["vendedor"].choices = [("", "Todos")] + [
                (str(u.pk), u.get_full_name() or u.get_username()) for u in vendedores()
            ]
        else:
            del self.fields["vendedor"]
        for campo in self.fields.values():
            campo.widget.attrs.setdefault("data-autosubmit", "")


def periodo_cierre(params):
    """El filtro de cierre estimado: mes específico, trimestre, año o rango. Solo con la casilla «cierre_on»: el
    selector siempre envía un periodo y, sin ella, cualquier otro filtro arrastraría el mes que muestra."""
    if not params.get("cierre_on"):
        return None
    return periodo_de(params, prefijo=PREFIJO_CIERRE, defecto="mes")


def periodo_de_vacio(request):
    """El periodo que pinta el selector cuando no se filtra por cierre (el mes en curso, sin aplicarse)."""
    return periodo_de({}, prefijo=PREFIJO_CIERRE, defecto="mes")


def vencidas_q(hoy=None) -> Q:
    hoy = hoy or timezone.localdate()
    return Q(etapa__tipo=TipoEtapa.ABIERTA, ficha__fecha_proxima_accion__lt=hoy)


def base(request, *, completo: bool = False):
    """Las oportunidades que el usuario ve, de la empresa activa. `completo`: todas, sin el alcance de su rol (el
    forecast de quien tiene «forecast_completo»)."""
    qs = Oportunidad.objects.all() if completo else permisos.visibles(request.user, Oportunidad.objects.all())
    return filtrar_por_empresa(qs, request, "ficha__razon_social").select_related(
        "contacto", "etapa", "responsable", "ficha"
    )


def filtrar(qs, form: FiltrosCrm, periodo):
    """Aplica los filtros válidos del form (uno inválido no filtra). Estado sin elegir: abiertas."""
    form.is_valid()
    datos = getattr(form, "cleaned_data", {})
    estado = datos.get("estado") or "abierta"
    if estado in TIPO_DE_ESTADO:
        qs = qs.filter(etapa__tipo=TIPO_DE_ESTADO[estado])
    if datos.get("vendedor"):
        qs = qs.filter(responsable_id=datos["vendedor"])
    if datos.get("etapa"):
        qs = qs.filter(etapa=datos["etapa"])
    if datos.get("categoria"):
        qs = qs.filter(ficha__categoria_forecast=datos["categoria"])
    if datos.get("monto_min") is not None:
        qs = qs.filter(monto__gte=datos["monto_min"])
    if datos.get("vencidas"):
        qs = qs.filter(vencidas_q())
    if datos.get("marca"):
        con_marca = PartidaVenta.objects.filter(coebsa__marca=datos["marca"]).annotate(
            v=Cast("venta_id", CharField())
        )
        qs = qs.filter(documento_tipo=tipo_venta()).filter(Exists(con_marca.filter(v=OuterRef("documento_id"))))
    if periodo is not None:
        qs = qs.filter(cierre_estimado__gte=periodo.desde, cierre_estimado__lte=periodo.hasta)
    if datos.get("q"):
        qs = buscar(qs, datos["q"], ["titulo", "contacto__nombre", "contacto__nombre_comercial"])
    return qs


def hay_filtros(form: FiltrosCrm, periodo) -> bool:
    """Algún filtro distinto del estado por defecto (abiertas); el form ya pasó por filtrar o se valida aquí."""
    form.is_valid()
    datos = getattr(form, "cleaned_data", {})
    otros = any(v not in (None, "", False) for k, v in datos.items() if k != "estado")
    return otros or datos.get("estado") not in (None, "", "abierta") or periodo is not None


def equivalente_mxn(oportunidad) -> Decimal | None:
    """La venta de la cotización ligada (o el monto estimado) en pesos; None si ya es MXN."""
    imp = getattr(oportunidad, "importes", None)
    return equivalente_mxn_de(*((imp.venta, imp.moneda) if imp else (oportunidad.monto, oportunidad.moneda)))


def ordenadas(qs):
    """Por cierre estimado, las que no tienen al final (como el original)."""
    from django.db.models import F

    return qs.order_by(F("cierre_estimado").asc(nulls_last=True), "pk")


def plural(n: int, singular: str, plural_: str) -> str:
    return f"{n} {singular if n == 1 else plural_}"
