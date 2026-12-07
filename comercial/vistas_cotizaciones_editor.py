"""Editor de cotizaciones (alta y edición del borrador en una pantalla), su recálculo en el servidor, la búsqueda de
productos con el precio en la moneda de la cotización y el acoplamiento de una partida.

La captura reutiliza djangom/documentos/captura.js: agrega, quita y mueve renglones, autocompleta productos y manda
el formulario a `calcular`, que responde importes y totales ya formateados (djangom.impuestos; el navegador no suma).

Autoguardado (comercial/autoguardado.js): cada minuto manda este mismo formulario con `autoguardado=1`. Se guarda con
las mismas reglas que el botón; la respuesta es JSON y trae lo que la pantalla necesita para seguir sin recargar.
"""

import json
from decimal import ROUND_HALF_UP, Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import json_script
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.documentos.forms import repartir
from djangom.documentos.vistas import totales as totales_html
from djangom.embudo.models import Oportunidad
from djangom.formato import dinero, numero_campo
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, responder

from almacen.models import Marca
from catalogos.vistas_clientes import form_rapido_para
from catalogos.vistas_solicitudes import puede_pedir as puede_pedir_producto
from nucleo.empresa import empresa_por_defecto
from nucleo.models import Parametros, TerminosCondiciones
from nucleo.montos import tipo_cambio_de
from nucleo.roles import puede_accion

from . import entregas, ficha_tecnica, servicios
from .ficha_tecnica import FichaTecnicaForm
from .forms_cotizaciones import (
    PREFIJO_COMPONENTES,
    ComponentesFormSet,
    CotizacionForm,
    PaqueteForm,
    filas_capturadas,
    filas_de,
    partidas_formset,
    tasa_inicial,
)
from .models import (
    Cotizacion,
    EstadoCotizacion,
    EstadoLevantamiento,
    Levantamiento,
    PaqueteComponentes,
    PartidaCotizacion,
)
from .vistas_cotizaciones import obtener, puede_cotizar, solo_propias, url_detalle, visibles

PLANTILLA = "comercial/cotizaciones/editor.html"
CENTAVO = Decimal("0.01")


def _clientes():
    return Contacto.objects.filter(activo=True, es_cliente=True).order_by("nombre")


def _levantamientos(usuario):
    qs = Levantamiento.objects.all()
    return qs.filter(vendedor=usuario) if solo_propias(usuario) else qs


def _form(request, data=None, initial=None, cot=None):
    form = CotizacionForm(data, initial=initial, clientes=_clientes(), levantamientos=_levantamientos(request.user),
                          vendedor_actual=cot.venta.vendedor_id if cot else None)  # fmt: skip
    if cot is not None:
        form.fields["razon_social"].disabled = True
    if solo_propias(request.user):
        form.fields["vendedor"].disabled = True
    return form


def _levantamiento_pendiente(usuario, cliente):
    """El levantamiento más reciente del cliente que está listo para cotizar y aún no tiene cotización."""
    return (_levantamientos(usuario).filter(cliente=cliente, estado=EstadoLevantamiento.LISTO, cotizaciones__isnull=True)
            .select_related("persona").order_by("-fecha", "-pk").first())


def _persona_de(op):
    """La persona de la oportunidad; el alta del CRM no la pide, así que sin ella vale la principal o la única del
    cliente. Con varias y ninguna principal no se adivina: la elige el vendedor."""
    if op.persona_id:
        return op.persona
    personas = list(op.contacto.personas.all()[:2])
    return personas[0] if personas and (personas[0].principal or len(personas) == 1) else None


def _resumen_de(lv) -> str:
    """Lo que la cotización hereda del levantamiento como nota interna: de dónde viene y los datos de la aplicación."""
    partes = [f"Aplicación: {lv.aplicacion}" if lv.aplicacion else "", f"Fluido: {lv.fluido}" if lv.fluido else "",
              f"Planta: {lv.planta}" if lv.planta else "",
              f"Flujo: {numero_campo(lv.flujo_valor, 2)} {lv.flujo_unidad}".strip() if lv.flujo_valor is not None else ""]
    detalle = ". ".join(p for p in partes if p)
    return f"Levantamiento {lv.folio}" + (f": {detalle}." if detalle else ".")


def _partida_de_levantamiento(lv) -> dict:
    """La primera partida de una cotización que nace de un levantamiento: un equipo (su precio sale del acoplamiento)
    con la aplicación como descripción; sus datos de fluido y operación se precargan solos desde el levantamiento."""
    descripcion = f"Equipo de bombeo para {lv.aplicacion}" if lv.aplicacion else f"Equipo de bombeo ({lv.folio})"
    return {"descripcion": descripcion, "cantidad": 1, "tipo": "equipo", "ORDER": 1}


