"""Vistas que escriben: registrar un cobro (con la vista previa del reparto), el recibo con su PDF, revertir, aplicar
un anticipo, los pagos a proveedores y la devolución.

Permisos: «pagos.editar» cobra y aplica anticipos; «pagos.administrar» revierte, devuelve y paga a proveedores (ver
__init__).
La vista previa y el registro usan el mismo cálculo (`servicios.repartir` y `registrar_cobro` comparten el reparto):
lo que se ve es lo que se guarda. Con las cajas de los documentos vacías, el monto va del que vence primero al último.

Toda escritura va por el ejecutor (`acciones.ejecutar("pagos.…")`, ver acciones.py), el mismo camino que usa un
agente. Los montos capturados como texto se leen aquí con `servicios.a_decimal` (la acción recibe Decimal) y un
rechazo de la acción vuelve como el ValidationError que antes daba el servicio: mismos campos y mismos mensajes.
"""

from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import registros_de
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, respuesta_excel
from djangom.organizacion.activa import de_organizacion
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, paginar, quiere_json, responder

from . import recibos, saldos, servicios
from .forms import AplicarForm, CobroForm, DevolucionForm, MotivoForm, PagoProveedorForm, montos_de
from .fuentes import ref_de
from .models import CERO, Direccion, Pago, Tipo
from .vistas import MONEDAS, _consulta_sin, _visibles, exigir_beneficiario, nombre_de, visibles_de


def url_recibo(pago) -> str:
    return reverse("djangom_pagos:recibo", args=[pago.grupo])


def _url_grupo(grupo) -> str:
    return reverse("djangom_pagos:recibo", args=[grupo])


def _ejecutar(request, nombre: str, datos: dict) -> dict:
    """La acción como la ve la pantalla: devuelve el recibo hecho ({"folio", "grupo", "filas"}) y un rechazo vuelve
    como ValidationError por campo (el campo vacío es del formulario), igual que lo lanzaba el servicio."""
    try:
        return acciones.ejecutar(nombre, request.user, datos).valor
    except acciones.ErrorDeAccion as error:
        por_campo: dict[str, list[str]] = {}
        for e in error.errores if isinstance(error, acciones.ReglaDeNegocio) else []:
            por_campo.setdefault(e["campo"] or "__all__", []).append(e["mensaje"])
        raise ValidationError(por_campo or {"__all__": [error.mensaje]}) from error


def _con_monto(documentos) -> list[dict]:
    """[(documento, texto o None)] de la pantalla como lo pide la acción: referencia y Decimal. Junta los errores de
    todos los montos con la llave `documento-<pk>` que usa el servicio."""
    salida, errores = [], {}
    for doc, texto in documentos:
        monto = None
        if texto is not None:
            try:
                monto = servicios.a_decimal(texto, f"documento-{doc.pk}")
            except ValidationError as error:
                errores.update(error.message_dict)
        salida.append({"documento": ref_de(doc), "monto": monto})
    if errores:
        raise ValidationError(errores)
    return salida


# --- Registrar un cobro ------------------------------------------------------------------------------------------


def clientes_con_saldo(usuario) -> list[dict]:
    """Los clientes con algo por cobrar, del que más debe al que menos (la pantalla «Registrar cobro» sin cliente):
    un GROUP BY por cliente y moneda en la base."""
    grupos = saldos.Pendientes(Direccion.COBRO, filtrar=visibles_de(usuario), positivos=True).agrupar(
        "contacto", "moneda"
    )
    contactos = Contacto.objects.in_bulk({g["contacto"] for g in grupos})
    filas = [{"contacto": contactos[g["contacto"]], "moneda": g["moneda"], "saldo": g["saldo"], "n": g["n"]}
             for g in grupos]  # fmt: skip
    return sorted(filas, key=lambda f: (-f["saldo"], f["contacto"].nombre))


