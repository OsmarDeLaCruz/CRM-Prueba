"""Vistas de consulta de pagos: bandeja de cobranza (página, htmx, JSON y Excel), antigüedad de saldos (tabla, gráfica
y Excel) y estado de cuenta de un contacto (pantalla, PDF y Excel). Las de escritura viven en `vistas_cobro`.

Todo con permiso «pagos.ver». Los documentos salen de permisos.visibles (una venta ajena no aparece) y el contacto de
permisos.obtener (ajeno: 404). Ningún filtro de fechas es una ventana móvil: la bandeja filtra la fecha del pedido con
djangom.periodo (mes, rango o atajo de calendario), y la antigüedad y el estado de cuenta piden su fecha de corte y su
periodo.
"""

from datetime import date
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_safe

from djangom import permisos
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, respuesta_excel
from djangom.formato import dinero_compacto
from djangom.graficas import LIENZO_ANGOSTO, LIENZOS_ANCHOS, Fila, adaptable, barras, columnas
from djangom.periodo import CLAVES_PERIODO, periodo_de, periodo_y_aviso
from djangom.permisos import requiere
from djangom.sat import Moneda
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, quiere_json, responder

from . import recibos, saldos
from .fuentes import fuentes
from .models import CERO, Direccion, Pago
from .saldos import NOMBRE_TRAMO, TRAMOS

MONEDAS = [m for m, _ in Moneda.choices[:3]]
VENCIMIENTOS = {"vencidos": "Vencidos", **NOMBRE_TRAMO}


