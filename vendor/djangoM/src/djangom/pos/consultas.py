"""Lecturas del mostrador, en Python para que un CRM arme su propia pantalla: producto por código, vista previa de la
venta, corte de un turno y las ventas por turno, caja o periodo (también las no facturadas, insumo de la factura global)."""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum

from djangom import permisos
from djangom.catalogo import precio_con_origen
from djangom.catalogo.models import Producto
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, Tabla
from djangom.inventario import servicios as inventario
from djangom.organizacion.activa import de_organizacion
from djangom.pagos.models import Pago, Tipo
from djangom.pagos.saldos import saldo_de
from djangom.sat import FormaPago
from djangom.texto import buscar
from djangom.ventas import notas
from djangom.ventas import servicios as ventas
from djangom.ventas.models import NotaCredito, Venta

from .corte import Corte, calcular_corte, monto_a_reembolsar, repartir_reembolso
from .models import Caja, EstadoMostrador, EstadoTurno, ReciboTurno, Turno, VentaMostrador

CERO = Decimal("0")
CAMPOS_TOTALES = ("subtotal", "descuento", "traslados", "retenciones", "total", "acreditado")
TOPE_COINCIDENCIAS = 8


@dataclass(frozen=True)
class Linea:
    """Lo que se lleva el cliente: un producto del catálogo y cuánto. El precio es el de la lista de la caja."""

    producto: Producto
    cantidad: Decimal = Decimal("1")


def nombre_forma(forma: str) -> str:
    return FormaPago(forma).label if forma in FormaPago.values else forma


def producto_por_codigo(codigo: str) -> Producto | None:
    """El producto activo con ese código exacto, sin distinguir mayúsculas: lo que manda un lector de código."""
    codigo = " ".join((codigo or "").split())
    return Producto.objects.filter(codigo__iexact=codigo, activo=True).first() if codigo else None


def coincidencias(texto: str):
    """Hasta TOPE_COINCIDENCIAS productos activos por código o nombre, cuando lo capturado no es un código exacto."""
    return buscar(Producto.objects.filter(activo=True), (texto or "").strip()[:120], ["busqueda"])[:TOPE_COINCIDENCIAS]


def ficha(producto: Producto, caja: Caja, cantidad=1) -> dict:
    """Lo que la caja necesita saber del producto: su precio en la lista de la caja y lo disponible en su almacén."""
    precio = precio_con_origen(producto, caja.lista, cantidad)
    return {
        "id": producto.pk,
        "codigo": producto.codigo,
        "nombre": producto.nombre,
        "precio": f"{precio.monto:.4f}",
        "moneda": precio.moneda,
        "inventariable": producto.inventariable,
        "disponible": str(inventario.disponible(producto, caja.almacen)) if producto.inventariable else None,
    }


def cliente_de(caja: Caja, cliente: Contacto | None = None) -> Contacto:
    """El cliente pedido, el de mostrador de la caja o el de POS_CLIENTE_MOSTRADOR."""
    if cliente is not None:
        return cliente
    if caja.cliente_id:
        return caja.cliente
    pk = ajuste("POS_CLIENTE_MOSTRADOR", None)
    encontrado = Contacto.objects.filter(pk=pk).first() if pk else None
    if encontrado is None:
        raise ValidationError({"cliente": f"La caja «{caja}» no tiene cliente de mostrador: configúralo o elige uno."})
    return encontrado


def previa(caja: Caja, lineas: list[Linea], cliente: Contacto | None = None, tipo_cambio=None):
    """(venta sin guardar, partidas, documento de impuestos) con los precios de la lista de la caja: lo que se va a cobrar,
    con la misma cuenta que usa `ventas`. ValidationError si un producto no tiene precio."""
    venta = Venta(
        cliente=cliente_de(caja, cliente), lista=caja.lista, moneda=caja.moneda, tipo_cambio=tipo_cambio or Decimal("1")
    )
    datos = [ventas.DatosPartida(producto=linea.producto, cantidad=linea.cantidad) for linea in lineas]
    partidas, documento = ventas.vista_previa(venta, datos)
    return venta, partidas, documento


