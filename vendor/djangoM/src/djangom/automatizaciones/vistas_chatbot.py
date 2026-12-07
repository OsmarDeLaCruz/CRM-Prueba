"""Pantallas del chatbot (fase G): bots y su formulario, el conocimiento de cada bot, la consola de prueba y la bandeja
de conversaciones que atiende una persona.

Permisos del módulo «automatizaciones»: ver (lista de bots y conocimiento), editar (consola y bandeja) y administrar
(formulario del bot y cambios al conocimiento). Toda escritura va por `acciones.ejecutar`, como en vistas_reglas; la
consola responde JSON con el HTML de los mensajes nuevos a `chatbot.js` (cabecera `X-Requested-With: fetch`) y, sin
JS, redirige a la conversación.
"""

import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, paginar

from . import acciones as acciones_autom
from .acciones_chatbot import ADMINISTRAR, EDITAR, VER
from .models import Bot, Conversacion, EstadoConversacion, ModeloBot, RolMensaje, TipoConocimiento
from .vistas_reglas import navegacion

RUTA = "djangom_automatizaciones:"
DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
PARCIAL = "djangom/automatizaciones/_mensaje_bot.html"
POR_PAGINA = 50


def _texto(error: acciones.ErrorDeAccion) -> str:
    detalle = "; ".join(e["mensaje"] for e in error.errores if e.get("mensaje"))
    return f"{error.mensaje} {detalle}".strip() if detalle and detalle not in error.mensaje else error.mensaje


def _ejecutar(request, nombre: str, datos: dict):
    try:
        return acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404("No se encontró.") from None


def _es_fetch(request) -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


@requiere(VER)
def bots(request):
    filas = list(Bot.objects.select_related("cuenta"))
    for b in filas:
        b.conversaciones_humano = b.conversaciones.filter(estado=EstadoConversacion.HUMANO).count()
    contexto = {"bots": filas, "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
                "puede_editar": permisos.puede(request.user, EDITAR), "nav": navegacion(request, "bots")}  # fmt: skip
    return render(request, "djangom/automatizaciones/bots.html", contexto)


def _modulos(cuenta) -> list[dict]:
    """Lo que la cuenta del bot puede hacer por la vía «automatizacion», por módulo: lo que el bot puede ver y cambiar
    se marca de aquí (como el consentimiento de djangom.mcp)."""
    modulos: dict[str, dict] = {}
    for a in acciones_autom.acciones_para(cuenta):
        nombre = a.nombre.split(".")[0]
        if nombre in ("automatizaciones", "acciones", "asistente", "mcp"):
            continue
        m = modulos.setdefault(nombre, {"modulo": nombre, "lee": 0, "mueve": 0})
        m["lee" if a.lee else "mueve"] += 1
    return [modulos[k] for k in sorted(modulos)]


def _estado_de(bot: Bot | None) -> dict:
    if bot is None:
        return {"nombre": "", "cuenta": "", "instrucciones": "", "modelo": ModeloBot.RAPIDO, "pasos_max": "6",
                "tope_conversacion_usd": "0.50", "tope_dia_usd": "5", "memoria_turnos": "20", "horario_dias": [],
                "horario_desde": "", "horario_hasta": "", "mensaje_fuera_horario": "", "mensaje_traspaso": "",
                "asignar_a": "", "activo": False, "limitar": False, "ver": [], "mover": []}  # fmt: skip
    alcance = bot.alcance or {}
    return {
        "nombre": bot.nombre, "cuenta": str(bot.cuenta_id or ""), "instrucciones": bot.instrucciones,
        "modelo": bot.modelo, "pasos_max": str(bot.pasos_max), "tope_conversacion_usd": str(bot.tope_conversacion_usd),
        "tope_dia_usd": str(bot.tope_dia_usd), "memoria_turnos": str(bot.memoria_turnos),
        "horario_dias": [str(d) for d in bot.horario_dias],
        "horario_desde": bot.horario_desde.strftime("%H:%M") if bot.horario_desde else "",
        "horario_hasta": bot.horario_hasta.strftime("%H:%M") if bot.horario_hasta else "",
        "mensaje_fuera_horario": bot.mensaje_fuera_horario, "mensaje_traspaso": bot.mensaje_traspaso,
        "asignar_a": str(bot.asignar_a_id or ""), "activo": bot.activo, "limitar": bot.alcance is not None,
        "ver": [p.removesuffix(".*") for p in alcance.get("ver", [])],
        "mover": [p.removesuffix(".*") for p in alcance.get("mover", [])],
    }  # fmt: skip