def nombre_de(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


def _consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def _moneda(request) -> str:
    return request.GET.get("moneda") if request.GET.get("moneda") in MONEDAS else "MXN"


def _fecha(texto, defecto: date) -> date:
    try:
        return date.fromisoformat(texto or "")
    except ValueError:
        return defecto


def exigir_beneficiario(usuario, pago) -> None:
    """Http404 si el usuario no debe ver este recibo. Quien lo recibió, siempre. Los demás: cada fila, de una organización suya
    (activa o no: un miembro abre por URL lo de cualquiera de las suyas) y con un contacto que vea. `Contacto` no lleva
    organización, así que verlo no alcanza. Reembolsos y comisiones ajenos no se leen con «pagos.ver»: solo quien responde
    por la caja y quien los recibió."""
    if pago.persona_id is not None and pago.persona_id == usuario.pk:
        return
    recibo = Pago.objects.filter(grupo=pago.grupo)
    if recibo.exclude(pk__in=permisos.visibles(usuario, recibo).values("pk")).exists():
        raise Http404("Ese recibo no existe.")
    if pago.persona_id is not None and not permisos.puede(usuario, "pagos.administrar"):
        raise Http404("Ese recibo no existe.")


def visibles_de(usuario):
    """El `filtrar` de saldos.pendientes que deja solo los documentos que el usuario ve."""
    return lambda fuente, qs: permisos.visibles(usuario, qs)


def _visibles(request):
    return visibles_de(request.user)


# --- Bandeja de cobranza -----------------------------------------------------------------------------------------


def filtrar_bandeja(request):
    """(pendientes, filtros, periodo, aviso) de la bandeja según ?q=, cliente, vendedor, vencimiento, moneda y periodo
    (sobre el día del pedido). Solo saldos por cobrar (positivos)."""
    g = request.GET
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "cliente": id_entero(g.get("cliente") or ""),
        "vendedor": g.get("vendedor") if g.get("vendedor") == "yo" else id_entero(g.get("vendedor") or ""),
        "vencimiento": g.get("vencimiento") if g.get("vencimiento") in VENCIMIENTOS else "",
        "moneda": _moneda(request),
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    return bandeja_de(request.user, f, periodo), f, periodo, aviso


def bandeja_de(usuario, f: dict, periodo) -> saldos.Pendientes:
    """Los pendientes de la bandeja con los filtros `f` de filtrar_bandeja y el `periodo`: la misma consulta para la
    pantalla y para la acción pagos.bandeja. Se cuenta, pagina y suma en la base (saldos.Pendientes)."""

    def acotar(fuente, qs):
        qs = permisos.visibles(usuario, qs)
        if f["cliente"]:
            qs = qs.filter(**{fuente.contacto: f["cliente"]})
        if fuente.vendedor and f["vendedor"]:
            quien = usuario.pk if f["vendedor"] == "yo" else f["vendedor"]
            qs = qs.filter(**{f"{fuente.vendedor}_id": quien})
        if f["q"]:
            qs = buscar(qs, f["q"], list(fuente.busqueda)) if fuente.busqueda else qs.none()
        return qs

    desde, hasta = (periodo.desde, periodo.hasta) if periodo is not None else (None, None)
    return saldos.Pendientes(Direccion.COBRO, moneda=f["moneda"], filtrar=acotar, positivos=True, desde=desde,
                             hasta=hasta, vencimiento=f["vencimiento"])  # fmt: skip


def resumen(lista) -> dict:
    """Saldo por tramo de toda la lista (no solo de la página): un GROUP BY si es saldos.Pendientes."""
    por_tramo = dict.fromkeys(NOMBRE_TRAMO, CERO)
    if isinstance(lista, saldos.Pendientes):
        n = 0
        for g in lista.agrupar("tramo"):
            por_tramo[g["tramo"]] += g["saldo"]
            n += g["n"]
    else:
        for p in lista:
            por_tramo[p.tramo] += p.saldo
        n = len(lista)
    total = sum(por_tramo.values(), CERO)
    return {"total": total, "vencido": total - por_tramo["por_vencer"], "n": n,
            "tramos": [(c, t, por_tramo[c]) for c, t in TRAMOS]}  # fmt: skip


def _json_pendiente(p) -> dict:
    return {
        "id": p.documento.pk, "documento": p.titulo, "cliente": p.contacto.nombre, "moneda": p.moneda,
        "total": f"{p.total:.2f}", "pagado": f"{p.pagado:.2f}", "saldo": f"{p.saldo:.2f}",
        "fecha": p.fecha.isoformat() if p.fecha else None, "vence": p.vence.isoformat() if p.vence else None,
        "dias_vencido": p.dias_vencido, "tramo": p.tramo, "url": p.url,
    }  # fmt: skip


@require_safe
@requiere("pagos.ver")
def bandeja(request):
    lista, filtros, periodo, aviso = filtrar_bandeja(request)
    suma = resumen(lista)
    pagina = paginar(request, lista, ajuste("PAGOS_POR_PAGINA", 50))
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number, "paginas": pagina.paginator.num_pages,
            "moneda": filtros["moneda"], "saldo": f"{suma['total']:.2f}", "vencido": f"{suma['vencido']:.2f}",
            "resultados": [_json_pendiente(p) for p in pagina],
        })  # fmt: skip
    # De las fuentes de cobro y no de Venta: pagos se instala sin djangom.ventas (T2-01).
    de_vendedores = Q()
    for fuente in fuentes(Direccion.COBRO):
        if fuente.vendedor:
            de_vendedores |= Q(pk__in=permisos.visibles(request.user, fuente.modelo).values(fuente.vendedor))
    usuarios = get_user_model().objects
    vendedores = usuarios.filter(de_vendedores) if de_vendedores else usuarios.none()
    cliente = None
    if filtros["cliente"]:
        cliente = permisos.visibles(request.user, Contacto).filter(pk=filtros["cliente"]).first()
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    contexto = {
        "pagina": pagina,
        "pendientes": pagina.object_list,
        "filtros": filtros,
        "resumen": suma,
        "vencimientos": VENCIMIENTOS,
        "monedas": MONEDAS,
        "periodo": periodo,
        "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _consulta_sin(request, {"pagina"}),
        "sin_cliente": _consulta_sin(request, {"cliente", "pagina"}),
        "hay_filtros": any(v for k, v in filtros.items() if k != "moneda") or periodo is not None,
        "cliente_filtrado": cliente,
        "vendedores": vendedores.order_by("first_name", "username"),
        "puede_cobrar": permisos.puede(request.user, "pagos.editar"),
        "aqui": "bandeja",
    }
    plantilla = (
        "djangom/pagos/_bandeja.html" if request.headers.get("HX-Request") == "true" else "djangom/pagos/bandeja.html"
    )
    return render(request, plantilla, contexto)


