"""Pantallas de reglas (fase E): lista, formulario de alta y edición, detalle con su historial, activar, pausar y
rotar los secretos del webhook.

Permisos del módulo «automatizaciones»: ver (lista, detalle e historial) y administrar (formulario, activar, pausar,
rotar). Toda escritura va por el ejecutor (`acciones.ejecutar("automatizaciones.…")`), el mismo camino que usa un
agente; las lecturas son consultas directas, como en el resto de los módulos, para no llenar la bitácora con cada
página vista.
"""

from urllib.parse import urlencode

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models import OuterRef, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom import contexto as reloj  # las vistas usan `contexto` para el de la plantilla
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.web.vistas import MensajeDeError, paginar, responder

from . import acciones as acciones_autom
from . import formulario, legible, programados
from .esquema import OPERADORES
from .models import (
    Aprobacion,
    Aviso,
    Bot,
    Conversacion,
    EjecucionDeRegla,
    Estado,
    EstadoAprobacion,
    EstadoConversacion,
    Regla,
    TipoDisparador,
)

VER, ADMINISTRAR = acciones_autom.VER, acciones_autom.ADMINISTRAR
POR_PAGINA = 50
# shortcut: un <select multiple> con las primeras personas activas; con un CRM de cientos de usuarios, un
# autocompletar (djangom.ui.widgets.Autocompletar) en vez de la lista entera.
PERSONAS_MAX = 300
TEXTO_OPERADORES = {
    "=": "es igual a", "!=": "no es", ">": "mayor que", ">=": "mayor o igual a", "<": "menor que",
    "<=": "menor o igual a", "contiene": "contiene", "en": "es uno de", "existe": "existe",
}  # fmt: skip
PLANTILLA_FORM = "djangom/automatizaciones/regla_form.html"


def _ejecutar(request, nombre: str, datos: dict):
    """La acción como el usuario de la pantalla; lo que el ejecutor no encuentra es 404."""
    try:
        return acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404("No se encontró.") from None


def _url(regla) -> str:
    return reverse("djangom_automatizaciones:regla", args=[regla.pk])


def navegacion(request, actual: str) -> list[dict]:
    """Las pestañas del módulo que el usuario puede abrir, con lo pendiente de aprobaciones y avisos."""
    usuario, ruta = request.user, "djangom_automatizaciones:"
    secciones = []
    if permisos.puede(usuario, VER):
        secciones.append(("reglas", "Reglas", "reglas", None))
    if permisos.puede(usuario, VER):
        secciones.append(("bots", "Bots", "bots", None))
    if permisos.puede(usuario, acciones_autom.EDITAR):
        humano = Conversacion.objects.filter(estado=EstadoConversacion.HUMANO, asignada_a__isnull=True).count()
        secciones.append(("bandeja", "Conversaciones", "bandeja", humano))
    if permisos.puede(usuario, acciones_autom.VER_AVISOS):
        pendientes = Aprobacion.objects.filter(
            aprobadores=usuario, estado=EstadoAprobacion.PENDIENTE, caduca_en__gt=reloj.ahora()
        ).count()
        secciones.append(("aprobaciones", "Aprobaciones", "aprobaciones", pendientes))
        secciones.append(("avisos", "Avisos", "avisos", Aviso.objects.filter(usuario=usuario, leido=False).count()))
    if permisos.puede(usuario, ADMINISTRAR):
        secciones.append(("consumo", "Consumo de IA", "consumo", None))
    return [{"clave": c, "titulo": t, "url": reverse(ruta + n), "cuenta": k, "actual": c == actual}
            for c, t, n, k in secciones]  # fmt: skip


def _codificar(pares) -> str:
    return urlencode(pares)


@requiere(VER)
def lista(request):
    g = request.GET
    filtros = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in ("activas", "pausadas") else "",
        "tipo": g.get("tipo") if g.get("tipo") in TipoDisparador.values else "",
    }
    ultima = EjecucionDeRegla.objects.filter(regla=OuterRef("pk")).order_by("-creada", "-pk")
    qs = Regla.objects.select_related("cuenta").annotate(
        ultima_fecha=Subquery(ultima.values("creada")[:1]),
        ultima_estado=Subquery(ultima.values("estado")[:1]),
        ultima_id=Subquery(ultima.values("pk")[:1]),
    )
    if filtros["q"]:
        qs = qs.filter(nombre__icontains=filtros["q"])
    if filtros["estado"]:
        qs = qs.filter(activa=filtros["estado"] == "activas")
    if filtros["tipo"]:
        qs = qs.filter(disparador_tipo=filtros["tipo"])
    pagina = paginar(request, qs, POR_PAGINA)
    estados = dict(Estado.choices)
    for regla in pagina:
        regla.texto_disparador = legible.disparador(regla.disparador_tipo, regla.disparador_config)
        regla.ultima_texto = estados.get(regla.ultima_estado, "")
    contexto = {
        "pagina": pagina,
        "reglas": pagina.object_list,
        "filtros": filtros,
        "hay_filtros": any(filtros.values()),
        "tipos": TipoDisparador.choices,
        "consulta": _codificar([(k, v) for k, v in g.items() if k != "pagina" and v]),
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
        "nav": navegacion(request, "reglas"),
    }
    return render(request, "djangom/automatizaciones/lista.html", contexto)


