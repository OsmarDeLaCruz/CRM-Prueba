"""Inventario: 3 almacenes y el libro de movimientos de 3 años (unos 100 mil a escala 1), con existencias, costo
promedio y unas 2 mil reservas.

Depende de compras y ventas porque arma el libro entero en orden de fecha, como lo habría escrito el uso real (el
orden del libro es el de inserción y en ese orden se calcula el costo promedio): el inventario inicial, la entrada de
cada partida recibida, la salida de cada partida entregada, y lo propio del almacén (traspasos, ajustes, consumos,
devoluciones y algunos reversos). Cada salida que no alcanzaría lleva antes la compra de mostrador que la habría
surtido, porque sin INVENTARIO_PERMITIR_NEGATIVO nada queda en negativo.

Los saldos se calculan con las mismas reglas que `recalcular_existencias` (djangom.inventario.costo) y la Existencia
queda igual al libro; lo apartado, igual a las reservas activas (lo pendiente de cada pedido abierto, en el almacén
por defecto). Cada movimiento y cada reserva llevan su alta en la bitácora, y las PartidaEntrega y PartidaRecepcion
apuntan a su movimiento, como las deja el servicio.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.auditoria.models import Evento, Registro
from djangom.catalogo.models import Producto
from djangom.compras.models import OrdenCompra, PartidaRecepcion
from djangom.folios.models import Consecutivo, Serie
from djangom.inventario import costo as reglas
from djangom.inventario.models import Almacen, Conteo, ConteoPartida, Existencia, Movimiento, Reserva
from djangom.ventas.models import PartidaEntrega, PartidaVenta, Venta

from .base import Contexto

DEPENDE = ("catalogo", "compras", "ventas")
CERO = Decimal("0")
MODELO = "djangom_inventario.Movimiento"


def almacenes() -> list[Almacen]:
    """Los 3 almacenes (el central por defecto). También los pide compras: una recepción necesita el por defecto."""
    datos = [("Almacén central", "CEN", True), ("Sucursal Norte", "NTE", False), ("Sucursal Sur", "SUR", False)]
    return [
        Almacen.objects.get_or_create(clave=clave, defaults={"nombre": nombre, "por_defecto": defecto})[0]
        for nombre, clave, defecto in datos
    ]


def _costo_de_salida(saldo: reglas.Saldo, producto) -> Decimal:
    if saldo.cantidad > 0 or saldo.promedio > 0:
        return saldo.promedio
    return reglas.redondear(producto.costo or CERO)


def _simular(eventos, productos, cen):
    """Recorre los eventos en orden y devuelve (movimientos sin guardar, saldos) con las reglas de costo.py."""
    saldos = defaultdict(reglas.Saldo)
    movs = []

    def mover(e, tipo, prod, cantidad, costo, origen=None, destino=None, **extra):
        m = Movimiento(tipo=tipo, producto=prod, origen=origen, destino=destino, cantidad=cantidad,
                       costo_unitario=costo, fecha=e["fecha"], usuario=e["usuario"], motivo=extra.pop("motivo", ""),
                       **extra)  # fmt: skip
        if origen is not None:
            saldos[(prod.pk, origen.pk)] = reglas.salir(saldos[(prod.pk, origen.pk)], cantidad, costo)
        if destino is not None:
            saldos[(prod.pk, destino.pk)] = reglas.entrar(saldos[(prod.pk, destino.pk)], cantidad, costo)
        movs.append(m)
        return m

    for e in eventos:
        prod, q, tipo = productos[e["producto"]], e["cantidad"], e["tipo"]
        alm = e.get("almacen", cen)
        actual = saldos[(prod.pk, alm.pk)]
        if tipo == "entrada":
            m = mover(e, "entrada", prod, q, e["costo"], destino=alm, motivo=e.get("motivo", ""), **e.get("ref", {}))
            e["mov"] = m
        elif tipo == "salida":
            if actual.cantidad < q:  # la compra de mostrador que la habría surtido
                falta = q - max(actual.cantidad, CERO) + Decimal(5)
                mover({**e, "fecha": e["fecha"] - timedelta(minutes=30)}, "entrada", prod, falta,
                      reglas.redondear(prod.costo or CERO), destino=alm, motivo="Compra de mostrador")  # fmt: skip
                actual = saldos[(prod.pk, alm.pk)]
            m = mover(e, "salida", prod, q, _costo_de_salida(actual, prod), origen=alm, motivo=e.get("motivo", ""),
                      **e.get("ref", {}))  # fmt: skip
            e["mov"] = m
        elif tipo == "consumo":
            q = min(q, max(actual.cantidad, CERO))
            if q > 0:
                mover(e, "salida", prod, q, _costo_de_salida(actual, prod), origen=alm, motivo="Consumo interno")
        elif tipo == "traspaso":
            q = min(q, max(actual.cantidad, CERO))
            if q > 0:
                mover(e, "traspaso", prod, q, _costo_de_salida(actual, prod), origen=alm, destino=e["destino"],
                      motivo="Surtido de sucursal")  # fmt: skip
        elif tipo == "ajuste":
            if q > 0:
                mover(e, "ajuste", prod, q, _costo_de_salida(actual, prod), destino=alm, motivo="Conteo: sobrante")
            else:
                q = min(-q, max(actual.cantidad, CERO))
                if q > 0:
                    mover(e, "ajuste", prod, q, _costo_de_salida(actual, prod), origen=alm, motivo="Merma")
        elif tipo == "reverso":
            original = e["de"].get("mov")
            if original is not None and actual.cantidad >= original.cantidad:
                mover(e, "entrada", prod, original.cantidad, original.costo_unitario, origen=alm,
                      revierte=original, motivo="Se capturó dos veces")  # fmt: skip
    return movs, saldos


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    cen, nte, sur = almacenes()
    sucursales = [nte, sur]
    productos = {p.pk: p for p in Producto.objects.filter(inventariable=True)}
    lista = list(productos.values())
    activos = [p for p in lista if p.activo]
    hoy = ctx.hoy
    inicio = hoy - timedelta(days=3 * 365 + 1)
    ct_orden = ContentType.objects.get_for_model(OrdenCompra)
    ct_venta = ContentType.objects.get_for_model(Venta)
    usuarios = ctx.usuarios
    eventos = []

    for p in lista:  # inventario inicial
        for alm, prob in ((cen, 1), (nte, 0.4), (sur, 0.4)):
            if a.random() < prob:
                eventos.append({"fecha": inicio + timedelta(minutes=a.randint(0, 600)), "tipo": "entrada",
                                "producto": p.pk, "almacen": alm, "cantidad": Decimal(a.randint(20, 200)),
                                "costo": reglas.redondear(p.costo or CERO), "motivo": "Inventario inicial",
                                "usuario": ctx.jefes[0]})  # fmt: skip

    recibidas = (PartidaRecepcion.objects.filter(partida__inventariable=True, partida__producto__isnull=False)
                 .select_related("recepcion__orden", "partida"))  # fmt: skip
    for pr in recibidas:
        r = pr.recepcion
        eventos.append({"fecha": _momento(r.fecha, a, hoy), "tipo": "entrada", "producto": pr.partida.producto_id,
                        "cantidad": pr.cantidad, "costo": pr.costo_unitario, "usuario": r.creado_por,
                        "motivo": f"Recepción {r.numero} de {r.orden}", "enlace": pr,
                        "ref": {"referencia_tipo": ct_orden, "referencia_id": str(r.orden_id),
                                "referencia_texto": str(r.orden)[:200]}})  # fmt: skip
    entregadas = (PartidaEntrega.objects.filter(partida__inventariable=True, partida__producto__isnull=False)
                  .select_related("entrega__venta", "partida"))  # fmt: skip
    for pe in entregadas:
        en = pe.entrega
        eventos.append({"fecha": _momento(en.fecha, a, hoy), "tipo": "salida", "producto": pe.partida.producto_id,
                        "cantidad": pe.cantidad, "usuario": en.creado_por, "enlace": pe,
                        "motivo": f"Entrega {en.numero} de {en.venta}",
                        "ref": {"referencia_tipo": ct_venta, "referencia_id": str(en.venta_id),
                                "referencia_texto": str(en.venta)[:200]}})  # fmt: skip

    propios = max(0, ctx.n(100_000) - len(eventos))
    for _ in range(propios):
        p = a.choice(activos)
        fecha = inicio + timedelta(days=a.randint(1, 3 * 365), minutes=a.randint(540, 1100))
        fecha = min(fecha, hoy - timedelta(minutes=5))
        e = {"fecha": fecha, "producto": p.pk, "usuario": a.choice(usuarios), "cantidad": Decimal(a.randint(1, 30))}
        tipo = a.choices(("traspaso", "ajuste", "consumo", "devolucion"), (45, 25, 15, 15))[0]
        if tipo == "traspaso":
            if a.random() < 0.8:
                e.update(tipo="traspaso", almacen=cen, destino=a.choice(sucursales))
            else:
                e.update(tipo="traspaso", almacen=a.choice(sucursales), destino=cen)
        elif tipo == "ajuste":
            e.update(
                tipo="ajuste", almacen=a.choice((cen, cen, nte, sur)), cantidad=e["cantidad"] * a.choice((1, -1, -1))
            )
        elif tipo == "consumo":
            e.update(tipo="consumo", almacen=a.choice((cen, nte, sur)))
        else:
            e.update(
                tipo="entrada", almacen=cen, costo=reglas.redondear(p.costo or CERO), motivo="Devolución de cliente"
            )
            if a.random() < 0.05:
                eventos.append({"fecha": fecha + timedelta(minutes=20), "tipo": "reverso", "producto": p.pk,
                                "almacen": cen, "cantidad": e["cantidad"], "de": e, "usuario": ctx.jefes[0]})  # fmt: skip
        eventos.append(e)

    # Reservas: lo que falta entregar de cada pedido abierto, en el almacén por defecto.
    entregado = defaultdict(Decimal)
    for pe in PartidaEntrega.objects.filter(entrega__estado="registrada").values("partida_id", "cantidad"):
        entregado[pe["partida_id"]] += pe["cantidad"]
    abiertas = PartidaVenta.objects.filter(
        venta__estado__in=["aceptada", "entrega_parcial"], inventariable=True, producto__isnull=False
    ).select_related("venta")
    reservas = []
    for pv in abiertas.order_by("venta__aceptada_el", "producto_id", "pk"):
        falta = pv.cantidad - entregado[pv.pk]
        if falta > 0:
            reservas.append(Reserva(producto_id=pv.producto_id, almacen=cen, cantidad=falta, creada=pv.venta.aceptada_el,
                                    usuario=pv.venta.vendedor, referencia_tipo=ct_venta,
                                    referencia_id=str(pv.venta_id), referencia_texto=str(pv.venta)[:200]))  # fmt: skip

    def orden(lista_eventos):
        return sorted(lista_eventos, key=lambda e: (e["fecha"], e["tipo"] != "entrada"))

    eventos = orden(eventos)
    movs, saldos = _simular(eventos, productos, cen)
    apartado = defaultdict(Decimal)
    for r in reservas:
        apartado[(r.producto_id, cen.pk)] += r.cantidad
    faltas = [
        (llave, total - saldos[llave].cantidad) for llave, total in apartado.items() if saldos[llave].cantidad < total
    ]
    if faltas:  # lo que habría llegado para poder apartar: una compra reciente
        for (prod_id, _), falta in faltas:
            eventos.append({"fecha": hoy - timedelta(hours=2), "tipo": "entrada", "producto": prod_id,
                            "cantidad": falta + 10, "costo": reglas.redondear(productos[prod_id].costo or CERO),
                            "motivo": "Compra de mostrador", "usuario": ctx.jefes[0]})  # fmt: skip
        for e in eventos:
            e.pop("mov", None)
        eventos = orden(eventos)
        movs, saldos = _simular(eventos, productos, cen)

    s, _ = Serie.objects.get_or_create(clave="inventario", defaults={"prefijo": "INV-", "relleno": 6})
    for i, m in enumerate(movs, start=1):
        m.folio = s.formatear(i, m.fecha.date())
    Consecutivo.objects.update_or_create(serie=s, periodo="", defaults={"ultimo": len(movs)})
    # bulk_create en tandas que cortan antes de cada reverso: el reverso apunta a un original ya guardado.
    tanda = []
    for m in movs:
        if m.revierte is not None and m.revierte.pk is None:
            Movimiento.objects.bulk_create(tanda, batch_size=5000)
            tanda = []
        if m.revierte is not None:
            m.revierte_id = m.revierte.pk
        tanda.append(m)
    Movimiento.objects.bulk_create(tanda, batch_size=5000)

    Reserva.objects.bulk_create(reservas, batch_size=5000)
    Existencia.objects.bulk_create(
        [Existencia(producto_id=pid, almacen_id=aid, cantidad=sal.cantidad, costo_promedio=sal.promedio,
                    reservado=apartado.get((pid, aid), CERO)) for (pid, aid), sal in saldos.items()],
        batch_size=5000,
    )  # fmt: skip

    por_entrega, por_recepcion = [], []
    for e in eventos:
        if "enlace" in e and e.get("mov") is not None:
            e["enlace"].movimiento = {"modelo": MODELO, "pk": e["mov"].pk}
            (por_entrega if isinstance(e["enlace"], PartidaEntrega) else por_recepcion).append(e["enlace"])
    PartidaEntrega.objects.bulk_update(por_entrega, ["movimiento"], batch_size=5000)
    PartidaRecepcion.objects.bulk_update(por_recepcion, ["movimiento"], batch_size=5000)

    ct_mov = ContentType.objects.get_for_model(Movimiento)
    ct_res = ContentType.objects.get_for_model(Reserva)
    filas = [
        Registro(content_type=ct_mov, object_id=str(m.pk), objeto_texto=f"{m.folio} · {m.get_tipo_display()}",
                 evento=Evento.CREADO, fecha=m.fecha, usuario=m.usuario, nota=m.motivo,
                 cambios={"tipo": [None, m.tipo], "cantidad": [None, f"{m.cantidad.normalize():f}"]},
                 datos={"producto": m.producto_id, **({"revierte": m.revierte.folio} if m.revierte_id else {})})
        for m in movs
    ]  # fmt: skip
    filas += [
        Registro(content_type=ct_res, object_id=str(r.pk), objeto_texto=str(r.referencia_texto)[:200],
                 evento=Evento.CREADO, fecha=r.creada, usuario=r.usuario,
                 cambios={"cantidad": [None, f"{r.cantidad.normalize():f}"]}, datos={"producto": r.producto_id})
        for r in reservas
    ]  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)

    # Un conteo abierto de la sucursal norte, a medio capturar: lo que se ve en la pantalla de conteos.
    sc, _ = Serie.objects.get_or_create(clave="conteos_inventario", defaults={"prefijo": "CF-", "relleno": 4})
    Consecutivo.objects.update_or_create(serie=sc, periodo="", defaults={"ultimo": 1})
    conteo = Conteo.objects.create(folio=sc.formatear(1, hoy.date()), almacen=nte, creado_por=ctx.jefes[0],
                                   notas="Conteo trimestral.")  # fmt: skip
    en_norte = [(pid, sal.cantidad) for (pid, aid), sal in saldos.items() if aid == nte.pk][:300]
    ConteoPartida.objects.bulk_create(
        [ConteoPartida(conteo=conteo, producto_id=pid, sistema=c, contado=c if a.random() < 0.5 else None)
         for pid, c in en_norte]
    )  # fmt: skip

    con_mov = list({m.producto_id for m in movs})
    return {
        "productos": a.sample(con_mov, min(1500, len(con_mov))),
        "codigos": [productos[pid].codigo for pid in a.sample(con_mov, min(300, len(con_mov)))],
        "movimientos": [m.pk for m in a.sample(movs, min(2000, len(movs)))],
        "almacenes": [cen.pk, nte.pk, sur.pk],
        "categorias": list({p.categoria_id for p in activos if p.categoria_id})[:40],
        "conteos": [conteo.pk],
        "palabras": ["tornillo", "cable", "pintura", "guante", "tubo", "foco"],
        "jefes": [u.username for u in ctx.jefes],
    }


def _momento(dia, a, hoy):
    m = timezone.make_aware(datetime.combine(dia, time(a.randint(9, 18), a.randint(0, 59))))
    return min(m, hoy - timedelta(minutes=1))
