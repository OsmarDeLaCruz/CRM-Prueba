"""Reportes de ventas y finanzas: ventas, por vendedor, por producto, cotizado, cuentas por cobrar y comisiones.

Una venta es una cotización aceptada (su versión vigente: las reemplazadas no cuentan) o una remisión de venta
facturada sin cotización. Así no se cuenta dos veces la V1 y la V2 ni la cotización y su remisión.
"""

from collections import Counter
from dataclasses import dataclass

from djangom.exportar import Columna
from djangom.fechas import MESES_CORTOS

from .base import CERO, Pesos, Resultado, agrupar, nombre, totales, url


@dataclass
class Venta:
    folio: str
    fecha: object
    vendedor: object
    cliente: str
    subtotal: object
    total: object
    cotizacion: object = None
    remision: object = None


def _ventas(f, pesos: Pesos) -> list[Venta]:
    from comercial.models import Cotizacion
    from operacion.models import Remision

    cots = Cotizacion.objects.filter(estado="aceptada", convertida_en__date__range=(f.desde, f.hasta)).select_related(
        "venta__vendedor", "venta__cliente")  # fmt: skip
    rems = Remision.objects.filter(estado="facturada", tipo="venta", cotizacion__isnull=True,
                                   facturada_en__date__range=(f.desde, f.hasta)).select_related("vendedor", "cliente")  # fmt: skip
    if f.razon is not None:
        cots, rems = cots.filter(razon_social=f.razon), rems.filter(razon_social=f.razon)
    if f.vendedor is not None:
        cots, rems = cots.filter(venta__vendedor=f.vendedor), rems.filter(vendedor=f.vendedor)
    lista = []
    for c in cots:
        v = c.venta
        lista.append(Venta(c.folio, c.convertida_en.date(), v.vendedor, v.cliente.nombre,
                           pesos(v.subtotal - v.descuento, v.moneda, v.tipo_cambio),
                           pesos(v.total, v.moneda, v.tipo_cambio), cotizacion=c))  # fmt: skip
    for r in rems:
        lista.append(Venta(r.folio, r.facturada_en.date(), r.vendedor, r.cliente.nombre,
                           pesos(r.subtotal, r.moneda, r.tipo_cambio), pesos(r.total, r.moneda, r.tipo_cambio),
                           remision=r))  # fmt: skip
    return lista


def ventas(f) -> Resultado:
    pesos = Pesos()
    lista = _ventas(f, pesos)
    filas = []
    mes = f.desde.replace(day=1)
    while mes <= f.hasta:
        del_mes = [v for v in lista if (v.fecha.year, v.fecha.month) == (mes.year, mes.month)]
        filas.append({"mes": f"{MESES_CORTOS[mes.month - 1]} {mes.year}", "operaciones": len(del_mes),
                      "subtotal": sum((v.subtotal for v in del_mes), CERO),
                      "total": sum((v.total for v in del_mes), CERO)})  # fmt: skip
        mes = mes.replace(year=mes.year + (mes.month == 12), month=mes.month % 12 + 1)
    columnas = [Columna("mes", "Mes"), Columna("operaciones", "Operaciones", "entero"),
                Columna("subtotal", "Subtotal MXN", "dinero"), Columna("total", "Total MXN", "dinero")]  # fmt: skip
    grafica = ("Ventas por mes (subtotal en pesos)", [(r["mes"], float(r["subtotal"])) for r in filas], "columnas")
    return Resultado(columnas, filas, totales(filas, columnas, "mes", ["operaciones", "subtotal", "total"]),
                     grafica if len(filas) > 2 else None, pesos.avisos())  # fmt: skip


def _costo_de(venta):
    from finanzas.models import CostoVenta

    if venta.cotizacion is not None:
        return CostoVenta.objects.filter(cotizacion_raiz=venta.cotizacion.raiz, cancelada_en__isnull=True).first()
    return CostoVenta.objects.filter(remision=venta.remision, cancelada_en__isnull=True).first()


def ventas_vendedor(f) -> Resultado:
    pesos = Pesos()
    filas = []
    for vendedor, del_vendedor in agrupar(_ventas(f, pesos), lambda v: v.vendedor).items():
        monto = sum((v.subtotal for v in del_vendedor), CERO)
        costeadas, utilidad = 0, CERO
        for v in del_vendedor:
            costo = _costo_de(v)
            if costo is not None and costo.estado_revision == "confirmado" and costo.utilidad_real is not None:
                costeadas += 1
                utilidad += pesos(costo.utilidad_real, costo.moneda, costo.tipo_cambio)
        filas.append({"vendedor": nombre(vendedor), "operaciones": len(del_vendedor), "monto": monto,
                      "ticket": (monto / len(del_vendedor)).quantize(CERO.scaleb(-2)), "costeadas": costeadas,
                      "utilidad": utilidad})  # fmt: skip
    filas.sort(key=lambda r: r["monto"], reverse=True)
    columnas = [Columna("vendedor", "Vendedor"), Columna("operaciones", "Operaciones", "entero"),
                Columna("monto", "Monto MXN", "dinero"), Columna("ticket", "Ticket promedio", "dinero"),
                Columna("costeadas", "Costeadas", "entero"), Columna("utilidad", "Utilidad real", "dinero")]  # fmt: skip
    grafica = ("Monto vendido por vendedor", [(r["vendedor"], float(r["monto"])) for r in filas], "barras")
    return Resultado(columnas, filas, totales(filas, columnas, "vendedor", ["operaciones", "monto", "costeadas", "utilidad"]),
                     grafica if filas else None, pesos.avisos())  # fmt: skip