def _inicial_nueva(request) -> dict:
    parametros = Parametros.actuales()
    razon = empresa_por_defecto(request)
    inicial = {
        "fecha": timezone.localdate(), "vendedor": request.user.pk, "razon_social": razon,
        "vigencia_dias": parametros.vigencia_cotizacion_dias, "moneda": parametros.moneda or "MXN",
        "lugar_entrega": "LAB, Guadalajara", "aplica_iva": True, "tasa_iva": tasa_inicial(parametros.iva_tasa),
    }  # fmt: skip
    cliente = None
    if lv := _levantamientos(request.user).filter(pk=id_entero(request.GET.get("levantamiento") or "")).first():
        inicial.update(levantamiento=lv.pk, razon_social=lv.razon_social, persona=lv.persona_id,
                       notas_internas=_resumen_de(lv))
        if lv.persona_id:
            inicial["atencion_a"] = lv.persona.nombre
        if lv.vendedor_id and not solo_propias(request.user):
            inicial["vendedor"] = lv.vendedor_id
        cliente = lv.cliente
    if op := Oportunidad.objects.filter(pk=id_entero(request.GET.get("oportunidad") or "")).first():
        inicial["oportunidad"] = op.pk
        cliente = cliente or op.contacto
        ficha = getattr(op, "ficha", None)
        if ficha is not None:
            inicial["razon_social"] = ficha.razon_social
    cliente_id = id_entero(request.GET.get("cliente") or "")
    if cliente_id:
        cliente = _clientes().filter(pk=cliente_id).first() or cliente
    if cliente is not None:
        if op and cliente.pk == op.contacto_id and not inicial.get("persona") and (persona := _persona_de(op)):
            inicial.update(persona=persona.pk, atencion_a=persona.nombre)
        inicial["cliente"] = cliente.pk
        ficha = getattr(cliente, "ficha_cliente", None)
        if ficha is not None:
            inicial.update(moneda=ficha.moneda, condiciones_pago=ficha.condiciones_pago)
        if not inicial.get("levantamiento") and (lv := _levantamiento_pendiente(request.user, cliente)):
            # Sin elegir uno, el más reciente de este cliente que ya está listo y sin cotización: sus datos técnicos
            # llegan solos a la ficha de cada equipo (ficha_tecnica.de_levantamiento).
            inicial.update(levantamiento=lv.pk)
            if not inicial.get("persona") and lv.persona_id:
                inicial.update(persona=lv.persona_id, atencion_a=lv.persona.nombre)
    inicial["tipo_cambio"] = tipo_cambio_de(inicial["moneda"])
    machote = TerminosCondiciones.de(inicial["razon_social"])
    if machote is not None:
        inicial.update(terminos=machote.pk, terminos_texto=machote.texto)
    return inicial


def _inicial_de(cot) -> tuple[dict, list[dict]]:
    v = cot.venta
    inicial = {
        "cliente": v.cliente_id, "persona": cot.persona_id, "atencion_a": cot.atencion_a, "vendedor": v.vendedor_id,
        "razon_social": cot.razon_social_id, "fecha": v.fecha, "vigencia_dias": cot.vigencia_dias,
        "moneda": v.moneda, "tipo_cambio": v.tipo_cambio, "descuento_porcentaje": cot.descuento_porcentaje or None,
        "aplica_iva": cot.aplica_iva, "tasa_iva": tasa_inicial(cot.tasa_iva),
        "condiciones_pago": cot.condiciones_pago, "tiempo_entrega": cot.tiempo_entrega,
        "lugar_entrega": cot.lugar_entrega, "oc_cliente": cot.oc_cliente, "etiquetas": ", ".join(cot.etiquetas),
        "terminos": cot.terminos_id, "terminos_texto": cot.terminos_texto, "notas": v.notas,
        "notas_internas": v.notas_internas, "levantamiento": cot.levantamiento_id,
    }  # fmt: skip
    renglones = []
    for i, p in enumerate(v.partidas.select_related("producto", "coebsa"), start=1):
        ext = getattr(p, "coebsa", None)
        renglones.append({
            "id": p.pk, "producto": p.producto_id, "buscar": f"{p.codigo} · {p.producto.nombre}" if p.producto_id else "",
            "descripcion": p.descripcion, "cantidad": p.cantidad.normalize(), "precio_unitario": p.precio_unitario,
            "precio_auto": p.precio_unitario if ext and ext.precio_automatico else "",
            "margen_porcentaje": ext.margen_porcentaje if ext else None, "ORDER": i, "tipo": ext.tipo if ext else "", "marca": ext.marca if ext else "",
            "familia": ext.familia if ext else "", "unidad": ext.unidad if ext else "",
            "tiempo_entrega": ext.tiempo_entrega if ext else "", "notas_internas": ext.notas_internas if ext else "",
            "automatica": ext.entrega_automatica if ext else False,
        })  # fmt: skip
    return inicial, renglones


def _con_entrega_al_dia(cot, renglones, ve_existencia) -> list[dict]:
    """El tiempo de entrega calculado al abrir: la existencia pudo moverse desde que se guardó. A quien no ve existencias
    se le deja vacío, porque el texto dice cuántas hay; el servidor lo vuelve a calcular al guardar."""
    lineas = [(p.producto, p.cantidad) for p in cot.venta.partidas.select_related("producto")]
    for renglon, plazo in zip(renglones, entregas.plazos(lineas, cot.razon_social), strict=True):
        if renglon.pop("automatica") or not renglon["tiempo_entrega"]:
            texto = plazo.entrega if ve_existencia else ""
            renglon.update(tiempo_entrega=texto, entrega_auto=texto)
    return renglones


def _con_margen_guardado(filas, cot) -> None:
    """Quien no ve costos no recibe el margen (con el precio deja sacar el costo), así que tampoco lo manda: cada
    partida conserva el que tenía y una nueva toma el de su producto."""
    guardados = {}
    if cot is not None:
        for p in cot.venta.partidas.select_related("coebsa"):
            ext = getattr(p, "coebsa", None)
            guardados[p.pk] = ext.margen_porcentaje if ext else None
    for form, partida in filas:
        partida["margen_porcentaje"] = guardados.get(form.cleaned_data.get("id"))


