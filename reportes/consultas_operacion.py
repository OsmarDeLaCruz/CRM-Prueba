"""Reportes de inventario, operación y compras: existencias al corte, kardex, vencidos, OT, compras, equipos."""

from collections import Counter
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from djangom.exportar import Columna

from .base import CERO, Pesos, Resultado, agrupar, totales, url


def existencias(f) -> Resultado:
    from almacen.servicios import almacen_de, existencias_a_fecha

    # Cada empresa tiene su almacén: con razón social, solo lo del suyo.
    almacen = almacen_de(f.razon) if f.razon is not None else None
    filas = [{"clave": v["producto"].codigo, "descripcion": v["producto"].nombre, "existencia": v["existencia"],
              "costo_unitario": v["costo_unitario"], "costo_total": v["costo_total"], "moneda": "MXN"}
             for v in existencias_a_fecha(f.corte, almacen=almacen) if v["existencia"] != 0]  # fmt: skip
    columnas = [Columna("clave", "Clave"), Columna("descripcion", "Descripción", envolver=True),
                Columna("existencia", "Existencia", "decimal", decimales=2),
                Columna("costo_unitario", "Costo unitario", "dinero", decimales=4),
                Columna("costo_total", "Costo total", "dinero"), Columna("moneda", "Moneda")]  # fmt: skip
    return Resultado(columnas, filas, totales(filas, columnas, "clave", ["existencia", "costo_total"]), None,
                     ["Costo unitario: costo promedio a la fecha de corte, el mismo de la pantalla de Inventario."])  # fmt: skip


def kardex(f) -> Resultado:
    from djangom.catalogo.models import Producto
    from djangom.inventario import servicios as inventario

    columnas = [Columna("fecha", "Fecha", "fecha"), Columna("tipo", "Movimiento"), Columna("referencia", "Referencia"),
                Columna("entrada", "Entrada", "decimal", decimales=2), Columna("salida", "Salida", "decimal", decimales=2),
                Columna("existencia", "Existencia", "decimal", decimales=2)]  # fmt: skip
    if not f.clave:
        return Resultado(columnas, [], None, None, ["Escribe la clave de un producto."])
    producto = Producto.objects.filter(codigo__iexact=f.clave.strip()).first()
    if producto is None:
        return Resultado(columnas, [], None, None, ["No existe un producto con esa clave."])
    from almacen.servicios import almacen_de

    almacen = almacen_de(f.razon) if f.razon is not None else None
    inicial, movimientos = inventario.kardex(producto, almacen, desde=f.desde, hasta=f.hasta)
    filas = [{"fecha": None, "tipo": "Saldo inicial", "referencia": "", "entrada": None, "salida": None,
              "existencia": inicial}]  # fmt: skip
    for m in movimientos:
        filas.append({"fecha": timezone.localtime(m.fecha).date(), "tipo": m.get_tipo_display(),
                      "referencia": m.referencia_texto or m.motivo or m.folio, "entrada": m.entra or None,
                      "salida": m.sale or None, "existencia": m.saldo})  # fmt: skip
    total = totales(filas[1:], columnas, "tipo", ["entrada", "salida"])
    return Resultado(columnas, filas, total, None, [f"{producto.codigo} · {producto.nombre}"])


def vencidos(f) -> Resultado:
    from almacen.models import Apartado
    from operacion.models import Remision

    hoy = timezone.localdate()
    apartados = Apartado.objects.filter(estado__in=["activo", "vencido"]).filter(
        Q(fecha_limite__lt=hoy) | Q(estado="vencido")).select_related("producto", "cliente", "remision")  # fmt: skip
    remisiones = Remision.objects.filter(tipo__in=["prestamo", "prueba"], estado__in=["abierta", "vencida"]).filter(
        Q(fecha_limite_devolucion__lt=hoy) | Q(estado="vencida")).select_related("cliente")  # fmt: skip
    if f.razon is not None:
        apartados, remisiones = apartados.filter(razon_social=f.razon), remisiones.filter(razon_social=f.razon)
    if f.vendedor is not None:
        remisiones = remisiones.filter(vendedor=f.vendedor)
        apartados = apartados.filter(cotizacion__venta__vendedor=f.vendedor)
    pesos = Pesos()
    filas = []
    for a in apartados:
        limite = a.fecha_limite
        filas.append({"tipo": "Apartado", "folio": a.remision.folio if a.remision_id else f"Apartado {a.pk}",
                      "_url": url("operacion:remision_detalle", a.remision_id) if a.remision_id else "",
                      "cliente": a.cliente.nombre if a.cliente_id else "—",
                      "detalle": f"{a.producto.codigo} · {a.cantidad.normalize():f} pz",
                      "limite": limite, "dias": (hoy - limite).days if limite else None,
                      "monto": (a.cantidad * Decimal(a.producto.precio or 0)).quantize(Decimal("0.01"))})  # fmt: skip
    for r in remisiones:
        limite = r.fecha_limite_devolucion
        filas.append({"tipo": r.get_tipo_display(), "folio": r.folio, "_url": url("operacion:remision_detalle", r.pk),
                      "cliente": r.cliente.nombre, "detalle": r.get_estado_display(), "limite": limite,
                      "dias": (hoy - limite).days if limite else None, "monto": pesos(r.total, r.moneda, r.tipo_cambio)})  # fmt: skip
    filas.sort(key=lambda r: -(r["dias"] or 0))
    columnas = [Columna("tipo", "Tipo"), Columna("folio", "Folio"), Columna("cliente", "Cliente"),
                Columna("detalle", "Detalle"), Columna("limite", "Fecha límite", "fecha"),
                Columna("dias", "Días vencido", "entero"), Columna("monto", "Monto MXN", "dinero")]  # fmt: skip
    return Resultado(columnas, filas, totales(filas, columnas, "tipo", ["monto"]), None, pesos.avisos(), enlace="folio")