def ventas_producto(f) -> Resultado:
    pesos = Pesos()
    renglones = []  # (producto, código, descripción, cantidad, importe MXN)
    for v in _ventas(f, pesos):
        if v.cotizacion is not None:
            venta = v.cotizacion.venta
            for p in venta.partidas.select_related("producto__ficha__marca"):
                renglones.append((p.producto, p.codigo, p.descripcion, p.cantidad,
                                  pesos(p.importe - p.descuento, venta.moneda, venta.tipo_cambio)))  # fmt: skip
        else:
            r = v.remision
            for p in r.partidas.select_related("producto__ficha__marca"):
                renglones.append((p.producto, p.codigo, p.descripcion, p.cantidad, pesos(p.importe, r.moneda, r.tipo_cambio)))

    def llave(r):
        producto = r[0]
        ficha = getattr(producto, "ficha", None) if producto else None
        if f.agrupar == "linea":
            return (ficha.linea if ficha and ficha.linea else "Sin línea"), ""
        if f.agrupar == "marca":
            return (ficha.marca.nombre if ficha and ficha.marca_id else "Sin marca"), ""
        if producto is None:
            return "Descripción libre", ""
        return producto.codigo or r[1], producto.nombre

    grupos = Counter()
    cantidades = Counter()
    for r in renglones:
        grupos[llave(r)] += r[4]
        cantidades[llave(r)] += r[3]
    filas = [{"grupo": g, "descripcion": d, "cantidad": cantidades[(g, d)], "importe": imp}
             for (g, d), imp in grupos.most_common()]  # fmt: skip
    titulo = {"producto": "Producto", "linea": "Línea", "marca": "Marca"}[f.agrupar]
    columnas = [Columna("grupo", titulo)]
    if f.agrupar == "producto":
        columnas.append(Columna("descripcion", "Descripción", envolver=True))
    columnas += [Columna("cantidad", "Cantidad", "decimal", decimales=2), Columna("importe", "Importe MXN", "dinero")]
    grafica = (f"Importe por {titulo.lower()} (los 10 mayores)", [(r["grupo"], float(r["importe"])) for r in filas[:10]], "barras")
    return Resultado(columnas, filas, totales(filas, columnas, "grupo", ["cantidad", "importe"]),
                     grafica if filas else None, pesos.avisos())  # fmt: skip


def cotizado(f) -> Resultado:
    from comercial.models import Cotizacion

    pesos = Pesos()
    qs = Cotizacion.objects.filter(venta__fecha__range=(f.desde, f.hasta)).exclude(
        estado__in=["cancelada", "reemplazada"]).select_related("venta__vendedor")  # fmt: skip
    if f.razon is not None:
        qs = qs.filter(razon_social=f.razon)
    if f.vendedor is not None:
        qs = qs.filter(venta__vendedor=f.vendedor)
    filas = []
    for vendedor, cots in agrupar(list(qs), lambda c: c.venta.vendedor).items():
        def suma(lista):
            return sum((pesos(c.venta.subtotal - c.venta.descuento, c.venta.moneda, c.venta.tipo_cambio) for c in lista), CERO)

        cotizado_ = suma(cots)
        cerrado = suma([c for c in cots if c.estado == "aceptada"])
        perdidas = [c for c in cots if c.estado in ("perdida", "rechazada")]
        motivos = Counter(c.motivo_perdida or "Sin motivo" for c in perdidas)
        filas.append({"vendedor": nombre(vendedor), "n": len(cots), "cotizado": cotizado_, "cerrado": cerrado,
                      "conversion": (cerrado / cotizado_) if cotizado_ else None, "perdido": suma(perdidas),
                      "motivos": ", ".join(f"{m} ({n})" for m, n in motivos.most_common())})  # fmt: skip
    filas.sort(key=lambda r: r["cotizado"], reverse=True)
    columnas = [Columna("vendedor", "Vendedor"), Columna("n", "Cotizaciones", "entero"),
                Columna("cotizado", "Cotizado MXN", "dinero"), Columna("cerrado", "Cerrado MXN", "dinero"),
                Columna("conversion", "Conversión (monto)", "porcentaje", decimales=1),
                Columna("perdido", "Perdido MXN", "dinero"), Columna("motivos", "Motivos de pérdida", envolver=True)]  # fmt: skip
    total = totales(filas, columnas, "vendedor", ["n", "cotizado", "cerrado", "perdido"])
    total["conversion"] = (total["cerrado"] / total["cotizado"]) if total["cotizado"] else None
    grafica = ("Cotizado por vendedor", [(r["vendedor"], float(r["cotizado"])) for r in filas], "barras")
    return Resultado(columnas, filas, total, grafica if filas else None,
                     pesos.avisos() + ["La conversión se mide en monto (cerrado entre cotizado), no en número de cotizaciones."])  # fmt: skip