def _preparar(request):
    """(contacto, form, pendientes, reparto, errores por documento, recibo hecho) del cobro según la petición."""
    datos = request.POST if request.method == "POST" else request.GET
    contacto = permisos.obtener(request.user, Contacto, pk=id_entero(datos.get("cliente") or "") or 0)
    moneda = datos.get("moneda") if datos.get("moneda") in MONEDAS else "MXN"
    lista = [p for p in saldos.pendientes(Direccion.COBRO, contacto=contacto, moneda=moneda,
                                          filtrar=_visibles(request)) if p.saldo > 0]  # fmt: skip
    if request.method != "POST":
        inicial = {"moneda": moneda}
        venta = id_entero(request.GET.get("venta") or "")
        elegido = next((p for p in lista if p.documento.pk == venta), None)
        if elegido is not None:
            inicial["monto"] = f"{elegido.saldo:.2f}"
            elegido.aplicar = f"{elegido.saldo:.2f}"
        if not lista:
            inicial["anticipo"] = True
        return contacto, CobroForm(initial=inicial), lista, None, {}, None
    form = CobroForm(request.POST)
    for p in lista:
        p.aplicar = (request.POST.get(f"aplicar-{p.documento.pk}") or "").strip()
    reparto, errores, filas = None, {}, None
    if form.is_valid():
        d = form.cleaned_data
        documentos = montos_de(request.POST, lista)
        if documentos is None:
            documentos = [(p.documento, None) for p in lista]
        try:
            if request.POST.get("accion") == "registrar":
                filas = _ejecutar(request, "pagos.registrar_cobro", {
                    "cliente": contacto.pk, "monto": servicios.a_decimal(d["monto"]),
                    "documentos": _con_monto(documentos), "anticipo": d["anticipo"], "forma_pago": d["forma_pago"],
                    "fecha": d["fecha"], "referencia": d["referencia"], "notas": d["notas"], "moneda": d["moneda"],
                    "tipo_cambio": d["tipo_cambio"] or 1, "grupo": d["grupo"],
                })  # fmt: skip
            else:
                reparto = servicios.repartir(
                    contacto, d["monto"], documentos=documentos, anticipo=d["anticipo"], moneda=d["moneda"]
                )
        except ValidationError as error:
            for campo, mensajes in (
                error.message_dict if hasattr(error, "error_dict") else {"": error.messages}
            ).items():
                if campo.startswith("documento-"):
                    errores[int(campo.split("-", 1)[1])] = mensajes
                else:
                    form.add_error(campo if campo in form.fields else None, mensajes)
    return contacto, form, lista, reparto, errores, filas


def _contexto_cobro(request, contacto, form, lista, reparto, errores) -> dict:
    for p in lista:
        p.errores = errores.get(p.documento.pk, [])
    return {
        "contacto": contacto, "form": form, "pendientes": lista, "reparto": reparto, "errores_doc": errores,
        "monedas": MONEDAS, "a_favor": saldos.saldo_sin_documento(contacto, Direccion.COBRO, usuario=request.user),
    }  # fmt: skip


@requiere("pagos.editar")
def cobrar(request):
    datos = request.POST if request.method == "POST" else request.GET
    if not id_entero(datos.get("cliente") or ""):
        return render(
            request, "djangom/pagos/cobrar.html", {"clientes": clientes_con_saldo(request.user), "elegir": True}
        )
    contacto, form, lista, reparto, errores, hecho = _preparar(request)
    if hecho:
        destino = _url_grupo(hecho["grupo"])
        mensaje = f"Se registró el recibo {hecho['folio']}."
        return responder(request, destino, mensaje, datos={"folio": hecho["folio"], "url": destino})
    contexto = _contexto_cobro(request, contacto, form, lista, reparto, errores)
    if request.method == "POST" and (form.errors or errores) and request.POST.get("accion") == "registrar":
        if quiere_json(request):
            datos_error = {"documentos": {str(k): v for k, v in errores.items()}}
            mensaje = (form.non_field_errors() or [m for ms in errores.values() for m in ms] or ["Revisa el cobro."])[0]
            return responder(request, request.path, mensaje, ok=False, form=form, datos=datos_error)
        return render(request, "djangom/pagos/cobrar.html", contexto, status=422)
    return render(request, "djangom/pagos/cobrar.html", contexto)