def _estado_del_post(post) -> dict:
    estado = {k: post.get(k, "").strip() for k in _estado_de(None) if not isinstance(_estado_de(None)[k], list | bool)}
    estado.update(horario_dias=post.getlist("horario_dias"), ver=post.getlist("ver"), mover=post.getlist("mover"),
                  activo=bool(post.get("activo")), limitar=bool(post.get("limitar")))  # fmt: skip
    return estado


def _datos(estado: dict) -> dict:
    datos = {k: estado[k] for k in ("nombre", "instrucciones", "modelo", "mensaje_fuera_horario", "mensaje_traspaso")}
    for campo in ("pasos_max", "memoria_turnos"):
        datos[campo] = id_entero(estado[campo]) or estado[campo]
    for campo in ("tope_conversacion_usd", "tope_dia_usd"):
        datos[campo] = estado[campo]
    datos["cuenta_id"] = id_entero(estado["cuenta"]) or None
    datos["asignar_a_id"] = id_entero(estado["asignar_a"]) or None
    datos["horario_dias"] = sorted({int(d) for d in estado["horario_dias"] if d in "0123456" and len(d) == 1})
    datos["horario_desde"] = estado["horario_desde"] or None
    datos["horario_hasta"] = estado["horario_hasta"] or None
    datos["activo"] = estado["activo"]
    datos["alcance"] = None
    if estado["limitar"]:
        datos["alcance"] = {"ver": [f"{m}.*" for m in sorted(set(estado["ver"]))],
                            "mover": [f"{m}.*" for m in sorted(set(estado["mover"]))]}  # fmt: skip
    return datos


def _contexto_bot(request, bot, estado, errores=()) -> dict:
    usuarios = get_user_model().objects
    cuenta = usuarios.filter(pk=id_entero(estado["cuenta"]) or 0, cuenta_de_servicio__isnull=False).first()
    return {
        "bot": bot, "e": estado, "errores": list(errores), "cuentas": acciones_autom.cuentas_de_servicio(),
        "modulos": _modulos(cuenta), "cuenta_elegida": cuenta, "modelos": ModeloBot.choices,
        "dias": list(enumerate(DIAS)), "dias_elegidos": [int(d) for d in estado["horario_dias"] if d.isdigit()],
        "personas": [u for u in usuarios.filter(is_active=True, cuenta_de_servicio__isnull=True).order_by("username")[:300]
                     if permisos.puede(u, EDITAR)],
        "titulo": f"Editar «{bot.nombre}»" if bot else "Nuevo bot", "nav": navegacion(request, "bots"),
    }  # fmt: skip


def _formulario(request, bot=None):
    plantilla = "djangom/automatizaciones/bot_form.html"
    if request.method != "POST":
        return render(request, plantilla, _contexto_bot(request, bot, _estado_de(bot)))
    estado = _estado_del_post(request.POST)
    if request.POST.get("_op") == "refrescar":
        return render(request, plantilla, _contexto_bot(request, bot, estado))
    datos = _datos(estado)
    nombre = "automatizaciones.crear_bot"
    if bot is not None:
        nombre, datos = "automatizaciones.editar_bot", {"id": bot.pk, **datos}
    try:
        guardado = _ejecutar(request, nombre, datos).valor
    except acciones.ErrorDeAccion as error:
        errores = [e["mensaje"] for e in error.errores if e.get("mensaje")] or [error.mensaje]
        return render(request, plantilla, _contexto_bot(request, bot, estado, errores), status=422)
    messages.success(request, f"Se creó «{guardado.nombre}»." if bot is None else "Se guardaron los cambios.")
    return redirect(reverse(RUTA + "bot_editar", args=[guardado.pk]))