def _componentes_de(cot):
    if cot is None:
        return None
    guardados = {p.pk: [{k: getattr(c, k) for k in servicios.CAMPOS_COMPONENTE} for c in p.componentes.all()]
                 for p in cot.venta.partidas.prefetch_related("componentes")}  # fmt: skip
    return lambda pk: guardados.get(pk, [])


def _fichas_de(cot):
    """(observaciones, datos técnicos) guardados de cada partida: el editor las vuelve a crear en cada guardado y la
    pantalla de acoplamiento es la única que las captura."""
    if cot is None:
        return None
    guardadas = {e.partida_id: (e.observaciones, e.datos_tecnicos)
                 for e in PartidaCotizacion.objects.filter(partida__venta=cot.venta)}  # fmt: skip
    return lambda pk: guardadas.get(pk, ("", {}))


def _imagenes_de(cot):
    if cot is None:
        return None
    guardadas = {p.pk: p.imagen.name for p in PartidaCotizacion.objects.filter(partida__venta=cot.venta)
                 if p.imagen}  # fmt: skip
    return lambda pk: guardadas.get(pk, "")


def _fotos(cot) -> dict:
    """{id de partida: url de su foto} para la vista previa del renglón."""
    if cot is None:
        return {}
    return {p.pk: p.imagen.url for p in PartidaCotizacion.objects.filter(partida__venta=cot.venta) if p.imagen}


def _ve_existencia(usuario) -> bool:
    return puede_accion(usuario, "inventario", "ver")


def _costo_y_margen(piezas, p, moneda, tipo_cambio) -> dict:
    """Para la tablita de margen del renglón: el costo por unidad (la suma del acoplamiento o, sin él, el que la partida
    copió de su producto) en la moneda de la cotización, y el margen (%) que le toca por defecto."""
    tc = tipo_cambio or tipo_cambio_de(moneda)
    costo = servicios.costo_de_piezas(piezas, moneda, tc) if piezas else None
    if not piezas and p is not None and getattr(p, "costo_unitario", None):
        costo = servicios._convertir_moneda(p.costo_unitario, "MXN", moneda, tc)
    margen = servicios.margen_por_defecto(getattr(p, "producto", None), piezas)
    return {"costo_base": "" if costo is None else str(costo.quantize(CENTAVO, rounding=ROUND_HALF_UP)),
            "margen_sug": "" if margen is None else numero_campo(margen, 2)}


def _acoplamiento_de(piezas, p, moneda, tipo_cambio, ver_costos) -> dict:
    """Lo que el renglón dice de su acoplamiento: cuántas piezas lleva y, a quien ve costos, lo que suman por unidad
    y si el precio de la partida queda por debajo de eso. Todo interno: nada de esto se imprime."""
    resumen = {"acople_n": len(piezas), "acople_costo": "", "acople_aviso": "", "costo_base": "", "margen_sug": ""}
    if ver_costos:
        resumen.update(_costo_y_margen(piezas, p, moneda, tipo_cambio))
    if not piezas:
        return resumen
    costo = servicios.costo_de_piezas(piezas, moneda, tipo_cambio or tipo_cambio_de(moneda))
    if costo is None:
        if ver_costos:
            resumen["acople_aviso"] = "Falta el tipo de cambio para sumar el acoplamiento."
        return resumen
    if ver_costos:
        resumen["acople_costo"] = dinero(costo, moneda)
    precio = getattr(p, "precio_unitario", None)
    if precio is not None and precio < costo.quantize(CENTAVO, rounding=ROUND_HALF_UP):
        # Quien no ve costos se entera de que el precio no alcanza, sin las cifras.
        resumen["acople_aviso"] = (
            f"El precio ({dinero(precio, moneda)}) queda por debajo del costo de sus componentes ({dinero(costo, moneda)})."
            if ver_costos else "El precio queda por debajo del costo de sus componentes: revísalo antes de enviar.")
    return resumen


def _renglon(p, moneda, plazo, ve_existencia, errores=(), acoplamiento=None) -> dict:
    """Lo que el renglón pinta del servidor; lo de existencias, solo a quien tiene permiso de verlas."""
    plazo = plazo if ve_existencia and plazo else entregas.Plazo()
    return {
        "importe": dinero(p.importe, moneda) if p is not None else "—",
        "sugerido": numero_campo(p.precio_unitario, 2) if p is not None else "",
        "unidad": p.unidad_texto if p is not None else "",
        "errores": list(errores),
        "existencia": plazo.existencia, "aviso": plazo.aviso, "entrega": plazo.entrega,
        **({"costo_base": "", "margen_sug": ""} | (acoplamiento or {"acople_n": 0, "acople_costo": "", "acople_aviso": ""})),
    }  # fmt: skip


def _previa_guardada(cot, formset, ve_existencia, ver_costos=False) -> dict:
    """La vista previa al abrir «Editar», sin formulario enviado que validar: de lo guardado, con el mismo cálculo."""
    v = cot.venta
    partidas = servicios._partidas_de(v)
    plazos = entregas.plazos([(p["producto"], p["cantidad"]) for p in partidas], cot.razon_social)
    try:
        venta, preparadas, documento = servicios.vista_previa(
            moneda=v.moneda, fecha=v.fecha, partidas=partidas, descuento_porcentaje=cot.descuento_porcentaje,
            aplica_iva=cot.aplica_iva, tasa_iva=cot.tasa_iva, tipo_cambio=v.tipo_cambio,
        )  # fmt: skip
    except ValidationError as error:
        vacio = servicios.Venta(moneda=v.moneda)
        return {"renglones": {}, "totales": totales_html(vacio, None, error.messages[0]), "error": error.messages[0]}
    renglones = {
        f.prefix: _renglon(p, v.moneda, plazo, ve_existencia,
                           acoplamiento=_acoplamiento_de(c["componentes"], p, v.moneda, v.tipo_cambio, ver_costos))
        for f, p, plazo, c in zip(formset.forms, preparadas, plazos, partidas, strict=True)
    }  # fmt: skip
    return {"renglones": renglones, "totales": totales_html(venta, documento, ""), "error": ""}