def _campos_fecha(etiqueta: str) -> list[str]:
    if etiqueta.lower() not in programados.modelos_fecha():
        return []
    try:
        modelo = apps.get_model(etiqueta)
    except (LookupError, ValueError):
        return []
    return [c.name for c in modelo._meta.concrete_fields if isinstance(c, models.DateField)]


def _contexto_form(request, estado: formulario.Estado, regla, errores: dict) -> dict:
    usuarios = get_user_model().objects
    cuenta = None
    if estado.cuenta.isdigit():
        cuenta = usuarios.filter(pk=int(estado.cuenta), cuenta_de_servicio__isnull=False).first()
    disponibles = sorted(acciones_autom.acciones_para(cuenta, request.user), key=lambda a: a.nombre)
    grupos: dict[str, list[tuple[str, str]]] = {}
    for a in disponibles:
        grupos.setdefault(a.nombre.split(".", 1)[0], []).append((a.nombre, (a.descripcion.splitlines() or [""])[0]))
    nombres = {a.nombre for a in disponibles}
    for paso in estado.pasos:
        if paso["tipo"] == "accion":
            paso["campos"] = formulario.campos_de_accion(paso["accion"], paso["datos"], paso["pre"])
            paso["fuera"] = bool(paso["accion"]) and paso["accion"] not in nombres
    plantillas = []
    for tipo in formulario.TIPOS_PASO:
        nuevo = formulario.paso_nuevo(tipo, "__k__")
        if tipo == "condicion":
            nuevo["lista"].filas[0]["clave"] = "__c__"
        nuevo["campos"], nuevo["fuera"] = [], False
        plantillas.append(nuevo)
    d = estado.disparador
    return {
        "estado": estado,
        "d": d,
        "regla": regla,
        "errores": errores,
        "resumen_errores": formulario.resumen(errores, estado),
        "texto_disparador": legible.disparador(regla.disparador_tipo, regla.disparador_config) if regla else "",
        "titulo": f"Editar «{regla.nombre}»" if regla else "Nueva regla",
        "cuentas": acciones_autom.cuentas_de_servicio(),
        "bots": Bot.objects.only("pk", "nombre"),
        "cuenta_elegida": cuenta,
        "grupos": sorted(grupos.items()),
        "personas": usuarios.filter(is_active=True, cuenta_de_servicio__isnull=True).order_by("username")[
            :PERSONAS_MAX
        ],
        "roles": [(r.clave, r.nombre) for r in permisos.registro.roles.values()],
        "modelos_fecha": list(programados.modelos_fecha()),
        "campos_fecha": _campos_fecha(d["modelo"]),
        "cron_texto": legible.cron(d["cron"]),
        "cron_proximas": legible.proximas(d["cron"]),
        "operadores": [(o, TEXTO_OPERADORES[o]) for o in OPERADORES],
        "tipos_paso": list(legible.TIPOS_PASO.items()),
        "tipos_disparador": [(t, TipoDisparador(t).label) for t in formulario.TIPOS_DISPARADOR],
        "plantillas": plantillas,
        "fila_vacia": {"clave": "__c__", "campo": "", "op": "=", "valor": ""},
        "nav": navegacion(request, "reglas"),
    }


def _secretos(request, regla, secretos: dict):
    """Los secretos recién generados, una sola vez: no se guardan en la bitácora ni se pueden volver a pedir."""
    url = ""
    if secretos.get("webhook_token"):
        url = request.build_absolute_uri(reverse("djangom_automatizaciones:webhook", args=[secretos["webhook_token"]]))
    respuesta = render(request, "djangom/automatizaciones/secretos.html",
                       {"regla": regla, "url": url, "secretos": secretos, "nav": navegacion(request, "reglas")})  # fmt: skip
    add_never_cache_headers(respuesta)
    return respuesta