@requiere(ADMINISTRAR)
def bot_nuevo(request):
    return _formulario(request)


@requiere(ADMINISTRAR)
def bot_editar(request, pk):
    return _formulario(request, get_object_or_404(Bot, pk=pk))


@requiere(VER)
def conocimiento(request, pk):
    bot = get_object_or_404(Bot, pk=pk)
    volver = reverse(RUTA + "conocimiento", args=[bot.pk])
    if request.method == "POST":
        if not permisos.puede(request.user, ADMINISTRAR):
            raise PermissionDenied("Cambiar el conocimiento pide administrar automatizaciones.")
        op, campos = request.POST.get("_op"), {k: request.POST.get(k, "").strip() for k in ("titulo", "contenido",
                                                                                             "tipo")}  # fmt: skip
        ident = id_entero(request.POST.get("id", ""))
        if op == "crear":
            nombre, datos, hecho = "automatizaciones.crear_conocimiento", {"bot_id": bot.pk, **campos}, "Se agregó."
        elif op == "editar" and ident and bot.conocimientos.filter(pk=ident).exists():
            nombre, datos, hecho = "automatizaciones.editar_conocimiento", {"id": ident, **campos}, "Se guardó."
        elif op == "borrar" and ident and bot.conocimientos.filter(pk=ident).exists():
            nombre, datos, hecho = "automatizaciones.borrar_conocimiento", {"id": ident}, "Se borró."
        else:
            raise Http404("No se encontró.")
        try:
            _ejecutar(request, nombre, datos)
        except acciones.ErrorDeAccion as error:
            messages.error(request, _texto(error))
        else:
            messages.success(request, hecho)
        return redirect(volver)
    contexto = {"bot": bot, "fichas": bot.conocimientos.all(), "tipos": TipoConocimiento.choices,
                "puede_administrar": permisos.puede(request.user, ADMINISTRAR), "nav": navegacion(request, "bots")}  # fmt: skip
    return render(request, "djangom/automatizaciones/conocimiento.html", contexto)


def _json(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2, default=str)


def _vista(m) -> dict:
    pasos = []
    for p in m.pasos:
        salida = p.get("salida")
        pasos.append({"accion": p.get("accion") or p.get("herramienta"), "estado": p.get("estado"),
                      "entrada_json": _json(p.get("entrada")), "salida_json": _json(salida),
                      "error": salida.get("mensaje", "") if isinstance(salida, dict) and p.get("estado") != "ok" else ""})  # fmt: skip
    return {"m": m, "pasos": pasos}


def _mensajes(conversacion) -> list[dict]:
    return [_vista(m) for m in conversacion.mensajes.select_related("autor")]


def _consola(request, bot, conversacion=None, status=200):
    lista = bot.conversaciones.filter(origen="consola")[:30]
    contexto = {"bot": bot, "conversacion": conversacion, "conversaciones": lista, "nav": navegacion(request, "bots"),
                "mensajes": _mensajes(conversacion) if conversacion else []}  # fmt: skip
    return render(request, "djangom/automatizaciones/consola.html", contexto, status=status)


@requiere(EDITAR)
def consola(request, pk):
    return _consola(request, get_object_or_404(Bot, pk=pk))


@requiere(EDITAR)
def consola_conversacion(request, pk, conversacion):
    bot = get_object_or_404(Bot, pk=pk)
    return _consola(request, bot, get_object_or_404(bot.conversaciones, pk=conversacion, origen="consola"))