def previa(form, formset, cot=None, *, ve_existencia=False, ver_costos=False) -> dict:
    """{"renglones": {prefijo: {importe, sugerido, unidad, errores, existencia, aviso, entrega, acople_n, acople_costo,
    acople_aviso}}, "totales": html, "error": texto}. El acoplamiento y su costo son los guardados de cada partida."""
    form.is_valid()
    formset.is_valid()
    filas = filas_de(formset, _componentes_de(cot))
    piezas = {id(f): p.get("componentes", []) for f, p in filas}
    d = getattr(form, "cleaned_data", {})
    moneda = d.get("moneda") or "MXN"
    # Con la cotización guardada la razón es fija (su <select> va deshabilitado y no viaja en el formulario).
    razon = cot.razon_social if cot is not None else d.get("razon_social")
    lineas = [(p["producto"], p["cantidad"]) for _, p in filas]
    plazos = {id(f): plazo for (f, _), plazo in zip(filas, entregas.plazos(lineas, razon), strict=True)}
    error_general, preparadas, venta, documento = "", [], None, None
    # Con la tasa inválida no se inventa una (16 %): los totales quedan sin calcular y el error a la vista.
    rondas = 0 if "tasa_iva" in form.errors else 2
    if not rondas:
        error_general = str(form.errors["tasa_iva"][0])
    for _ in range(rondas):
        try:
            venta, preparadas, documento = servicios.vista_previa(
                moneda=moneda, fecha=d.get("fecha"), partidas=[p for _, p in filas],
                descuento_porcentaje=d.get("descuento_porcentaje") or Decimal("0"),
                aplica_iva=d.get("aplica_iva", False), tasa_iva=d.get("tasa_iva") or Decimal("16"),
                tipo_cambio=d.get("tipo_cambio"),
            )  # fmt: skip
            break
        except ValidationError as error:
            if not hasattr(error, "error_dict"):
                error_general, filas = error.messages[0], []
                continue
            repartir(error, form, filas)
            filas = [(f, p) for f, p in filas if not f.errors]
    por_form = {id(f): p for (f, _), p in zip(filas, preparadas, strict=False)}
    tipo_cambio = d.get("tipo_cambio")
    renglones = {
        f.prefix: _renglon(por_form.get(id(f)), moneda, plazos.get(id(f)), ve_existencia,
                           [str(e) for lista in f.errors.values() for e in lista],
                           _acoplamiento_de(piezas.get(id(f), []), por_form.get(id(f)), moneda, tipo_cambio, ver_costos))
        for f in formset.forms
    }  # fmt: skip
    if venta is None:
        venta = servicios.Venta(moneda=moneda)
    return {"renglones": renglones, "totales": totales_html(venta, documento, error_general), "error": error_general}


def _pagina(request, form, formset, cot=None, *, status=200):
    ve_existencia = _ve_existencia(request.user)
    ver_costos = puede_accion(request.user, "costos", "ver")
    if cot is not None and not form.is_bound:
        vista = _previa_guardada(cot, formset, ve_existencia, ver_costos)
    elif form.is_bound or formset.initial:
        vista = previa(form, formset, cot, ve_existencia=ve_existencia, ver_costos=ver_costos)
    else:
        vista = {"renglones": {}, "totales": "", "error": ""}
    fotos = _fotos(cot)
    de_producto = _fotos_de_productos(formset)
    contexto = {
        "cot": cot, "form": form, "formset": formset,
        "filas": [(f, {**vista["renglones"].get(f.prefix, {}), "foto": fotos.get(id_entero(str(f["id"].value() or ""))),
                       "foto_producto": de_producto.get(f.prefix, "")})
                  for f in formset.forms],
        "previa": vista, "ver_costos": ver_costos,
        "titulo": f"Editar cotización {cot.folio}" if cot else "Nueva cotización",
        "url_calcular": reverse("comercial:cotizacion_calcular"),
        "url_buscar": reverse("comercial:cotizacion_productos"),
        "url_producto": reverse("comercial:cotizacion_producto_acoplamiento", args=[0]),
        "marcas": Marca.objects.order_by("nombre").values_list("nombre", flat=True),
        # El tipo de cambio de los parámetros por moneda: al cambiar de moneda, el editor lo llena y convierte precios.
        "tipos_cambio": json.dumps({m: str(tipo_cambio_de(m)) for m in ("USD", "EUR")}),
        "personas": form.personas(), "levantamientos": form.opciones_levantamiento(),
        "machotes": form.fields["terminos"].queryset,
        "form_rapido": form_rapido_para(request.user),
        "url_solicitar_producto": reverse("catalogos:producto_solicitar") if puede_pedir_producto(request.user) else "",
    }  # fmt: skip
    return render(request, PLANTILLA, contexto, status=status)