def _formulario(request, regla=None):
    if request.method != "POST":
        estado = formulario.de_regla(regla) if regla else formulario.nuevo()
        return render(request, PLANTILLA_FORM, _contexto_form(request, estado, regla, {}))
    estado = formulario.del_post(request.POST, regla)
    if formulario.aplicar(estado, request.POST.get("_op", ""), request.POST):
        return render(request, PLANTILLA_FORM, _contexto_form(request, estado, regla, {}))
    datos, errores = formulario.entrada(estado, regla)
    if not errores:
        nombre = "automatizaciones.crear" if regla is None else "automatizaciones.editar"
        try:
            guardada = _ejecutar(request, nombre, datos).valor
        except acciones.ErrorDeAccion as error:
            errores = formulario.ubicar(error, estado)
        else:
            secretos = getattr(guardada, "secretos", None) or {}
            if secretos:
                return _secretos(request, guardada, secretos)
            texto = f"Se creó «{guardada.nombre}»." if regla is None else "Se guardaron los cambios."
            return responder(request, _url(guardada), texto, datos={"id": guardada.pk, "url": _url(guardada)})
    mensaje = MensajeDeError(next(iter(errores.values()))[0])
    mensaje.errores = errores
    defecto = _url(regla) if regla else reverse("djangom_automatizaciones:nueva")
    return responder(request, defecto, mensaje, ok=False, plantilla=PLANTILLA_FORM,
                     contexto=_contexto_form(request, estado, regla, errores))  # fmt: skip


@requiere(ADMINISTRAR)
def nueva(request):
    return _formulario(request)


@requiere(ADMINISTRAR)
def editar(request, pk):
    return _formulario(request, get_object_or_404(Regla, pk=pk))


def _filas_condiciones(grupo: dict | None) -> tuple[str, list[str]]:
    lista = formulario.lista_de_json("x", grupo)
    if lista.anidado:
        return "", [lista.anidado]
    filas = [f"{f['campo']} {TEXTO_OPERADORES.get(f['op'], f['op'])} {f['valor']}".strip() for f in lista.filas]
    return ("todas" if lista.modo == "todas" else "alguna"), filas


@requiere(VER)
def detalle(request, pk):
    regla = get_object_or_404(Regla.objects.select_related("cuenta"), pk=pk)
    g = request.GET
    estado = g.get("estado") if g.get("estado") in Estado.values else ""
    periodo, aviso = periodo_y_aviso(g, reloj.hoy(), defecto=None)
    qs = regla.ejecuciones.defer("variables")
    if estado:
        qs = qs.filter(estado=estado)
    if periodo is not None:
        qs = qs.filter(creada__gte=acciones_autom._inicio_del_dia(periodo.desde),
                       creada__lt=acciones_autom._inicio_del_dia(periodo.hasta, 1))  # fmt: skip
    pagina = paginar(request, qs, POR_PAGINA)
    sin_periodo = _codificar([(k, v) for k, v in g.items() if k not in {*CLAVES_PERIODO, "pagina"} and v])
    modo, condiciones = _filas_condiciones(regla.condiciones)
    contexto = {
        "regla": regla,
        "texto_disparador": legible.disparador(regla.disparador_tipo, regla.disparador_config),
        "filtro": _filas_condiciones((regla.disparador_config or {}).get("filtro")),
        "modo_condiciones": modo,
        "condiciones": condiciones,
        "pasos": [(legible.TIPOS_PASO.get(p.get("tipo"), p.get("tipo")), legible.paso(p)) for p in regla.pasos or []],
        "pagina": pagina,
        "ejecuciones": pagina.object_list,
        "estado": estado,
        "estados": Estado.choices,
        "periodo": periodo,
        "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _codificar([(k, v) for k, v in g.items() if k != "pagina" and v]),
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
        "es_webhook": regla.disparador_tipo == TipoDisparador.WEBHOOK,
        "tiene_saliente": any(p.get("tipo") == "webhook" for p in regla.pasos or []),
        "nav": navegacion(request, "reglas"),
    }
    return render(request, "djangom/automatizaciones/regla.html", contexto)


def _cambiar(request, pk: int, accion: str, hecho: str):
    regla = get_object_or_404(Regla, pk=pk)
    try:
        _ejecutar(request, accion, {"id": regla.pk})
    except acciones.ErrorDeAccion as error:
        return responder(request, _url(regla), error.mensaje, ok=False)
    return responder(request, _url(regla), f"«{regla.nombre}» {hecho}.")


@require_POST
@requiere(ADMINISTRAR)
def activar(request, pk):
    return _cambiar(request, pk, "automatizaciones.activar", "está activa")


@require_POST
@requiere(ADMINISTRAR)
def pausar(request, pk):
    return _cambiar(request, pk, "automatizaciones.pausar", "quedó en pausa")


@require_POST
@requiere(ADMINISTRAR)
def rotar(request, pk):
    regla = get_object_or_404(Regla, pk=pk)
    que = "saliente" if request.POST.get("que") == "saliente" else "entrante"
    try:
        hecho = _ejecutar(request, "automatizaciones.rotar_webhook", {"id": regla.pk, "que": que})
    except acciones.ErrorDeAccion as error:
        return responder(request, _url(regla), error.mensaje, ok=False)
    return _secretos(request, hecho.valor, getattr(hecho.valor, "secretos", None) or {})