@require_POST
@requiere(EDITAR)
def consola_enviar(request, pk):
    bot = get_object_or_404(Bot, pk=pk)
    datos = {"bot_id": bot.pk, "texto": request.POST.get("texto", "")}
    actual = id_entero(request.POST.get("conversacion", ""))
    if actual:
        datos["conversacion_id"] = actual
    try:
        salida = _ejecutar(request, "automatizaciones.enviar_a_bot", datos).salida
    except acciones.ErrorDeAccion as error:
        if _es_fetch(request):
            return JsonResponse({"error": _texto(error)}, status=422)
        messages.error(request, _texto(error))
        return redirect(reverse(RUTA + "consola", args=[bot.pk]))
    destino = reverse(RUTA + "consola_conversacion", args=[bot.pk, salida["conversacion"]])
    if not _es_fetch(request):
        return redirect(destino)
    c = Conversacion.objects.get(pk=salida["conversacion"])
    nuevos = list(c.mensajes.filter(pk__gte=salida["mensaje"]).select_related("autor"))
    html = "".join(render_to_string(PARCIAL, _vista(m), request) for m in nuevos)
    pendiente = c.estado == EstadoConversacion.BOT and not any(m.rol != RolMensaje.CLIENTE for m in nuevos)
    return JsonResponse({"conversacion": c.pk, "url": destino, "html": html, "pendiente": pendiente,
                         "estado": c.get_estado_display()})  # fmt: skip


@requiere(EDITAR)
def bandeja(request):
    estado = request.GET.get("estado", EstadoConversacion.HUMANO)
    estado = estado if estado in EstadoConversacion.values or estado == "todas" else EstadoConversacion.HUMANO
    qs = permisos.visibles(request.user, Conversacion.objects.select_related("bot", "asignada_a"))
    if estado != "todas":
        qs = qs.filter(estado=estado)
    if request.GET.get("mias"):
        qs = qs.filter(asignada_a=request.user)
    pagina = paginar(request, qs, POR_PAGINA)
    contexto = {"pagina": pagina, "conversaciones": pagina.object_list, "estado": estado,
                "estados": [*EstadoConversacion.choices, ("todas", "Todas")], "mias": bool(request.GET.get("mias")),
                "nav": navegacion(request, "bandeja")}  # fmt: skip
    return render(request, "djangom/automatizaciones/bandeja.html", contexto)


@requiere(EDITAR)
def conversacion(request, pk):
    c = permisos.obtener(request.user, Conversacion.objects.select_related("bot", "asignada_a"), pk=pk)
    contexto = {"c": c, "mensajes": _mensajes(c), "nav": navegacion(request, "bandeja"),
                "puede_responder": c.estado == EstadoConversacion.HUMANO and c.asignada_a_id in (None, request.user.pk)}  # fmt: skip
    return render(request, "djangom/automatizaciones/conversacion.html", contexto)


def _operar(request, pk: int, nombre: str, hecho: str, **extra):
    c = permisos.obtener(request.user, Conversacion, pk=pk)
    try:
        _ejecutar(request, nombre, {"id": c.pk, **extra})
    except acciones.ErrorDeAccion as error:
        messages.error(request, _texto(error))
    else:
        messages.success(request, hecho)
    return redirect(reverse(RUTA + "conversacion", args=[c.pk]))


@require_POST
@requiere(EDITAR)
def conversacion_tomar(request, pk):
    return _operar(request, pk, "automatizaciones.tomar_conversacion", "La conversación es tuya.")


@require_POST
@requiere(EDITAR)
def conversacion_responder(request, pk):
    return _operar(request, pk, "automatizaciones.responder_como_humano", "Respuesta enviada.",
                   texto=request.POST.get("texto", ""))  # fmt: skip


@require_POST
@requiere(EDITAR)
def conversacion_devolver(request, pk):
    return _operar(request, pk, "automatizaciones.devolver_al_bot", "El bot vuelve a contestar.")


@require_POST
@requiere(EDITAR)
def conversacion_cerrar(request, pk):
    return _operar(request, pk, "automatizaciones.cerrar_conversacion", "Conversación cerrada.")