@require_safe
@requiere("pagos.ver")
def exportar_bandeja(request):
    pendientes, filtros, periodo, _ = filtrar_bandeja(request)
    lista = list(pendientes)
    cols = [
        Columna("documento", "Documento", ancho=22), Columna("cliente", "Cliente", ancho=32),
        Columna("fecha", "Pedido", "fecha"), Columna("vence", "Vence", "fecha"),
        Columna("dias", "Días vencido", "entero"), Columna("tramo", "Antigüedad", ancho=16),
        Columna("total", "Total", "dinero"), Columna("pagado", "Pagado", "dinero"), Columna("saldo", "Saldo", "dinero"),
    ]  # fmt: skip
    filas = [{"documento": p.titulo, "cliente": p.contacto.nombre, "fecha": p.fecha, "vence": p.vence,
              "dias": max(p.dias_vencido, 0), "tramo": p.tramo_texto, "total": p.total, "pagado": p.pagado,
              "saldo": p.saldo} for p in lista]  # fmt: skip
    totales = {"documento": "Total", "total": sum((p.total for p in lista), CERO),
               "pagado": sum((p.pagado for p in lista), CERO), "saldo": sum((p.saldo for p in lista), CERO)}  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Vencimiento", VENCIMIENTOS.get(filtros["vencimiento"], "")),
                ("Moneda", filtros["moneda"])]  # fmt: skip
    metadatos = Metadatos(por=nombre_de(request.user), filtros=[(k, v) for k, v in elegidos if v])
    tabla = Tabla(f"Cobranza {filtros['moneda']}", cols, filas, periodo=periodo, totales=totales)
    return respuesta_excel(tabla, "Cobranza", metadatos=metadatos)


# --- Antigüedad de saldos ----------------------------------------------------------------------------------------


def _antiguedad(request, paginada: bool = False):
    hoy = timezone.localdate()
    corte = min(_fecha(request.GET.get("corte"), hoy), hoy)
    direccion = Direccion.PAGO if request.GET.get("direccion") == Direccion.PAGO else Direccion.COBRO
    moneda = _moneda(request)
    return saldos.antiguedad(corte, direccion, moneda=moneda, filtrar=_visibles(request), paginada=paginada)


def grafica_antiguedad(a):
    datos = [(texto, float(total)) for _, texto, total in a.tramos]
    if not a.total:
        return ""
    titulo = "Saldos por antigüedad"
    # En el lienzo del teléfono las columnas solo cabían con una etiqueta de cada dos y sin cifras: no se sabía qué
    # tramo era cada barra. Ahí van en rieles, con su tramo arriba y su monto a la derecha.
    rieles = [Fila(texto, total, dinero_compacto(total)) for texto, total in datos]
    return adaptable("anchos", [
        (w, barras(rieles, titulo=titulo, ancho=w) if w == LIENZO_ANGOSTO else columnas(datos, dinero_compacto, titulo=titulo, ancho=w))
        for w in LIENZOS_ANCHOS
    ])  # fmt: skip


# Un pk que no aparece en el resto de la ruta: se reemplaza por el de cada contacto.
_PK_LIGA = "987654321"


@require_safe
@requiere("pagos.ver")
def antiguedad(request):
    # El JSON sigue trayendo a todos los contactos (su contrato); la pantalla, una página: con los 3,451 contactos eran
    # 236 ms y 2.4 MB, paginada 52 ms y 49 KB (banco de carga, 2026-10-31). Los totales y la gráfica son de todos.
    es_json = quiere_json(request)
    a = _antiguedad(request, paginada=not es_json)
    if es_json:
        return JsonResponse({
            "ok": True, "corte": a.corte.isoformat(), "moneda": a.moneda, "direccion": a.direccion,
            "tramos": {c: f"{t:.2f}" for c, _, t in a.tramos}, "total": f"{a.total:.2f}",
            "contactos": [{"id": f.contacto.pk, "nombre": f.contacto.nombre, "total": f"{f.total:.2f}",
                           "tramos": {c: f"{f.por_tramo[c]:.2f}" for c, _ in TRAMOS}} for f in a.filas],
        })  # fmt: skip
    # Cada celda con su título: en el teléfono la fila es tarjeta y cada cifra lleva su tramo (data-etiqueta).
    # La liga al estado de cuenta se arma una vez y se rellena por fila: un {% url %} por contacto eran 50 de los 370 ms
    # con 3,400 contactos (banco de carga, 2026-10-31).
    liga = reverse("djangom_pagos:cuenta", args=[_PK_LIGA])
    pagina = paginar(request, a.filas, ajuste("PAGOS_POR_PAGINA", 50))
    filas = [
        {
            "fila": f,
            "url": liga.replace(_PK_LIGA, str(f.contacto.pk)),
            "celdas": [(t, f.por_tramo[c]) for c, t in TRAMOS],
        }
        for f in pagina
    ]
    return render(request, "djangom/pagos/antiguedad.html", {
        "a": a, "filas": filas, "pagina": pagina, "grafica": grafica_antiguedad(a), "monedas": MONEDAS,
        "hoy": timezone.localdate(), "consulta": _consulta_sin(request, {"pagina"}), "aqui": "antiguedad",
        "titulos": TRAMOS,
    })  # fmt: skip