def _guardar(request, cot=None):
    form = _form(request, request.POST, cot=cot, initial=_inicial_de(cot)[0] if cot else None)
    formset = partidas_formset(request.POST, request.FILES)
    validos = form.is_valid() & formset.is_valid()
    filas = filas_de(formset, _componentes_de(cot), _imagenes_de(cot), _fichas_de(cot)) if formset.is_valid() else []
    if not puede_accion(request.user, "costos", "ver"):
        _con_margen_guardado(filas, cot)
    if validos and not any(f.errors for f, _ in filas) and not any(f.errors for f in formset.forms):
        if not filas:
            form.add_error(None, "Agrega al menos una partida.")
        else:
            datos = form.datos()
            if form.fields["vendedor"].disabled:
                datos["vendedor"] = cot.venta.vendedor if cot else request.user
            # Lo que nadie ha guardado a propósito no abre oportunidad en el embudo: la abre el primer «Guardar».
            sin_oprimir_guardar = _es_autoguardado(request) or _es_salida(request)
            try:
                guardada = servicios.guardar_cotizacion(cot, request.user, partidas=[p for _, p in filas],
                                                        datos=datos, razon_social=form.cleaned_data["razon_social"],
                                                        oportunidad=form.cleaned_data.get("oportunidad"),
                                                        abrir_oportunidad=not sin_oprimir_guardar)  # fmt: skip
            except ValidationError as error:
                repartir(error, form, filas)
            else:
                mensaje = f"Se guardó la cotización {guardada.folio}." if cot is None else "Se guardaron los cambios."
                op_id = form.cleaned_data.get("oportunidad")
                if cot is None and op_id and guardada.oportunidad_id != op_id:
                    messages.warning(request, "La cotización se guardó, pero no se pudo ligar a la oportunidad.")
                datos = {"id": guardada.pk}
                if not sin_oprimir_guardar:
                    _avisar_sin_entrega(request, guardada)
                    _avisar_bajo_costo(request, guardada)
                if cot is None and sin_oprimir_guardar:
                    # Nació sin «Guardar cotización»: al volver a «Nueva cotización» se ofrece continuarlo o eliminarlo.
                    Cotizacion.objects.filter(pk=guardada.pk).update(autoguardada_por=request.user)
                elif not sin_oprimir_guardar and guardada.autoguardada_por_id:
                    Cotizacion.objects.filter(pk=guardada.pk).update(autoguardada_por=None)
                if _es_salida(request):
                    # Lo manda la pantalla al cerrarse o cambiar de vista (sendBeacon): nadie lee la respuesta y un
                    # aviso en la sesión saldría después, en otra pantalla.
                    return JsonResponse({"ok": True, "id": guardada.pk})
                if _es_autoguardado(request):
                    datos.update(_al_dia(guardada, filas))
                destino = url_detalle(guardada)
                if prefijo := request.POST.get("ir_acoplamiento"):
                    # «Acoplamiento» de un renglón: guarda y abre las piezas de esa partida (ya con su id).
                    pk = _al_dia(guardada, filas)["partidas"].get(prefijo)
                    if pk:
                        destino = reverse("comercial:cotizacion_acoplamiento", args=[guardada.pk, pk])
                    else:
                        messages.warning(request, "Escribe la descripción o el producto de la partida para capturar "
                                         "su acoplamiento.")  # fmt: skip
                return responder(request, destino, mensaje, datos=datos)
    if _es_autoguardado(request):
        # Nada se guardó y nada se repinta: lo escrito sigue en la pantalla y se corrige ahí.
        return JsonResponse({"ok": False, "error": "Sin guardar: falta corregir lo marcado. Se guarda solo al "
                             "corregirlo o con «Guardar cotización»."}, status=422)  # fmt: skip
    return _pagina(request, form, formset, cot, status=422)


def _avisar_sin_entrega(request, cot) -> None:
    """Las partidas que se guardaron sin tiempo de entrega: el vendedor decide, pero que no se le pase."""
    faltan = [n for n, p in enumerate(cot.venta.partidas.select_related("coebsa").order_by("orden", "pk"), start=1)
              if not getattr(getattr(p, "coebsa", None), "tiempo_entrega", "")]  # fmt: skip
    if faltan:
        plural = "s" if len(faltan) > 1 else ""
        messages.warning(request, f"No se agregó tiempo de entrega en la{plural} partida{plural} "
                         f"{', '.join(map(str, faltan))}.")  # fmt: skip


def _avisar_bajo_costo(request, cot) -> None:
    """Las partidas cuyo precio quedó por debajo de la suma del costo de sus componentes. Sin cifras: las ven quienes
    tienen permiso de costos en el detalle de la cotización."""
    bajas = [n for n, *_ in servicios.partidas_bajo_costo(cot)]
    if bajas:
        plural = "s" if len(bajas) > 1 else ""
        messages.warning(request, f"El precio de la{plural} partida{plural} {', '.join(map(str, bajas))} queda por "
                         f"debajo del costo de sus componentes.")  # fmt: skip


def _es_autoguardado(request) -> bool:
    return request.POST.get("autoguardado") == "1"


def _es_salida(request) -> bool:
    """El guardado que manda el navegador al cerrar la pantalla o irse a otra vista (autoguardado.js)."""
    return request.POST.get("salida") == "1"


def _borradores_pendientes(usuario):
    """Los borradores que `usuario` dejó sin oprimir «Guardar cotización», del más reciente al más viejo."""
    return visibles(usuario).filter(estado=EstadoCotizacion.BORRADOR, autoguardada_por=usuario, padre=None).order_by("-pk")