@require_POST
@requiere("pagos.editar")
def previa(request):
    """El reparto sin guardar, como fragmento HTML (cobro.js lo pinta mientras se escribe) o JSON."""
    contacto, form, lista, reparto, errores, _ = _preparar(request)
    if quiere_json(request):
        if reparto is None:
            errores_form = {k: [str(m) for m in v] for k, v in form.errors.items()}
            return JsonResponse({"ok": False, "errores": errores_form,
                                 "documentos": {str(k): v for k, v in errores.items()}}, status=400)  # fmt: skip
        return JsonResponse({
            "ok": True, "monto": f"{reparto.monto:.2f}", "aplicado": f"{reparto.aplicado:.2f}",
            "anticipo": f"{reparto.anticipo:.2f}",
            "filas": [{"id": f.documento.pk, "documento": f.titulo, "saldo": f"{f.saldo:.2f}", "monto": f"{f.monto:.2f}",
                       "queda": f"{f.queda:.2f}"} for f in reparto.filas],
        })  # fmt: skip
    contexto = _contexto_cobro(request, contacto, form, lista, reparto, errores)
    return render(request, "djangom/pagos/_reparto.html", {**contexto, "es_previa": True})


# --- Recibo ------------------------------------------------------------------------------------------------------


def _recibo(request, grupo) -> list[Pago]:
    filas = saldos.recibo(grupo)
    if not filas:
        raise Http404("Ese recibo no existe.")
    exigir_beneficiario(request.user, filas[0])
    return filas


@require_safe
@requiere("pagos.ver")
def recibo(request, grupo):
    filas = _recibo(request, grupo)
    primera = filas[0]
    puede_administrar = permisos.puede(request.user, "pagos.administrar")
    reversos = list(Pago.objects.filter(revierte__in=filas).select_related("revierte").order_by("pk"))
    revertidas = {r.revierte_id for r in reversos}
    for f in filas:
        f.esta_revertida = f.pk in revertidas
        f.puede_revertirse = puede_administrar and f.tipo != Tipo.REVERSO and not f.esta_revertida
        f.disponible = saldos.disponible_de(f) if f.tipo == Tipo.ANTICIPO else None
    anticipos = [f for f in filas if f.disponible]
    pendientes = []
    if anticipos and permisos.puede(request.user, "pagos.editar"):
        pendientes = [p for p in saldos.pendientes(primera.direccion, contacto=primera.contacto, moneda=primera.moneda,
                                                   filtrar=_visibles(request)) if p.saldo > 0]  # fmt: skip
    registros = registros_de(Pago).filter(object_id__in=[str(f.pk) for f in filas])[:100]
    return render(request, "djangom/pagos/recibo.html", {
        **recibos.contexto_recibo(filas), "reversos": reversos, "anticipos": anticipos, "registros": registros,
        # Un formulario por anticipo: cada uno con su propio grupo (llave de idempotencia) y sus propios id.
        "aplicar": [(a, AplicarForm(pendientes=pendientes, auto_id=f"id_aplicar{a.pk}_%s")) for a in anticipos]
        if pendientes else [], "form_motivo": MotivoForm(),
        "puede_revertir": any(f.puede_revertirse for f in filas),
    })  # fmt: skip


@require_safe
@requiere("pagos.ver")
def recibo_pdf(request, grupo):
    """El PDF en el navegador (?descargar=1 lo baja). ?html=1 da el HTML del PDF, para revisarlo sin WeasyPrint."""
    filas = _recibo(request, grupo)
    if request.GET.get("html"):
        return HttpResponse(recibos.html_recibo(filas))
    try:
        contenido = recibos.pdf_recibo(filas)
    except DependenciaFaltante as error:
        return responder(request, url_recibo(filas[0]), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(
        recibos.nombre_recibo(filas), adjunto=bool(request.GET.get("descargar"))
    )
    return respuesta


def _revertir(request, defecto: str, funcion):
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, defecto, "Escribe el motivo del reverso.", ok=False, form=form)
    try:
        hecho = funcion(form.cleaned_data["motivo"])
    except ValidationError as error:
        return responder(request, defecto, error.messages[0], ok=False)
    destino = _url_grupo(hecho["grupo"])
    return responder(request, destino, f"Se revirtió: reverso {hecho['folio']}.", datos={"url": destino})


@require_POST
@requiere("pagos.administrar")
def revertir_recibo(request, grupo):
    filas = _recibo(request, grupo)
    return _revertir(request, url_recibo(filas[0]),
                     lambda motivo: _ejecutar(request, "pagos.revertir_recibo", {"grupo": grupo, "motivo": motivo}))  # fmt: skip


@require_POST
@requiere("pagos.administrar")
def revertir_fila(request, pk):
    pago = Pago.objects.filter(pk=pk).first()
    if pago is None:
        raise Http404
    _recibo(request, pago.grupo)
    return _revertir(
        request,
        url_recibo(pago),
        lambda motivo: _ejecutar(request, "pagos.revertir", {"id": pago.pk, "motivo": motivo}),
    )