@require_safe
@requiere("pagos.ver")
def exportar_antiguedad(request):
    a = _antiguedad(request)
    cols = [Columna("contacto", "Contacto", ancho=34)] + [Columna(c, t, "dinero") for c, t in TRAMOS]
    cols.append(Columna("total", "Total", "dinero"))
    filas = [{"contacto": f.contacto.nombre, **f.por_tramo, "total": f.total} for f in a.filas]
    totales = {"contacto": "Total", **a.totales, "total": a.total}
    lado = "por cobrar" if a.direccion == Direccion.COBRO else "por pagar"
    tabla = Tabla(f"Antigüedad de saldos {lado}", cols, filas, subtitulo=f"Al {a.corte:%d/%m/%Y}", totales=totales)
    metadatos = Metadatos(por=nombre_de(request.user), filtros=[("Corte", f"{a.corte:%d/%m/%Y}"), ("Moneda", a.moneda)])
    return respuesta_excel(tabla, "Antigüedad de saldos", fecha=a.corte, metadatos=metadatos)


# --- Estado de cuenta --------------------------------------------------------------------------------------------


def _estado(request, pk):
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    defecto = Direccion.PAGO if contacto.es_proveedor and not contacto.es_cliente else Direccion.COBRO
    direccion = request.GET.get("direccion") if request.GET.get("direccion") in Direccion.values else defecto
    periodo = periodo_de(request.GET, timezone.localdate(), defecto="este_mes")
    return saldos.estado_de_cuenta(contacto, periodo, direccion, _moneda(request), usuario=request.user), periodo


@require_safe
@requiere("pagos.ver")
def cuenta(request, pk):
    estado, periodo = _estado(request, pk)
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "contacto": estado.contacto.nombre, "moneda": estado.moneda,
            "desde": estado.desde.isoformat(), "hasta": estado.hasta.isoformat(),
            "saldo_inicial": f"{estado.saldo_inicial:.2f}", "saldo_final": f"{estado.saldo_final:.2f}",
            "movimientos": [{"fecha": m.fecha.isoformat(), "concepto": m.concepto, "documento": m.documento,
                             "cargo": f"{m.cargo:.2f}", "abono": f"{m.abono:.2f}", "saldo": f"{m.saldo:.2f}"}
                            for m in estado.movimientos],
        })  # fmt: skip
    return render(request, "djangom/pagos/cuenta.html", {
        "e": estado, "periodo": periodo, "monedas": MONEDAS, "consulta": request.GET.urlencode(),
        "saldo_hoy": saldos.saldo_de_contacto(estado.contacto, estado.direccion, estado.moneda, usuario=request.user),
        "puede_cobrar": permisos.puede(request.user, "pagos.editar") and estado.direccion == Direccion.COBRO,
        "puede_devolver": permisos.puede(request.user, "pagos.administrar"), "es_cobro": estado.direccion == Direccion.COBRO,
    })  # fmt: skip


@require_safe
@requiere("pagos.ver")
def cuenta_excel(request, pk):
    estado, periodo = _estado(request, pk)
    metadatos = recibos.metadatos_cuenta(estado, nombre_de(request.user))
    return respuesta_excel(recibos.tabla_cuenta(estado, periodo), recibos.nombre_cuenta(estado), metadatos=metadatos)


@require_safe
@requiere("pagos.ver")
def cuenta_pdf(request, pk):
    """El PDF en el navegador (?descargar=1 lo baja). ?html=1 da el HTML del PDF, para revisarlo sin WeasyPrint."""
    estado, periodo = _estado(request, pk)
    if request.GET.get("html"):
        return HttpResponse(recibos.html_cuenta(estado, periodo))
    try:
        contenido = recibos.pdf_cuenta(estado, periodo)
    except DependenciaFaltante as error:
        return responder(request, reverse("djangom_pagos:cuenta", args=[pk]), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    nombre = f"{recibos.nombre_cuenta(estado)} {estado.desde:%Y-%m-%d} a {estado.hasta:%Y-%m-%d}.pdf"
    respuesta["Content-Disposition"] = disposicion(nombre, adjunto=bool(request.GET.get("descargar")))
    return respuesta