def _al_dia(cot, filas) -> dict:
    """Lo que el editor necesita tras un autoguardado para seguir sin recargar: a dónde se envía ahora, el folio y el
    id que le tocó a cada renglón. Cada guardado vuelve a crear las partidas, y con el id viejo el siguiente no
    encontraría su acoplamiento ni su foto."""
    ids = cot.venta.partidas.order_by("orden", "pk").values_list("pk", flat=True)
    return {
        "url_editar": reverse("comercial:cotizacion_editar", args=[cot.pk]), "folio": cot.folio,
        "partidas": {form.prefix: pk for (form, _), pk in zip(filas, ids, strict=True)},
    }  # fmt: skip


@never_cache
@requiere("cotizaciones.ver", editar="cotizaciones.editar")
def nueva(request):
    if not puede_cotizar(request.user):
        return responder(request, reverse("comercial:cotizaciones"), "Tu rol no crea cotizaciones.", ok=False)
    if request.method == "POST":
        return _guardar(request)
    # Quien llega desde un cliente, un levantamiento o una oportunidad va a una cotización concreta: no se le detiene.
    directa = any(request.GET.get(k) for k in ("cliente", "levantamiento", "oportunidad", "sin_aviso"))
    if not directa and (pendientes := list(_borradores_pendientes(request.user))):
        consulta = request.GET.copy()
        consulta["sin_aviso"] = "1"
        return render(request, "comercial/cotizaciones/borradores.html",
                      {"borradores": pendientes, "siguiente": request.get_full_path(),
                       "url_sin_aviso": f"{request.path}?{consulta.urlencode()}"})  # fmt: skip
    inicial = _inicial_nueva(request)
    lev = _levantamientos(request.user).filter(pk=inicial.get("levantamiento")).first()
    renglon = _partida_de_levantamiento(lev) if lev is not None else {"cantidad": 1, "ORDER": 1}
    return _pagina(request, _form(request, initial=inicial), partidas_formset(initial=[renglon]))


@never_cache
@requiere("cotizaciones.ver", editar="cotizaciones.editar")
def editar(request, pk):
    cot = obtener(request, pk)
    if not cot.editable or not puede_cotizar(request.user):
        return responder(request, url_detalle(cot), "Solo se edita una cotización en borrador: regrésala a borrador "
                         "o saca una versión nueva.", ok=False)  # fmt: skip
    if request.method == "POST":
        return _guardar(request, cot)
    inicial, renglones = _inicial_de(cot)
    renglones = _con_entrega_al_dia(cot, renglones, _ve_existencia(request.user))
    return _pagina(request, _form(request, initial=inicial, cot=cot), partidas_formset(initial=renglones), cot)


@require_POST
@requiere("cotizaciones.editar")
def borrador_eliminar(request, pk):
    """«Eliminar» del aviso de borrador guardado: solo un borrador que el autoguardado dejó sin «Guardar cotización»."""
    cot = obtener(request, pk)
    # responder ya vuelve al `next` del aviso si es seguro (djangom.web.vistas.destino_seguro); si no, aquí.
    nueva_cotizacion = reverse("comercial:cotizacion_nueva")
    # Solo su autor: alguien con alcance total no borra a ciegas lo que otro dejó a medias.
    if cot.autoguardada_por_id != request.user.id or not puede_cotizar(request.user):
        return responder(request, nueva_cotizacion, "Solo se elimina un borrador tuyo que quedó sin guardar.", ok=False)
    try:
        servicios.eliminar_borrador(cot, request.user)
    except ValidationError as error:
        return responder(request, nueva_cotizacion, error.messages[0], ok=False)
    return responder(request, nueva_cotizacion, f"Se eliminó el borrador {cot.folio}.")


@require_POST
@requiere("cotizaciones.editar")
def calcular(request):
    form = _form(request, request.POST)
    cot = visibles(request.user).filter(pk=id_entero(request.POST.get("cotizacion") or "")).first()
    vista = previa(form, partidas_formset(request.POST), cot, ve_existencia=_ve_existencia(request.user),
                   ver_costos=puede_accion(request.user, "costos", "ver"))
    # captura.js solo pinta importes y totales, y es de djangoM: lo demás del renglón viaja dentro del bloque de totales,
    # que sí reemplaza completo y descartando respuestas viejas. cotizaciones.js lo lee de ahí.
    claves = ("existencia", "aviso", "entrega", "acople_n", "acople_costo", "acople_aviso", "costo_base", "margen_sug")
    extras = {prefijo: {k: r[k] for k in claves} for prefijo, r in vista["renglones"].items()}
    vista["totales"] += json_script(extras, "co-renglones")
    return JsonResponse(vista)


def _precio_en(producto, resultado: dict, moneda: str, tc_destino: Decimal) -> str | None:
    """El precio de catálogo (o, sin él, último costo más el margen sugerido) en la moneda de la cotización."""
    monto, de = (Decimal(resultado["precio"]), resultado["moneda"]) if resultado.get("precio") else (None, "MXN")
    ficha = getattr(producto, "ficha", None)
    if monto is None and ficha is not None and ficha.costo_ultimo:
        monto = ficha.costo_ultimo * (1 + (ficha.margen_sugerido or 0) / Decimal(100))
        de = ficha.moneda_costo
    if monto is None:
        return None
    convertido = servicios._convertir_moneda(monto, de, moneda, tc_destino)
    return None if convertido is None else str(convertido.quantize(CENTAVO, rounding=ROUND_HALF_UP))