def ordenes_trabajo(f) -> Resultado:
    from operacion.models import OrdenTrabajo

    qs = OrdenTrabajo.objects.filter(fecha__range=(f.desde, f.hasta)).select_related("cliente").order_by("fecha", "pk")
    if f.razon is not None:
        qs = qs.filter(razon_social=f.razon)
    if f.vendedor is not None:
        qs = qs.filter(vendedor=f.vendedor)
    if f.tipo_ot:
        qs = qs.filter(tipo=f.tipo_ot)
    hoy = timezone.localdate()
    filas = []
    for ot in qs:
        terminada = timezone.localtime(ot.terminada_en).date() if ot.terminada_en else None
        fin = terminada or hoy
        retraso = max((fin - ot.fecha_compromiso).days, 0) if ot.fecha_compromiso and ot.estado != "cancelada" else None
        filas.append({"folio": ot.folio, "_url": url("operacion:ot_detalle", ot.pk), "tipo": ot.get_tipo_display(),
                      "estado": ot.get_estado_display(), "cliente": ot.cliente.nombre, "fecha": ot.fecha,
                      "fecha_compromiso": ot.fecha_compromiso, "ciclo": (terminada - ot.fecha).days if terminada else None,
                      "retraso": retraso})  # fmt: skip
    columnas = [Columna("folio", "Folio"), Columna("tipo", "Tipo"), Columna("estado", "Estado"),
                Columna("cliente", "Cliente"), Columna("fecha", "Fecha", "fecha"),
                Columna("fecha_compromiso", "Compromiso", "fecha"), Columna("ciclo", "Ciclo (días)", "entero"),
                Columna("retraso", "Retraso (días)", "entero")]  # fmt: skip
    # Con un tipo elegido se ven sus estados; con todos, la carga de cada tipo (separa fabricación o maquinado).
    llave, titulo = ("estado", "Órdenes por estado") if f.tipo_ot else ("tipo", "Órdenes por tipo")
    conteo = Counter(r[llave] for r in filas)
    grafica = (titulo, [(k, v) for k, v in conteo.most_common()], "barras")
    return Resultado(columnas, filas, None, grafica if filas else None, enlace="folio")


def compras_proveedor(f) -> Resultado:
    from djangom.compras.models import OrdenCompra

    qs = OrdenCompra.objects.filter(fecha__range=(f.desde, f.hasta)).exclude(
        estado__in=["borrador", "cancelada"]).select_related("proveedor")  # fmt: skip
    if f.razon is not None:
        qs = qs.filter(coebsa__razon_social=f.razon)
    pesos = Pesos()
    filas = []
    for proveedor, ordenes in agrupar(list(qs), lambda o: o.proveedor).items():
        prometidos = [(o.fecha_esperada - o.fecha).days for o in ordenes if o.fecha_esperada]
        recibidas = [o for o in ordenes if o.recibida_el]
        reales = [(timezone.localtime(o.recibida_el).date() - o.fecha).days for o in recibidas]
        tarde = sum(1 for o in recibidas if o.fecha_esperada and timezone.localtime(o.recibida_el).date() > o.fecha_esperada)
        filas.append({"proveedor": proveedor.nombre, "ocs": len(ordenes),
                      "monto": sum((pesos(o.total, o.moneda, o.tipo_cambio) for o in ordenes), CERO),
                      "prometido": Decimal(sum(prometidos)) / len(prometidos) if prometidos else None,
                      "real": Decimal(sum(reales)) / len(reales) if reales else None, "tarde": tarde})  # fmt: skip
    filas.sort(key=lambda r: r["monto"], reverse=True)
    columnas = [Columna("proveedor", "Proveedor"), Columna("ocs", "OC", "entero"), Columna("monto", "Monto MXN", "dinero"),
                Columna("prometido", "Días prometidos", "decimal", decimales=1),
                Columna("real", "Días reales", "decimal", decimales=1), Columna("tarde", "Entregas tarde", "entero")]  # fmt: skip
    grafica = ("Monto comprado por proveedor", [(r["proveedor"], float(r["monto"])) for r in filas[:10]], "barras")
    return Resultado(columnas, filas, totales(filas, columnas, "proveedor", ["ocs", "monto", "tarde"]),
                     grafica if filas else None, pesos.avisos())  # fmt: skip


def equipos_entregados(f) -> Resultado:
    from operacion.models import Equipo

    qs = (Equipo.objects.filter(estado="entregado", entregado_en__date__range=(f.desde, f.hasta))
          .select_related("cliente").prefetch_related("series"))  # fmt: skip
    if f.razon is not None:
        qs = qs.filter(razon_social=f.razon)
    if f.vendedor is not None:
        qs = qs.filter(vendedor=f.vendedor)
    filas = [{"folio_acta": e.folio, "_url": url("operacion:equipo_detalle", e.pk),
              "entregado_en": timezone.localtime(e.entregado_en).date(), "cliente": e.cliente.nombre if e.cliente_id else "—",
              "marca": e.marca, "modelo": e.modelo, "serie_bomba": e.series_bomba, "n": e.cantidad_equipos}
             for e in qs.order_by("entregado_en")]  # fmt: skip
    columnas = [Columna("folio_acta", "Acta"), Columna("entregado_en", "Entregado", "fecha"), Columna("cliente", "Cliente"),
                Columna("marca", "Marca"), Columna("modelo", "Modelo"), Columna("serie_bomba", "Serie de la bomba"),
                Columna("n", "Equipos", "entero")]  # fmt: skip
    return Resultado(columnas, filas, totales(filas, columnas, "folio_acta", ["n"]), None, enlace="folio_acta")