def _con_reversos(recibos) -> Q:
    """Los `Pago` de esos recibos y sus reversos, también los hechos desde `pagos`, que no sabe de cajas ni los liga aquí."""
    grupos = recibos.values("grupo")
    return Q(grupo__in=grupos) | Q(revierte__grupo__in=grupos)


def reversos_sin_recoger(turno: Turno):
    """Los reversos hechos desde `pagos` sobre recibos de este turno, que ningún `ReciboTurno` liga todavía."""
    recibos = ReciboTurno.objects.filter(turno=turno).values("grupo")
    return Pago.objects.filter(revierte__grupo__in=recibos).exclude(grupo__in=ReciboTurno.objects.values("grupo"))


def ajustes_fuera_de_turno(turno: Turno):
    """Lo que `pagos` revirtió de este turno después de cerrarlo: el dinero se movió, pero su corte y su arqueo no cambian.
    Abierto no tiene: esos reversos cuentan en su corte y al cerrar quedan recogidos."""
    if turno.abierto:
        return Pago.objects.none()
    return reversos_sin_recoger(turno).select_related("revierte").order_by("pk")


def resumen_ajuste(pago: Pago) -> dict:
    return {
        "folio": pago.folio,
        "fecha": pago.fecha.isoformat(),
        "forma": pago.forma_pago,
        "forma_texto": nombre_forma(pago.forma_pago),
        "monto": f"{pago.monto:.2f}",
        "revierte": pago.revierte.folio,
        "motivo": pago.notas,
    }


def corte_de(turno: Turno, contado: dict | None = None, *, solo_recibos: bool = False) -> Corte:
    """El corte del turno. Sale solo de los cobros (`Pago` por `ReciboTurno`) y de `MovimientoCaja`. Sin `contado`, el del
    arqueo si ya cerró. Abierto, cuenta también lo que `pagos` le haya revertido; cerrado, solo sus recibos, así lo que
    llegue después no lo mueve. `solo_recibos` es para el cierre, que ya los recogió."""
    if contado is None:
        contado = {a.forma_pago: a.contado for a in turno.arqueo.all()} or None
    recibos = ReciboTurno.objects.filter(turno=turno)
    if turno.abierto and not solo_recibos:
        cobros = Pago.objects.filter(_con_reversos(recibos))
    else:
        cobros = Pago.objects.filter(grupo__in=recibos.values("grupo"))
    return calcular_corte(
        turno.fondo,
        cobros.values_list("forma_pago", "monto"),
        turno.movimientos.values_list("tipo", "monto"),
        contado,
    )


def cobrado_por_forma(mostrador: VentaMostrador) -> dict[str, Decimal]:
    """{forma: lo cobrado neto} de la venta, sumando todos sus recibos y lo que `pagos` les haya revertido. Lo que se
    devuelve si se devuelve toda."""
    filas = (
        Pago.objects.filter(_con_reversos(mostrador.recibos.all()))
        .order_by().values("forma_pago").annotate(suma=Sum("monto"))
    )  # fmt: skip
    return {f["forma_pago"]: f["suma"] for f in filas if f["suma"]}


def lineas_devolvibles(mostrador: VentaMostrador) -> list[dict]:
    """Cada partida de la venta con lo vendido, lo ya devuelto y lo que todavía se puede devolver."""
    disponible = notas.disponible_por_partida(mostrador.venta)
    return [
        {"partida": p.pk, "codigo": p.codigo, "descripcion": p.descripcion, "cantidad": p.cantidad,
         "devuelto": p.cantidad - disponible[p.pk], "disponible": disponible[p.pk]}
        for p in mostrador.venta.partidas.all()
    ]  # fmt: skip


def previa_devolucion(mostrador: VentaMostrador, cantidades: dict, forma_pago: str = "") -> dict:
    """Lo que haría `servicios.devolver_parcial`, sin guardar nada: la nota, cuánto dinero sale y en qué forma."""
    calculada = notas.previa(mostrador.venta, cantidades)
    total = calculada.totales.total
    monto = monto_a_reembolsar(total, saldo_de(mostrador.venta) - total)
    return {
        "nota": calculada, "reembolso": monto,
        "formas": repartir_reembolso(monto, cobrado_por_forma(mostrador), forma_pago),
    }  # fmt: skip