@require_safe
@requiere("cotizaciones.ver")
def productos(request):
    """Autocompletar de partidas: el JSON de djangom.catalogo con el precio en la moneda de la cotización.
    captura.js manda `lista`: aquí lleva «MONEDA|tipo de cambio» (cotizaciones.js lo mantiene al día)."""
    from djangom.catalogo.vistas import busqueda

    consulta = (request.GET.get("q") or "").strip()
    if not consulta:
        return JsonResponse({"resultados": []})
    moneda, _, tc = (request.GET.get("lista") or "MXN|1").partition("|")
    moneda = moneda if moneda in ("MXN", "USD", "EUR") else "MXN"
    try:
        tc = Decimal(tc or "0")
    except ArithmeticError:
        tc = Decimal("0")
    resultados, mas = busqueda(consulta, None, Decimal("1"))
    productos = Producto.objects.select_related("ficha").in_bulk([r["id"] for r in resultados])
    for r in resultados:
        precio = _precio_en(productos[r["id"]], r, moneda, tc)
        r.update(precio=precio, sin_precio=precio is None, moneda=moneda)
        r.pop("costo", None)
    return JsonResponse({"resultados": resultados, "mas": mas})


def _fila_de(componente) -> dict:
    """`initial` de una fila a partir de una pieza guardada, de la partida o de un acoplamiento frecuente."""
    campos = ("descripcion", "cantidad", "costo_unitario", "moneda", "requiere_compra", "tipo", "notas")
    producto = componente.producto
    imagen = getattr(componente, "imagen", None)
    return {**{k: getattr(componente, k) for k in campos}, "marca": getattr(componente, "marca", ""),
            "imagen_actual": imagen.name if imagen else "", "producto": componente.producto_id,
            "buscar": f"{producto.codigo} · {producto.nombre}" if producto else ""}  # fmt: skip


def _costo_interno(formset, venta):
    """Suma de las piezas mostradas (cantidad × costo, en la moneda de la cotización); None si falta un tipo de cambio.
    Como el «Costo interno» del panel original: informativo, no se imprime."""
    total = Decimal("0")
    for f in formset.forms:
        datos = f.initial if not f.is_bound else getattr(f, "cleaned_data", {})
        if not datos or datos.get("DELETE") or not datos.get("costo_unitario"):
            continue
        try:
            importe = Decimal(str(datos.get("cantidad") or 1)) * Decimal(str(datos["costo_unitario"]))
        except ArithmeticError:
            # «Cargar» y «Más filas» repintan lo capturado sin validar: una cifra mal escrita se corrige al guardar.
            continue
        convertido = servicios._convertir_moneda(importe, datos.get("moneda") or "MXN", venta.moneda, venta.tipo_cambio)
        if convertido is None:
            return None
        total += convertido
    return total.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _aviso_costo(partida, formset, venta) -> str:
    """El aviso de la pantalla de acoplamiento si lo que suman las piezas mostradas supera el precio de la partida."""
    costo = _costo_interno(formset, venta)
    precio = partida.precio_unitario
    if costo is None or precio is None or precio >= costo:
        return ""
    return (f"El precio de la partida ({dinero(precio, venta.moneda)}) queda por debajo del costo de sus componentes "
            f"({dinero(costo, venta.moneda)}).")  # fmt: skip


def _foto_del_producto(producto) -> str:
    ficha = getattr(producto, "ficha", None) if producto is not None else None
    foto = ficha.foto if ficha is not None else None
    return foto.url if foto else ""


def _fotos_de_productos(formset) -> dict:
    """{prefijo del renglón: url de la foto de su producto} ; sin producto, vacía."""
    ids = {id_entero(str(f["producto"].value() or "")) for f in formset.forms} - {None}
    productos = Producto.objects.select_related("ficha").in_bulk(ids)
    return {f.prefix: _foto_del_producto(productos.get(id_entero(str(f["producto"].value() or ""))))
            for f in formset.forms}


def _con_fotos_y_importes(formset) -> None:
    """A cada fila le pone lo que solo el servidor sabe pintar: la foto del producto, la foto propia guardada y el
    importe (cantidad × costo, en la moneda de la pieza)."""
    ids = {id_entero(str(f["producto"].value() or "")) for f in formset.forms} - {None}
    productos = Producto.objects.select_related("ficha").in_bulk(ids)
    for f in formset.forms:
        f.foto_producto = _foto_del_producto(productos.get(id_entero(str(f["producto"].value() or ""))))
        propia = f["imagen_actual"].value() or ""
        f.foto_propia = default_storage.url(propia) if propia else ""
        try:
            f.importe = (Decimal(str(f["cantidad"].value())) * Decimal(str(f["costo_unitario"].value()))).quantize(
                CENTAVO, rounding=ROUND_HALF_UP)
        except (ArithmeticError, TypeError, ValueError):
            f.importe = None


