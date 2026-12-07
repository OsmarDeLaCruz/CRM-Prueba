"""Ventas: 30 mil a escala 1 en 3 años (cotizaciones, pedidos, entregadas y canceladas) con unas 150 mil partidas.

Lo que dejan los servicios, replicado en lote:
- Cada partida congela la copia del producto (código, unidad, clave SAT, `fiscal`, `inventariable`, costo) y el precio
  que daba el catálogo con la lista y la cantidad de la venta (`elegir_renglon`/`aplicar_descuento`, la regla de
  djangom.catalogo.precios); los montos salen de `ventas.servicios.calculo` y `aplicar_montos` (djangom.impuestos).
- Folios COT- en el orden de la fecha de la cotización y PED- en el de la aceptación, con el Consecutivo de
  djangom.folios en el último número usado.
- Enviar y aceptar congelan `datos_cliente` y `entrega_en`; las entregas de los pedidos entregados (o en parte) con
  sus PartidaEntrega. La salida de inventario de cada entrega y las reservas de los pedidos abiertos las pone la
  siembra de inventario, que arma el libro entero en orden de fecha (DEPENDE de ventas): sin ella, las entregas
  quedan como con VENTAS_INVENTARIO apagado.
- Bitácora: alta, cada cambio de estado (con `estado_campo`) y una nota por entrega, en sus fechas.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.auditoria.models import Evento, Registro
from djangom.catalogo.models import ListaPrecios, PrecioEnLista, Producto
from djangom.catalogo.precios import aplicar_descuento, elegir_renglon
from djangom.contactos.models import Contacto, Direccion
from djangom.documentos.servicios import FISCAL_LIBRE, aplicar_montos, texto_fiscal
from djangom.folios.models import Consecutivo, Serie
from djangom.ventas.models import Entrega, PartidaEntrega, PartidaVenta, Venta
from djangom.ventas.servicios import calculo

from .base import Contexto

DEPENDE = ("contactos", "catalogo")
CERO = Decimal("0")
MOTIVOS = ("El cliente compró con otro proveedor.", "Precio fuera de presupuesto.", "Se duplicó la cotización.",
           "El cliente pospuso el proyecto.")  # fmt: skip


def momento(dia, ctx: Contexto) -> datetime:
    """Una hora de oficina de `dia`, en la zona local y nunca después de ahora."""
    m = timezone.make_aware(datetime.combine(dia, time(ctx.azar.randint(9, 18), ctx.azar.randint(0, 59))))
    return min(m, ctx.hoy)


def serie(clave: str, prefijo: str, ultimo: int) -> Serie:
    """La serie de djangom.folios como la crearía el primer documento, con el consecutivo en el último usado."""
    s, _ = Serie.objects.get_or_create(clave=clave, defaults={"prefijo": prefijo})
    Consecutivo.objects.update_or_create(serie=s, periodo="", defaults={"ultimo": ultimo})
    return s


def _registro(tipo, venta, evento, fecha, usuario, **extra) -> Registro:
    return Registro(content_type=tipo, object_id=str(venta.pk), objeto_texto=str(venta)[:200], evento=evento,
                    fecha=fecha, usuario=usuario, **extra)  # fmt: skip


def _estado(tipo, venta, antes, despues, fecha, usuario, nota="", datos=None) -> Registro:
    return _registro(tipo, venta, Evento.ESTADO, fecha, usuario, cambios={"estado": [antes, despues]}, nota=nota,
                     estado_campo="estado", estado_valor=despues, datos=datos or {})  # fmt: skip


def _destino(ctx: Contexto, dias: int) -> str:
    """El estado final de una venta de hace `dias`: lo viejo ya se cerró, lo reciente sigue abierto."""
    a = ctx.azar
    if dias > 90:
        return a.choices(("entregada", "cancelada", "enviada", "borrador"), (74, 14, 9, 3))[0]
    return a.choices(("entregada", "cancelada", "enviada", "borrador", "aceptada", "entrega_parcial"),
                     (30, 8, 25, 10, 18, 9))[0]  # fmt: skip


def _tandas(ctx: Contexto, v: Venta, partidas) -> list:
    """[(partida, cantidad)] por entrega. Una entregada en parte que no se puede partir (una pieza) queda aceptada."""
    if v.estado == "entregada":
        if len(partidas) > 1 and ctx.azar.random() < 0.2:
            corte = ctx.azar.randint(1, len(partidas) - 1)
            return [[(p, p.cantidad) for p in partidas[:corte]], [(p, p.cantidad) for p in partidas[corte:]]]
        return [[(p, p.cantidad) for p in partidas]]
    if v.estado != "entrega_parcial":
        return []
    if len(partidas) > 1:
        return [[(p, p.cantidad) for p in partidas[: len(partidas) // 2]]]
    if partidas[0].cantidad > 1:
        return [[(partidas[0], partidas[0].cantidad - 1)]]
    v.estado = "aceptada"
    return []


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    hoy = timezone.localdate(ctx.hoy)
    clientes = list(Contacto.objects.filter(es_cliente=True, activo=True))
    frecuentes = a.sample(clientes, max(1, len(clientes) // 10))  # el 10 % de los clientes hace la mitad de las ventas
    direcciones = {d.contacto_id: d for d in Direccion.objects.filter(principal=True)}
    productos = list(Producto.objects.filter(activo=True).exclude(precio=0))
    populares = productos[: max(1, len(productos) // 5)]
    listas = list(ListaPrecios.objects.filter(nombre__in=["Mayoreo", "Distribuidores"]))
    renglones = defaultdict(list)
    for r in PrecioEnLista.objects.filter(lista__in=listas):
        renglones[(r.lista_id, r.producto_id)].append(r)

    ventas, partidas_de = [], {}
    for _ in range(ctx.n(30_000)):
        dias = a.randint(0, 3 * 365)
        fecha = hoy - timedelta(days=dias)
        cliente = a.choice(frecuentes) if a.random() < 0.5 else a.choice(clientes)
        credito = a.random() < 0.6
        lista = a.choice(listas) if listas and a.random() < 0.2 else None
        v = Venta(
            estado=_destino(ctx, dias), cliente=cliente, direccion_entrega=direcciones.get(cliente.pk),
            vendedor=cliente.responsable if cliente.responsable_id and a.random() < 0.85 else a.choice(ctx.vendedores),
            lista=lista, moneda="MXN", condicion="credito" if credito else "contado",
            dias_credito=a.choice((15, 30, 30, 45, 60)) if credito else 0, metodo_pago="PPD" if credito else "PUE",
            forma_pago="" if credito else a.choice(("01", "03", "03", "04")), uso_cfdi=a.choice(("G03", "G01", "")),
            fecha=fecha, vigencia=fecha + timedelta(days=15),
            notas="Precios sujetos a existencia." if a.random() < 0.3 else "",
        )  # fmt: skip
        partidas = []
        for orden in range(1, a.choice((1, 2, 3, 4, 5, 5, 6, 7, 8, 10)) + 1):
            p = PartidaVenta(orden=orden, descuento_porcentaje=Decimal(a.choice((0, 0, 0, 0, 5, 10))))
            if a.random() < 0.03:
                p.descripcion, p.unidad, p.unidad_texto = "Maniobra de descarga en sitio", "E48", "Unidad de servicio"
                p.clave_prod_serv, p.fiscal, p.inventariable = "01010101", texto_fiscal(FISCAL_LIBRE), False
                p.cantidad, p.precio_unitario, p.origen_precio = Decimal("1"), Decimal(a.randint(300, 2500)), "manual"
            else:
                prod = a.choice(populares) if a.random() < 0.6 else a.choice(productos)
                p.producto, p.codigo, p.descripcion = prod, prod.codigo, prod.nombre
                p.unidad, p.unidad_texto, p.clave_prod_serv = prod.unidad, prod.unidad_legible, prod.clave_prod_serv
                p.fiscal, p.inventariable, p.costo_unitario = (
                    texto_fiscal(prod.config_impuestos()),
                    prod.inventariable,
                    prod.costo,
                )
                p.cantidad = Decimal(a.choice((1, 1, 2, 3, 5, 10, 12, 20, 50, 100)))
                r = (
                    elegir_renglon(renglones.get((lista.pk, prod.pk), []), p.cantidad, prod.moneda, lista.moneda)
                    if lista
                    else None
                )
                if r is None:
                    p.precio_unitario, p.origen_precio = prod.precio, "base"
                elif r.es_fijo:
                    p.precio_unitario, p.origen_precio = r.precio, "fijo"
                else:
                    p.precio_unitario, p.origen_precio = aplicar_descuento(prod.precio, r.descuento), "descuento"
            partidas.append(p)
        aplicar_montos(v, partidas, calculo(partidas, v.moneda))
        ventas.append(v)
        partidas_de[id(v)] = partidas

    # Lo que pasó con cada venta, en orden: enviada, aceptada (pedido), entregas, cancelada.
    for v in ventas:
        e = v.estado
        alta = momento(v.fecha, ctx)
        if e != "borrador" and not (e == "cancelada" and a.random() < 0.3):
            v.enviada_el = min(alta + timedelta(hours=a.randint(1, 48)), ctx.hoy)
        if e in ("aceptada", "entrega_parcial", "entregada") or (
            e == "cancelada" and v.enviada_el and a.random() < 0.4
        ):
            v.aceptada_el = min(
                (v.enviada_el or alta) + timedelta(days=a.randint(0, 12), hours=a.randint(1, 8)), ctx.hoy
            )
        if v.enviada_el or v.aceptada_el:
            c = v.cliente
            v.datos_cliente = {"nombre": c.nombre, "razon_social": c.razon_social, "rfc": c.rfc,
                               "regimen_fiscal": c.regimen_fiscal, "cp_fiscal": c.cp_fiscal, "correo": c.correo}  # fmt: skip
            v.entrega_en = v.direccion_entrega.texto if v.direccion_entrega_id else ""
        if e == "cancelada":
            v.cancelada_el = min((v.aceptada_el or v.enviada_el or alta) + timedelta(days=a.randint(1, 20)), ctx.hoy)
            v.motivo_cancelacion = a.choice(MOTIVOS)
        v._alta = alta
        v._tandas = _tandas(ctx, v, partidas_de[id(v)])

    ventas.sort(key=lambda v: (v.fecha, v._alta))
    s_cot = serie("cotizaciones", "COT-", len(ventas))
    for i, v in enumerate(ventas, start=1):
        v.folio = s_cot.formatear(i, v.fecha)
    pedidos = sorted((v for v in ventas if v.aceptada_el), key=lambda v: v.aceptada_el)
    s_ped = serie("pedidos", "PED-", len(pedidos))
    for i, v in enumerate(pedidos, start=1):
        v.folio_pedido = s_ped.formatear(i, timezone.localdate(v.aceptada_el))
    ventas = Venta.objects.bulk_create(ventas, batch_size=2000)
    todas = []
    for v in ventas:
        for p in partidas_de[id(v)]:
            p.venta = v
            todas.append(p)
    PartidaVenta.objects.bulk_create(todas, batch_size=5000)

    # Entregas: completas en las entregadas (una o dos salidas), una parcial en las entregadas en parte.
    entregas, por_entrega = [], []
    for v in ventas:
        tandas = v._tandas
        if not tandas:
            continue
        dia = min(timezone.localdate(v.aceptada_el) + timedelta(days=a.randint(0, 10)), hoy)
        for numero, tanda in enumerate(tandas, start=1):
            entregas.append(Entrega(venta=v, numero=numero, fecha=dia, creado_por=v.vendedor,
                                    notas="Entregó chofer de ruta." if a.random() < 0.2 else ""))  # fmt: skip
            por_entrega.append(tanda)
            dia = min(dia + timedelta(days=a.randint(1, 15)), hoy)
        if v.estado == "entregada":
            v.entregada_el = momento(entregas[-1].fecha, ctx)
    Entrega.objects.bulk_create(entregas, batch_size=5000)
    PartidaEntrega.objects.bulk_create(
        [PartidaEntrega(entrega=e, partida=p, cantidad=c) for e, tanda in zip(entregas, por_entrega, strict=True)
         for p, c in tanda],
        batch_size=5000,
    )  # fmt: skip
    Venta.objects.bulk_update([v for v in ventas if v.entregada_el], ["entregada_el"], batch_size=2000)

    tipo = ContentType.objects.get_for_model(Venta)
    filas = []
    entregas_de = defaultdict(list)
    for e in entregas:
        entregas_de[e.venta_id].append(e)
    for v in ventas:
        quien = v.vendedor or a.choice(ctx.vendedores)
        filas.append(_registro(tipo, v, Evento.CREADO, v._alta, quien, nota=f"Cotización {v.folio}.",
                               datos={"total": str(v.total)}))  # fmt: skip
        anterior = "borrador"
        if v.enviada_el:
            filas.append(_estado(tipo, v, "borrador", "enviada", v.enviada_el, quien))
            anterior = "enviada"
        if v.aceptada_el:
            filas.append(_estado(tipo, v, anterior, "aceptada", v.aceptada_el, quien,
                                 datos={"folio_pedido": v.folio_pedido}))  # fmt: skip
            anterior = "aceptada"
        for e in entregas_de.get(v.pk, []):
            cuando = momento(e.fecha, ctx)
            nota = f"Entrega {e.numero}"
            nuevo = v.estado if e is entregas_de[v.pk][-1] else "entrega_parcial"
            if nuevo != anterior:
                filas.append(_estado(tipo, v, anterior, nuevo, cuando, quien, nota, {"entrega": e.numero}))
                anterior = nuevo
            else:
                filas.append(_registro(tipo, v, Evento.NOTA, cuando, quien, nota=nota, datos={"entrega": e.numero}))
        if v.cancelada_el:
            filas.append(_estado(tipo, v, anterior, "cancelada", v.cancelada_el, a.choice(ctx.jefes),
                                 v.motivo_cancelacion))  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)

    con_ventas = list({v.cliente_id for v in ventas})
    borradores = [v.pk for v in ventas if v.estado == "borrador"]
    por_entregar = [v.pk for v in ventas if v.estado in ("aceptada", "entrega_parcial")]
    meses = sorted({f"{v.fecha:%Y-%m}" for v in ventas})
    return {
        "pks": [v.pk for v in a.sample(ventas, min(3000, len(ventas)))],
        "borradores": a.sample(borradores, min(300, len(borradores))),
        "por_entregar": a.sample(por_entregar, min(300, len(por_entregar))),
        "folios": [v.folio_pedido or v.folio for v in a.sample(ventas, min(300, len(ventas)))],
        "clientes": a.sample(con_ventas, min(1000, len(con_ventas))),
        "productos": [p.pk for p in a.sample(populares, min(300, len(populares)))],
        "meses": meses[-24:],
        "palabras": ["perez", "industrial", "logistica", "gomez", "comercial", "ped-0", "cot-00"],
        "jefes": [u.username for u in ctx.jefes],
    }