def reembolsos_de(nota: NotaCredito):
    """Las filas de `Pago` con que salió el dinero de una nota de mostrador; se ligan por el folio en `referencia`."""
    return Pago.objects.filter(venta=nota.venta_id, referencia=nota.folio, tipo=Tipo.DEVOLUCION).order_by("pk")


def recibo_vivo(grupo) -> bool:
    """¿Queda algo sin revertir en ese recibo? `pagos` pudo haberlo revertido sin pasar por la caja."""
    return Pago.objects.filter(grupo=grupo, revierte__isnull=True, reverso__isnull=True).exists()


def turno_abierto_de(caja: Caja) -> Turno | None:
    return Turno.objects.filter(caja=caja, estado=EstadoTurno.ABIERTO).first()


def cajas_de(usuario, *, solo_activas: bool = False):
    qs = de_organizacion(permisos.visibles(usuario, Caja.objects.select_related("almacen", "lista", "cliente")))
    return qs.filter(activa=True) if solo_activas else qs


def turnos_de(usuario, *, caja=None, estado: str = "", periodo=None):
    """Los turnos que `usuario` ve, por caja, estado y día de apertura."""
    qs = de_organizacion(permisos.visibles(usuario, Turno.objects.select_related("caja", "abrio", "cerro")))
    if caja:
        qs = qs.filter(caja=caja)
    if estado:
        qs = qs.filter(estado=estado)
    if periodo is not None:
        qs = qs.filter(abierto_el__date__range=(periodo.desde, periodo.hasta))
    return qs


def ventas_de(usuario, *, caja=None, turno=None, periodo=None, estado: str = "", no_facturadas: bool = False):
    """Las ventas de mostrador por caja, turno y fecha de venta. `no_facturadas`: las vigentes sin referencia de factura."""
    qs = VentaMostrador.objects.select_related("venta__cliente", "turno__caja")
    qs = de_organizacion(permisos.visibles(usuario, qs))
    if caja:
        qs = qs.filter(turno__caja=caja)
    if turno:
        qs = qs.filter(turno=turno)
    if periodo is not None:
        qs = qs.filter(venta__fecha__range=(periodo.desde, periodo.hasta))
    if estado:
        qs = qs.filter(estado=estado)
    if no_facturadas:
        qs = qs.filter(estado=EstadoMostrador.VIGENTE, factura="")
    return qs


def totales_de(qs) -> dict[str, dict[str, Decimal]]:
    """{moneda: montos fiscales} de las ventas sumados en la base, sin las canceladas: esas nunca fueron. Pesos y dólares no
    se suman; sin ventas, vacío. Una devuelta sigue contando en su turno de origen, que no cambia; el dinero que salió se ve
    en el corte del turno que la devolvió. Lo devuelto en parte va aparte, en `acreditado`."""
    filas = (
        qs.exclude(estado=EstadoMostrador.CANCELADA).order_by("venta__moneda").values("venta__moneda")
        .annotate(**{campo: Sum(f"venta__{campo}") for campo in CAMPOS_TOTALES})
    )  # fmt: skip
    return {f["venta__moneda"]: {campo: f[campo] or CERO for campo in CAMPOS_TOTALES} for f in filas}


def formas_de(mostradores) -> dict[int, dict[str, Decimal]]:
    """{pk de venta de mostrador: {forma: neto}} de una página o un Excel, en dos consultas. Cada venta en su moneda: un
    recibo lleva la moneda de su venta y aquí no se suman ventas entre sí."""
    pks = [m.pk for m in mostradores]
    ligas = dict(ReciboTurno.objects.filter(mostrador__in=pks).values_list("grupo", "mostrador_id"))
    salida: dict[int, dict[str, Decimal]] = {pk: {} for pk in pks}
    filas = Pago.objects.filter(Q(grupo__in=list(ligas)) | Q(revierte__grupo__in=list(ligas)))
    for fila in filas.select_related("revierte").order_by("pk"):
        propias = salida[ligas[fila.grupo] if fila.grupo in ligas else ligas[fila.revierte.grupo]]
        propias[fila.forma_pago] = propias.get(fila.forma_pago, CERO) + fila.monto
    return salida