@require_safe
@requiere("cotizaciones.ver")
def producto_para_acoplamiento(request, pk):
    """Lo que el producto ya trae para llenar una fila del acoplamiento al elegirlo: su marca, su costo registrado con su
    moneda, su foto y si es un equipo."""
    producto = Producto.objects.select_related("ficha", "ficha__marca").filter(
        pk=pk, activo=True).first()
    if producto is None:
        return JsonResponse({"error": "Ese producto ya no está activo."}, status=404)
    # El costo solo se adelanta a quien puede verlo (ventas no): al guardar, el servidor igual lo toma del producto.
    registrado = servicios.costo_de_producto(producto) if puede_accion(request.user, "costos", "ver") else None
    ficha = getattr(producto, "ficha", None)
    return JsonResponse({
        "marca": servicios._marca_de(producto), "foto": _foto_del_producto(producto),
        "costo": str(registrado[0].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if registrado else "",
        "moneda": registrado[1] if registrado else "",
        "tipo": "equipo" if ficha is not None and ficha.es_equipo else "pza",
    })


@never_cache
@requiere("cotizaciones.ver", editar="cotizaciones.editar")
def acoplamiento(request, pk, partida):
    """Piezas internas (costo, no se imprimen) de una partida del borrador. Cargar un frecuente y pedir más filas van
    por POST del mismo formulario, para repintar lo capturado (con o sin JavaScript) sin guardar nada."""
    cot = obtener(request, pk)
    p = cot.venta.partidas.filter(pk=partida).first()
    if p is None:
        return responder(request, url_detalle(cot), "Esa partida ya no existe.", ok=False)
    editable = cot.editable and puede_cotizar(request.user)
    paquetes = PaqueteComponentes.objects.filter(activo=True)
    form_paquete = PaqueteForm(request.POST or None)
    ficha_form = FichaTecnicaForm(request.POST if request.method == "POST" and editable else None, prefix="ficha",
                                  initial=ficha_tecnica.iniciales(getattr(p, "coebsa", None), cot.levantamiento, p))  # fmt: skip
    status = 200
    accion = request.POST.get("accion") if request.method == "POST" and editable else None
    # El frecuente cargado viaja en un campo oculto hasta guardar: ahí la partida toma su nombre y su foto.
    cargado_pk = id_entero(request.POST.get("paquete_cargado") or "") if editable else None
    if accion in ("cargar", "filas"):
        filas = filas_capturadas(ComponentesFormSet(request.POST, prefix=PREFIJO_COMPONENTES))
        if accion == "cargar":
            cargado = paquetes.filter(pk=id_entero(request.POST.get("paquete") or "")).first()
            if cargado:
                cargado_pk = cargado.pk
                filas += [_fila_de(c) for c in cargado.componentes.select_related("producto")]
                messages.info(request, f"Se cargó «{cargado}»: revisa y guarda para aplicarlo.")
            else:
                messages.error(request, "Elige un acoplamiento frecuente para cargarlo.")
        formset = ComponentesFormSet(initial=filas, prefix=PREFIJO_COMPONENTES)
    elif request.method == "POST" and editable:
        conservar = list(p.componentes.exclude(producto=None).values_list("producto_id", flat=True))
        imagenes = [c.imagen.name for c in p.componentes.all() if c.imagen]
        formset = ComponentesFormSet(request.POST, request.FILES, prefix=PREFIJO_COMPONENTES,
                                     form_kwargs={"conservar": conservar, "imagenes": imagenes})
        if formset.is_valid() and form_paquete.is_valid() and ficha_form.is_valid():
            piezas = [f.componente() for f in formset.forms
                      if f.cleaned_data and not f.cleaned_data.get("DELETE") and not f.vacio()]  # fmt: skip
            try:
                servicios.guardar_componentes(cot, request.user, p, piezas)
                previos = getattr(p, "coebsa", None).datos_tecnicos if getattr(p, "coebsa", None) else {}
                servicios.guardar_ficha_tecnica(
                    cot, request.user, p, ficha_form.cleaned_data["observaciones"],
                    {**{k: v for k, v in (previos or {}).items() if k not in ficha_tecnica.CAMPOS_APLICACION},
                     **ficha_form.datos()})  # fmt: skip
                if cargado_pk and (usado := paquetes.filter(pk=cargado_pk).first()):
                    servicios.completar_con_paquete(cot, request.user, p, usado)
                if nombre := form_paquete.cleaned_data.get("guardar_como"):
                    servicios.guardar_paquete(request.user, nombre=nombre, componentes=piezas)
            except ValidationError as error:
                form_paquete.add_error(None, error.messages)
            else:
                return responder(request, reverse("comercial:cotizacion_editar", args=[cot.pk]),
                                 f"Se guardó el acoplamiento de la partida {p.orden}.")  # fmt: skip
        status = 422
    else:
        inicial = [_fila_de(c) for c in p.componentes.select_related("producto")]
        formset = ComponentesFormSet(initial=inicial, prefix=PREFIJO_COMPONENTES)
    _con_fotos_y_importes(formset)
    p.piezas = list(p.componentes.select_related("producto__ficha"))
    contexto = {"cot": cot, "partida": p, "formset": formset, "paquete_cargado": cargado_pk or "", "ficha_form": ficha_form,
                "datos_tecnicos": ficha_tecnica.vista_de(p),
                "costo_interno": _costo_interno(formset, cot.venta),
                "tipos_cambio": json.dumps({m: str(tipo_cambio_de(m)) for m in ("MXN", "USD", "EUR")}),
                "marcas": Marca.objects.order_by("nombre").values_list("nombre", flat=True),
                "aviso_costo": _aviso_costo(p, formset, cot.venta), "paquetes": paquetes, "form_paquete": form_paquete,
                "editable": editable, "url_buscar": reverse("comercial:cotizacion_productos"),
                "url_producto": reverse("comercial:cotizacion_producto_acoplamiento", args=[0])}  # fmt: skip
    return render(request, "comercial/cotizaciones/acoplamiento.html", contexto, status=status)
