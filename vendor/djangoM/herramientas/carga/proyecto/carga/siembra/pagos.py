"""Pagos: unos 60 mil cobros a escala 1 que dejan cerca del 25 % de los pedidos con saldo (varios vencidos), recibos
repartidos entre pedidos del mismo cliente, unos 500 anticipos (la mayoría aplicados después), ~1 % de reversos y unos
3 mil pagos a proveedores sobre sus facturas.

Como los deja `servicios._registrar`: una fila por documento del recibo, todas con el mismo `grupo` y folio (REC- de
la serie «cobros», PAG- de «pagos_proveedor», en orden de fecha y con el Consecutivo en el último); «liquidación» si la
fila deja el documento en cero y «abono» si no. Aplicar un anticipo son dos filas sin caja del mismo grupo (aplicación
negativa sin documento y abono o liquidación en el pedido) que apuntan al anticipo. Un reverso es una fila nueva con el
monto contrario que apunta a la original, en su propio recibo; el cobro bueno se vuelve a registrar después. La
bitácora lleva el alta de cada fila y la nota en el documento. Las facturas de proveedor quedan con el `estado` que
dejaría `sincronizar_estado` (la siembra no pasa por la señal de post_save).
"""

import uuid
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.auditoria.models import Evento, Registro
from djangom.compras.models import FacturaProveedor
from djangom.pagos.models import Pago
from djangom.ventas.models import Venta

from .base import Contexto
from .ventas import momento, serie

DEPENDE = ("ventas", "compras")
CERO = Decimal("0")
CENTAVO = Decimal("0.01")