@require_POST
@requiere("pagos.editar")
def aplicar(request, pk):
    anticipo = Pago.objects.filter(pk=pk, tipo=Tipo.ANTICIPO).first()
    if anticipo is None:
        raise Http404
    _recibo(request, anticipo.grupo)
    pendientes = [p for p in saldos.pendientes(anticipo.direccion, contacto=anticipo.contacto, moneda=anticipo.moneda,
                                               filtrar=_visibles(request)) if p.saldo > 0]  # fmt: skip
    form = AplicarForm(request.POST, pendientes=pendientes)
    try:
        filas = servicios.aplicacion_hecha(
            anticipo, request.POST.get("grupo"), request.POST.get("documento"), request.POST.get("monto")
        )
        if filas is None:
            if not form.is_valid():
                return responder(request, url_recibo(anticipo), "Elige el pedido y el monto.", ok=False, form=form)
            documento = form.pendientes[form.cleaned_data["documento"]].documento
            hecho = _ejecutar(request, "pagos.aplicar_anticipo", {
                "id": anticipo.pk, "documento": ref_de(documento),
                "monto": servicios.a_decimal(form.cleaned_data["monto"]), "grupo": form.cleaned_data["grupo"],
            })  # fmt: skip
            folio, destino = hecho["folio"], _url_grupo(hecho["grupo"])
        else:
            folio, destino = filas[0].folio, url_recibo(filas[0])
    except ValidationError as error:
        _al_form(form, error)
        return responder(request, url_recibo(anticipo), error.messages[0], ok=False, form=form)
    return responder(request, destino, f"Se aplicó el anticipo: recibo {folio}.", datos={"url": destino})


# --- Pagos a proveedores -----------------------------------------------------------------------------------------


def pagos_a_proveedores(usuario, proveedor: int | None, periodo):
    """Los pagos a proveedores que el usuario ve, del más nuevo al más viejo: la pantalla y la acción pagos.proveedores.
    Por `permisos.visibles(Pago)`: sin organización activa, `de_organizacion` no acota y la membresía sí."""
    contactos = permisos.visibles(usuario, Contacto)
    qs = (
        de_organizacion(permisos.visibles(usuario, Pago.objects.caja()))
        .filter(direccion=Direccion.PAGO, contacto__in=contactos)
        .select_related("contacto", "revierte").order_by("-fecha", "-pk")
    )  # fmt: skip
    if proveedor:
        qs = qs.filter(contacto_id=proveedor)
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    return qs


@require_safe
@requiere("pagos.ver")
def proveedores(request):
    periodo, aviso = periodo_y_aviso(request.GET, timezone.localdate(), defecto=None)
    proveedor = id_entero(request.GET.get("proveedor") or "")
    contactos = permisos.visibles(request.user, Contacto)
    qs = pagos_a_proveedores(request.user, proveedor, periodo)
    pagina = paginar(request, qs, ajuste("PAGOS_POR_PAGINA", 50))
    totales = {}
    for moneda, monto in qs.order_by().values_list("moneda", "monto"):
        totales[moneda] = totales.get(moneda, CERO) + monto
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "sumas": {m: f"{t:.2f}" for m, t in totales.items()},
            "resultados": [{"folio": p.folio, "fecha": p.fecha.isoformat(), "proveedor": p.contacto.nombre,
                            "tipo": p.tipo, "monto": f"{p.monto:.2f}", "moneda": p.moneda, "url": url_recibo(p)}
                           for p in pagina],
        })  # fmt: skip
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "djangom/pagos/proveedores.html", {
        "pagina": pagina, "pagos": pagina.object_list, "periodo": periodo, "aviso_periodo": aviso,
        "sin_periodo": sin_periodo, "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _consulta_sin(request, {"pagina"}), "totales": sorted(totales.items()),
        "lista_proveedores": contactos.filter(es_proveedor=True).order_by("nombre"), "proveedor": proveedor,
        "puede_pagar": permisos.puede(request.user, "pagos.administrar"), "aqui": "proveedores",
    })  # fmt: skip


# --- Caja ---------------------------------------------------------------------------------------------------------