def cobranza(f) -> Resultado:
    """Lo que falta por cobrar de cada venta, con IVA: el saldo sale de la tabla de pagos."""
    from django.utils import timezone

    from finanzas.models import CostoVenta
    from finanzas.servicios import estados_de_cobro

    pesos = Pesos()
    qs = CostoVenta.objects.filter(cancelada_en__isnull=True, fecha__range=(f.desde, f.hasta)).select_related(
        "cliente", "vendedor", "cotizacion__venta", "remision")  # fmt: skip
    if f.razon is not None:
        qs = qs.filter(razon_social=f.razon)
    if f.vendedor is not None:
        qs = qs.filter(vendedor=f.vendedor)
    costos = list(qs.order_by("fecha"))
    estados = estados_de_cobro(costos)
    hoy = timezone.localdate()
    filas = [{"folio": c.documento_folio, "_url": url("finanzas:costo_detalle", c.pk), "cliente": c.cliente.nombre,
              "vendedor": nombre(c.vendedor), "fecha": c.fecha, "dias": (hoy - c.fecha).days,
              "total": estados[c.pk].total, "cobrado": estados[c.pk].pagado, "saldo": estados[c.pk].saldo,
              "moneda": c.moneda, "mxn": pesos(estados[c.pk].saldo, c.moneda, c.tipo_cambio)}
             for c in costos if estados[c.pk].saldo > 0]  # fmt: skip
    columnas = [Columna("folio", "Venta"), Columna("cliente", "Cliente"), Columna("vendedor", "Vendedor"),
                Columna("fecha", "Fecha", "fecha"), Columna("dias", "Días", "entero"),
                Columna("total", "Total con IVA", "dinero"), Columna("cobrado", "Cobrado", "dinero"),
                Columna("saldo", "Saldo", "dinero"), Columna("moneda", "Moneda"),
                Columna("mxn", "Saldo MXN", "dinero")]  # fmt: skip
    total = totales(filas, columnas, "folio", ["mxn"])
    return Resultado(columnas, filas, total, None,
                     pesos.avisos() + ["Seguimiento operativo: lo fiscal sigue en CONTPAQ."], enlace="folio")  # fmt: skip


def comisiones(f) -> Resultado:
    from finanzas.models import Comision

    qs = Comision.objects.filter(cancelada_en__isnull=True, periodo__range=(f.desde.replace(day=1), f.hasta)).select_related(
        "vendedor", "costo_venta__cliente")  # fmt: skip
    if f.razon is not None:
        qs = qs.filter(costo_venta__razon_social=f.razon)
    if f.vendedor is not None:
        qs = qs.filter(vendedor=f.vendedor)
    filas = [{"periodo": c.periodo, "vendedor": nombre(c.vendedor), "cliente": c.costo_venta.cliente.nombre,
              "folio": c.costo_venta.documento_folio, "base_calculo": c.get_base_calculo_display(),
              "monto_base": c.monto_base, "porcentaje_aplicado": c.porcentaje_aplicado,
              "monto_comision": c.monto_comision, "estado": c.get_estado_display()}
             for c in qs.order_by("periodo", "vendedor__first_name")]  # fmt: skip
    columnas = [Columna("periodo", "Periodo", "fecha"), Columna("vendedor", "Vendedor"), Columna("cliente", "Cliente"),
                Columna("folio", "Venta"), Columna("base_calculo", "Base"),
                Columna("monto_base", "Monto base MXN", "dinero"),
                Columna("porcentaje_aplicado", "Porcentaje", "decimal"),
                Columna("monto_comision", "Comisión MXN", "dinero"), Columna("estado", "Estado")]  # fmt: skip
    por_vendedor = Counter()
    for r in filas:
        por_vendedor[r["vendedor"]] += r["monto_comision"]
    grafica = ("Comisión por vendedor", [(k, float(v)) for k, v in por_vendedor.most_common()], "barras")
    return Resultado(columnas, filas, totales(filas, columnas, "vendedor", ["monto_base", "monto_comision"]),
                     grafica if filas else None)  # fmt: skip