def resumen_venta(m: VentaMostrador, formas: dict | None = None) -> dict:
    """Una venta como la pinta la fila de la consulta y el Excel."""
    v = m.venta
    return {
        "id": m.pk,
        "organizacion": m.organizacion_id,
        "venta": v.pk,
        "folio": v.folio_pedido or v.folio,
        "fecha": v.fecha.isoformat(),
        "caja": m.turno.caja.nombre,
        "turno": m.turno.folio,
        "cliente": v.cliente.nombre,
        "moneda": v.moneda,
        "subtotal": f"{v.subtotal:.2f}",
        "descuento": f"{v.descuento:.2f}",
        "traslados": f"{v.traslados:.2f}",
        "retenciones": f"{v.retenciones:.2f}",
        "total": f"{v.total:.2f}",
        "acreditado": f"{v.acreditado:.2f}",
        "cambio": f"{m.cambio:.2f}",
        "estado": m.estado,
        "estado_texto": m.get_estado_display(),
        "factura": m.factura,
        "formas": {forma: f"{monto:.2f}" for forma, monto in (formas or {}).items()},
    }


def resumen_corte(corte: Corte) -> dict:
    def dinero(valor):
        return None if valor is None else f"{valor:.2f}"

    return {
        "esperado": dinero(corte.esperado),
        "contado": dinero(corte.contado),
        "diferencia": dinero(corte.diferencia),
        "lineas": [
            {
                "forma": linea.forma, "forma_texto": nombre_forma(linea.forma), "fondo": dinero(linea.fondo),
                "cobros": dinero(linea.cobros), "devoluciones": dinero(linea.devoluciones),
                "entradas": dinero(linea.entradas), "retiros": dinero(linea.retiros),
                "esperado": dinero(linea.esperado), "contado": dinero(linea.contado),
                "diferencia": dinero(linea.diferencia),
            }
            for linea in corte.lineas
        ],
    }  # fmt: skip


def tabla_ventas(qs, *, periodo=None, titulo: str = "Ventas de mostrador") -> Tabla:
    """La tabla del Excel, con los montos fiscales que pide una factura global y las formas de pago."""
    mostradores = list(qs)
    formas = formas_de(mostradores)
    filas = []
    for m in mostradores:
        v = m.venta
        filas.append({
            "folio": v.folio_pedido or v.folio, "fecha": v.fecha, "caja": m.turno.caja.nombre, "turno": m.turno.folio,
            "cliente": v.cliente.nombre, "moneda": v.moneda, "subtotal": v.subtotal, "descuento": v.descuento,
            "traslados": v.traslados, "retenciones": v.retenciones, "total": v.total, "acreditado": v.acreditado,
            "formas": ", ".join(f"{nombre_forma(f)}: {monto:,.2f}" for f, monto in formas[m.pk].items() if monto),
            "estado": m.get_estado_display(), "factura": m.factura,
        })  # fmt: skip
    totales = totales_de(qs)
    pie = None
    if len(totales) > 1:
        filas += [{"folio": f"Total sin canceladas en {moneda}", "moneda": moneda, **t} for moneda, t in totales.items()]
    else:
        pie = {"folio": "Total sin canceladas", **next(iter(totales.values()), dict.fromkeys(CAMPOS_TOTALES, CERO))}
    return Tabla(
        titulo,
        [
            Columna("folio", "Folio"), Columna("fecha", "Fecha", "fecha"), Columna("caja", "Caja"),
            Columna("turno", "Turno"), Columna("cliente", "Cliente"), Columna("moneda", "Moneda"),
            Columna("subtotal", "Subtotal", "dinero"), Columna("descuento", "Descuento", "dinero"),
            Columna("traslados", "Impuestos trasladados", "dinero"), Columna("retenciones", "Retenciones", "dinero"),
            Columna("total", "Total", "dinero"), Columna("acreditado", "Notas de crédito", "dinero"),
            Columna("formas", "Formas de pago"), Columna("estado", "Estado"),
            Columna("factura", "Factura"),
        ],
        filas,
        periodo=periodo,
        totales=pie,
    )  # fmt: skip