def movimientos_de_caja(usuario, periodo, persona=None):
    """Lo que movió dinero en el periodo en las organizaciones del usuario, con los contactos que ve y los pagos a personas
    (leer esto ya pide «pagos.administrar»): la pantalla, su Excel y la acción pagos.caja."""
    return permisos.visibles(usuario, saldos.filas_de_caja(periodo.desde, periodo.hasta, persona=persona))


CORTE_PARCIAL = "Corte parcial: solo incluye los contactos que puedes ver."


def corte_parcial(usuario, periodo, persona=None) -> bool:
    """Si el alcance de contactos deja fuera movimientos del periodo: el corte suma solo lo visible y lo dice. Solo se
    pregunta si existen, sin sumarlos: quien no ve un contacto no debe saber sus montos. Supone que `Pago` hereda el
    alcance de su `contacto`: si un CRM registra un alcance propio para `Pago`, este aviso debe revisarse."""
    filas = saldos.filas_de_caja(periodo.desde, periodo.hasta, persona=persona).filter(contacto__isnull=False)
    return filas.exclude(contacto__in=permisos.visibles(usuario, Contacto).values("pk")).exists()


def _caja(request):
    periodo, aviso = periodo_y_aviso(request.GET, timezone.localdate(), defecto="este_mes")
    persona = id_entero(request.GET.get("persona") or "")
    return movimientos_de_caja(request.user, periodo, persona), periodo, aviso, persona


@require_safe
@requiere("pagos.administrar")
def caja(request):
    filas, periodo, aviso, persona = _caja(request)
    pagina = paginar(request, filas, ajuste("PAGOS_POR_PAGINA", 50))
    parcial = corte_parcial(request.user, periodo, persona)
    return render(request, "djangom/pagos/caja.html", {
        "pagina": pagina, "movimientos": pagina.object_list, "cortes": saldos.corte_de_caja(filas), "periodo": periodo,
        "aviso_periodo": aviso, "persona": persona, "consulta": _consulta_sin(request, {"pagina"}), "aqui": "caja",
        "aviso_parcial": CORTE_PARCIAL if parcial else "",
    })  # fmt: skip


@require_safe
@requiere("pagos.administrar")
def caja_excel(request):
    filas, periodo, _, _ = _caja(request)
    cols = [
        Columna("folio", "Folio", ancho=16), Columna("fecha", "Fecha", "fecha"),
        Columna("beneficiario", "Cliente o beneficiario", ancho=34), Columna("tipo", "Tipo", ancho=16),
        Columna("documento", "Documento", ancho=28), Columna("forma", "Forma de pago", ancho=24),
        Columna("referencia", "Referencia", ancho=20), Columna("moneda", "Moneda", ancho=8),
        Columna("entrada", "Entrada", "dinero"), Columna("salida", "Salida", "dinero"),
    ]  # fmt: skip
    datos = [
        {"folio": p.folio, "fecha": p.fecha, "beneficiario": p.beneficiario_nombre, "tipo": p.get_tipo_display(),
         "documento": p.documento_texto, "forma": p.get_forma_pago_display(), "referencia": p.referencia,
         "moneda": p.moneda, "entrada": p.monto if p.direccion == Direccion.COBRO else None,
         "salida": p.monto if p.direccion == Direccion.PAGO else None}
        for p in filas
    ]  # fmt: skip
    tabla = Tabla("Caja", cols, datos, periodo=periodo)
    return respuesta_excel(tabla, "Caja", metadatos=Metadatos(por=nombre_de(request.user)))