def _parte(a, monto: Decimal) -> Decimal:
    return max(CENTAVO, (monto * Decimal(a.randint(20, 70)) / 100).quantize(CENTAVO))


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    hoy = timezone.localdate(ctx.hoy)
    ct_venta = ContentType.objects.get_for_model(Venta)
    ct_factura = ContentType.objects.get_for_model(FacturaProveedor)
    pedidos = list(Venta.objects.filter(aceptada_el__isnull=False).exclude(estado="cancelada").exclude(total=0)
                   .select_related("cliente").order_by("aceptada_el"))  # fmt: skip
    pagado = defaultdict(Decimal)
    recibos = []  # cada recibo: {"fecha", "contacto", "filas": [Pago sin folio]}

    def recibo(fecha, contacto, filas, usuario):
        grupo = uuid.UUID(int=a.getrandbits(128), version=4)
        comun = {"grupo": grupo, "fecha": fecha, "usuario": usuario, "contacto": contacto, "moneda": "MXN"}
        for f in filas:
            for campo, valor in comun.items():
                setattr(f, campo, valor)
        recibos.append({"fecha": fecha, "filas": filas, "direccion": filas[0].direccion})
        return filas

    def cobro_de(v, monto, **extra):
        pagado[v.pk] += monto
        tipo = "liquidacion" if pagado[v.pk] >= v.total else "abono"
        return Pago(direccion="cobro", tipo=tipo, venta=v, documento_texto=f"Pedido {v.folio_pedido}", monto=monto,
                    forma_pago=extra.pop("forma_pago", a.choice(("03", "03", "03", "01", "04"))),
                    referencia=f"SPEI {a.randint(10**9, 10**10 - 1)}" if a.random() < 0.6 else "", **extra)  # fmt: skip

    # Qué deja cada pedido: pagado, con saldo (abonado en parte) o sin cobrar. Lo reciente se debe más.
    sin_cobrar, por_cliente = [], defaultdict(list)
    for v in pedidos:
        inicio = timezone.localdate(v.aceptada_el)
        vence = inicio + timedelta(days=v.dias_credito)
        reciente = (hoy - inicio).days < 60
        suerte = a.random()
        if suerte < (0.35 if reciente else 0.08):
            sin_cobrar.append(v)
            continue
        parcial = suerte < (0.55 if reciente else 0.22)
        restante = v.total
        dia = inicio
        abonos = a.choice((1, 2, 3, 3, 4))
        for i in range(abonos):
            ultimo = i == abonos - 1
            if ultimo and parcial:
                break
            monto = restante if ultimo else _parte(a, restante)
            dia = min(dia + timedelta(days=a.randint(0, max(1, v.dias_credito or 3))), hoy)
            if not ultimo and monto >= restante:
                continue
            por_cliente[(v.cliente_id, dia)].append((v, monto))
            restante -= monto
        if parcial and restante == v.total:
            m = _parte(a, v.total)
            por_cliente[(v.cliente_id, min(vence, hoy))].append((v, m))
    # Un recibo por cliente y día: si pagó varios pedidos ese día, el recibo los reparte.
    for (_, dia), partes in sorted(por_cliente.items(), key=lambda x: x[0][1]):
        v0 = partes[0][0]
        filas = [cobro_de(v, m) for v, m in partes]
        recibo(dia, v0.cliente, filas, v0.vendedor or a.choice(ctx.vendedores))

    # Anticipos: la mitad sobre pedidos sin cobrar del mismo cliente (se aplican después), el resto sin aplicar.
    anticipos = []
    for v in a.sample(sin_cobrar, min(len(sin_cobrar), ctx.n(500))):
        inicio = timezone.localdate(v.aceptada_el)
        dia = max(inicio - timedelta(days=a.randint(0, 5)), hoy - timedelta(days=3 * 365))
        monto = (v.total * Decimal(a.choice((30, 50, 100))) / 100).quantize(CENTAVO)
        ant = Pago(direccion="cobro", tipo="anticipo", monto=monto, forma_pago="03", notas="Anticipo del pedido")
        recibo(dia, v.cliente, [ant], v.vendedor or a.choice(ctx.vendedores))
        anticipos.append((ant, v, max(dia, inicio)))
    aplicaciones = []
    for ant, v, dia in anticipos:
        if a.random() < 0.6:
            monto = min(ant.monto, v.total)
            pagado[v.pk] += monto
            tipo = "liquidacion" if pagado[v.pk] >= v.total else "abono"
            aplicaciones.append((ant, v, dia, monto, tipo))

    reversos = []
    candidatas = [f for r in recibos for f in r["filas"] if f.tipo == "abono" and f.venta_id]
    for f in a.sample(candidatas, min(len(candidatas), len(candidatas) // 40 or 1)):
        reversos.append(f)

    # Pagos a proveedores sobre sus facturas.
    facturas = list(FacturaProveedor.objects.exclude(estado="cancelada").select_related("proveedor"))
    pagado_f = defaultdict(Decimal)
    for fac in facturas:
        suerte = a.random()
        reciente = (hoy - fac.fecha).days < 45
        if suerte < (0.6 if reciente else 0.15):
            continue
        partes = [fac.total] if a.random() < 0.8 else [_parte(a, fac.total)]
        if len(partes) == 1 and partes[0] < fac.total and a.random() < 0.6:
            partes.append(fac.total - partes[0])
        dia = fac.fecha
        for monto in partes:
            dia = min(dia + timedelta(days=a.randint(0, max(1, (fac.vencimiento - fac.fecha).days))), hoy)
            pagado_f[fac.pk] += monto
            tipo = "liquidacion" if pagado_f[fac.pk] >= fac.total else "abono"
            fila = Pago(direccion="pago", tipo=tipo, documento_tipo=ct_factura, documento_id=str(fac.pk),
                        documento_texto=fac.titulo[:200], monto=monto, forma_pago="03",
                        referencia=f"Transferencia {a.randint(10**5, 10**6 - 1)}")  # fmt: skip
            recibo(dia, fac.proveedor, [fila], a.choice(ctx.jefes))

    # Folios en orden de fecha por serie; las aplicaciones y los reversos toman su folio en su fecha.
    tardios = []
    for ant, v, dia, monto, tipo in aplicaciones:
        g = uuid.UUID(int=a.getrandbits(128), version=4)
        comun = {"grupo": g, "fecha": dia, "contacto": v.cliente, "moneda": "MXN", "en_caja": False, "anticipo": ant,
                 "usuario": ant.usuario, "notas": "Aplicación del anticipo"}  # fmt: skip
        sale = Pago(direccion="cobro", tipo="aplicacion", monto=-monto, **comun)
        entra = Pago(
            direccion="cobro", tipo=tipo, venta=v, documento_texto=f"Pedido {v.folio_pedido}", monto=monto, **comun
        )
        tardios.append({"fecha": dia, "filas": [sale, entra], "direccion": "cobro"})
    for f in reversos:
        dia = min(f.fecha + timedelta(days=a.randint(1, 5)), hoy)
        g = uuid.UUID(int=a.getrandbits(128), version=4)
        rev = Pago(direccion="cobro", tipo="reverso", venta=f.venta, documento_texto=f.documento_texto, monto=-f.monto,
                   revierte=f, grupo=g, fecha=dia, contacto=f.contacto, moneda="MXN", forma_pago=f.forma_pago,
                   usuario=a.choice(ctx.jefes), notas="Se capturó en el pedido equivocado")  # fmt: skip
        tardios.append({"fecha": dia, "filas": [rev], "direccion": "cobro"})
        # El cobro bueno, otra vez, al día siguiente (el saldo queda como antes del error).
        otra = Pago(direccion="cobro", tipo=f.tipo, venta=f.venta, documento_texto=f.documento_texto, monto=f.monto,
                    forma_pago=f.forma_pago, grupo=uuid.UUID(int=a.getrandbits(128), version=4),
                    fecha=min(dia + timedelta(days=1), hoy), contacto=f.contacto, moneda="MXN", usuario=f.usuario)  # fmt: skip
        tardios.append({"fecha": otra.fecha, "filas": [otra], "direccion": "cobro"})

    todos = sorted(recibos + tardios, key=lambda r: r["fecha"])
    numeros = {"cobro": 0, "pago": 0}
    for r in todos:
        numeros[r["direccion"]] += 1
    s_cobro = serie("cobros", "REC-", numeros["cobro"])
    s_pago = serie("pagos_proveedor", "PAG-", numeros["pago"])
    numeros = {"cobro": 0, "pago": 0}
    for r in todos:
        numeros[r["direccion"]] += 1
        s = s_cobro if r["direccion"] == "cobro" else s_pago
        folio = s.formatear(numeros[r["direccion"]], r["fecha"])
        for f in r["filas"]:
            f.folio = folio
    # Primero lo que otros apuntan (anticipos y filas que se revierten), luego lo que apunta a ellos.
    Pago.objects.bulk_create([f for r in recibos for f in r["filas"]], batch_size=5000)
    for r in tardios:
        for f in r["filas"]:
            if f.anticipo is not None:
                f.anticipo_id = f.anticipo.pk
            if f.revierte is not None:
                f.revierte_id = f.revierte.pk
    Pago.objects.bulk_create([f for r in tardios for f in r["filas"]], batch_size=5000)

    for fac in facturas:
        p = pagado_f.get(fac.pk, CERO)
        fac.estado = "pagada" if p >= fac.total else ("pagada_parcial" if p > 0 else "por_pagar")
    FacturaProveedor.objects.bulk_update(facturas, ["estado"], batch_size=5000)

    ct_pago = ContentType.objects.get_for_model(Pago)
    filas = []
    for r in todos:
        for f in r["filas"]:
            cuando = momento(f.fecha, ctx)
            verbo = "Reverso" if f.tipo == "reverso" else ("Cobro" if f.direccion == "cobro" else "Pago")
            filas.append(Registro(content_type=ct_pago, object_id=str(f.pk), objeto_texto=str(f)[:200],
                                  evento=Evento.CREADO, fecha=cuando, usuario=f.usuario, nota=verbo,
                                  datos={"grupo": str(f.grupo)}))  # fmt: skip
            if f.venta_id or f.documento_tipo_id:
                tipo, oid = (ct_venta, f.venta_id) if f.venta_id else (ct_factura, f.documento_id)
                filas.append(Registro(content_type=tipo, object_id=str(oid), objeto_texto=f.documento_texto,
                                      evento=Evento.NOTA, fecha=cuando, usuario=f.usuario,
                                      nota=f"{verbo} {f.folio}: ${f.monto:,.2f} {f.moneda}", datos={"pago": f.pk}))  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)

    con_saldo = [v for v in pedidos if pagado[v.pk] < v.total]
    deudores = list({v.cliente_id for v in con_saldo})
    meses = sorted({f"{r['fecha']:%Y-%m}" for r in todos})
    aplicados = {id(ant) for ant, *_ in aplicaciones}
    return {
        "con_saldo": [{"venta": v.pk, "cliente": v.cliente_id} for v in a.sample(con_saldo, min(1000, len(con_saldo)))],
        "deudores": a.sample(deudores, min(1000, len(deudores))),
        "clientes": list({v.cliente_id for v in a.sample(pedidos, min(2000, len(pedidos)))}),
        "grupos": [str(r["filas"][0].grupo) for r in a.sample(todos, min(1000, len(todos)))],
        "anticipos": [ant.pk for ant, *_ in anticipos if id(ant) not in aplicados][:200],
        "proveedores": list({f.proveedor_id for f in facturas})[:300],
        "ventas": [v.pk for v in a.sample(pedidos, min(1000, len(pedidos)))],
        "meses": meses[-24:],
        "palabras": ["perez", "industrial", "ped-0", "logistica", "gomez"],
        "jefes": [u.username for u in ctx.jefes],
    }