@requiere("pagos.administrar")
def proveedor_nuevo(request):
    lista = permisos.visibles(request.user, Contacto).filter(es_proveedor=True, activo=True).order_by("nombre")
    inicial = {"contacto": id_entero(request.GET.get("proveedor") or "")}
    form = PagoProveedorForm(request.POST or None, proveedores=lista, initial=inicial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        # Como en cobrar y aplicar: solo los documentos que el usuario ve (alcance de compras por comprador).
        documentos = [(p.documento, None) for p in saldos.pendientes(
            Direccion.PAGO, contacto=d["contacto"], moneda=d["moneda"], filtrar=_visibles(request)) if p.saldo > 0]  # fmt: skip
        try:
            hecho = _ejecutar(request, "pagos.registrar_pago_a_proveedor", {
                "proveedor": d["contacto"].pk, "monto": servicios.a_decimal(d["monto"]),
                "documentos": _con_monto(documentos), "anticipo": d["anticipo"], "forma_pago": d["forma_pago"],
                "fecha": d["fecha"], "referencia": d["referencia"], "notas": d["notas"], "moneda": d["moneda"],
                "tipo_cambio": d["tipo_cambio"] or 1, "grupo": d["grupo"],
            })  # fmt: skip
        except ValidationError as error:
            for campo, mensajes in (
                error.message_dict if hasattr(error, "error_dict") else {"": error.messages}
            ).items():
                form.add_error(campo if campo in form.fields else None, mensajes)
        else:
            destino = _url_grupo(hecho["grupo"])
            return responder(request, destino, f"Se registró el pago {hecho['folio']}.", datos={"url": destino})
    if request.method == "POST":
        if quiere_json(request):
            return responder(request, request.path, "Revisa el pago.", ok=False, form=form)
        return render(request, "djangom/pagos/proveedor_form.html", {"form": form}, status=422)
    return render(request, "djangom/pagos/proveedor_form.html", {"form": form})


# --- Devolución --------------------------------------------------------------------------------------------------


def _al_form(form, error: ValidationError) -> None:
    for campo, mensajes in (error.message_dict if hasattr(error, "error_dict") else {"": error.messages}).items():
        form.add_error(campo if campo in form.fields else None, mensajes)


@requiere("pagos.administrar")
def devolver(request, pk):
    """Devolver dinero al contacto: de su saldo a favor o de un documento pagado de más. En dos pasos que no necesitan
    JS: «Revisar» muestra lo que se va a registrar y solo «Confirmar devolución» llama a registrar_devolucion, que es
    quien decide si hay de dónde devolver."""
    contacto = permisos.obtener(request.user, Contacto, pk=pk)
    datos = request.POST if request.method == "POST" else request.GET
    defecto = Direccion.PAGO if contacto.es_proveedor and not contacto.es_cliente else Direccion.COBRO
    direccion = datos.get("direccion") if datos.get("direccion") in Direccion.values else defecto
    moneda = datos.get("moneda") if datos.get("moneda") in MONEDAS else "MXN"
    documentos = [p for p in saldos.pendientes(direccion, contacto=contacto, moneda=moneda, filtrar=_visibles(request))
                  if p.saldo < 0]  # fmt: skip
    a_favor = sum((d for _, d in saldos.anticipos_con_disponible(contacto, direccion, moneda, usuario=request.user)), CERO)
    form = DevolucionForm(request.POST or None, a_favor=a_favor, documentos=documentos, moneda=moneda)
    contexto = {"contacto": contacto, "direccion": direccion, "moneda": moneda, "a_favor": a_favor,
                "documentos": documentos, "form": form, "es_cobro": direccion == Direccion.COBRO}  # fmt: skip
    accion = request.POST.get("accion")
    if request.method != "POST" or accion == "corregir":
        return render(request, "djangom/pagos/devolucion.html", contexto)
    if form.is_valid():
        d = form.cleaned_data
        try:
            if accion != "confirmar":
                monto = servicios.a_decimal(d["monto"])
                if monto <= 0:
                    raise ValidationError({"monto": "El monto tiene que ser mayor que cero."})
                elegido = dict(form.fields["origen"].choices)[d["origen"]]
                return render(request, "djangom/pagos/devolucion.html",
                              {**contexto, "confirmar": True, "monto": monto, "elegido": elegido})  # fmt: skip
            documento = form.documento()
            hecho = _ejecutar(request, "pagos.registrar_devolucion", {
                "contacto": contacto.pk, "monto": servicios.a_decimal(d["monto"]), "direccion": direccion,
                "documento": ref_de(documento) if documento is not None else None, "forma_pago": d["forma_pago"],
                "fecha": d["fecha"], "referencia": d["referencia"], "notas": d["notas"], "moneda": moneda,
                "grupo": d["grupo"],
            })  # fmt: skip
        except ValidationError as error:
            _al_form(form, error)
        else:
            destino = _url_grupo(hecho["grupo"])
            return responder(request, destino, f"Se registró la devolución {hecho['folio']}.", datos={"url": destino})
    if quiere_json(request):
        return responder(request, request.path, "Revisa la devolución.", ok=False, form=form)
    return render(request, "djangom/pagos/devolucion.html", contexto, status=422)
