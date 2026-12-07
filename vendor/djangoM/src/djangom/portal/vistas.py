"""Pantallas del cliente. Toda vista lleva `publica` o `de_portal`; una prueba recorre urls.py para que ninguna se salte.

Sin `messages`: guarda en la sesión del CRM, y el portal no comparte nada con ella. Los formularios no devuelven lo
escrito: el cuerpo de un intento fallido es el mismo para cualquier correo.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from djangom.adjuntos.descarga import servir
from djangom.adjuntos.servicios import ArchivoRechazado
from djangom.periodo import periodo_y_aviso
from djangom.web.vistas import paginar

from . import cliente, recursos, sesion
from .formularios import ContrasenaForm, EntrarForm, RecuperarForm, SolicitudForm, SubirForm
from .seguridad import de_portal, plantilla_base, publica

POR_PAGINA = 25
NO_COINCIDE = "El correo o la contraseña no coinciden."
BLOQUEADA = "Demasiados intentos. Espera unos minutos y vuelve a intentar."


def _base(request, **contexto) -> dict:
    cuenta = getattr(request, "cuenta_portal", None)
    secciones = []
    if cuenta is not None:
        for r in recursos.todos():
            url = reverse(r.pantalla) if r.pantalla else reverse("djangom_portal:recurso", args=[r.clave])
            secciones.append({"clave": r.clave, "nombre": r.nombre, "url": url})
    return {"plantilla_base": plantilla_base(), "cuenta": cuenta, "secciones": secciones, **contexto}


@publica
@require_http_methods(["GET", "POST"])
def entrar(request):
    """Nunca hay `next`: una cuenta siempre llega al inicio del portal y no hay redirección abierta que abusar."""
    if sesion.cuenta_de(request) is not None:
        return redirect("djangom_portal:inicio")
    error, estado = "", 200
    if request.method == "POST":
        form = EntrarForm(request.POST)
        error = NO_COINCIDE
        if form.is_valid():
            try:
                cuenta = cliente.entrar(request, form.cleaned_data["correo"], form.cleaned_data["contrasena"])
            except cliente.Bloqueada:
                error, estado = BLOQUEADA, 429
            else:
                if cuenta is not None:
                    respuesta = redirect("djangom_portal:inicio")
                    sesion.abrir(respuesta, cuenta)
                    return respuesta
    contexto = _base(request, error=error, listo=request.GET.get("listo") == "1")
    return render(request, "djangom/portal/entrar.html", contexto, status=estado)


@publica
@require_http_methods(["GET", "POST"])
def recuperar(request):
    """La misma pantalla exista o no el correo, y aunque el formulario venga mal."""
    enviado = False
    if request.method == "POST":
        enviado = True
        form = RecuperarForm(request.POST)
        if form.is_valid():
            cliente.solicitar_recuperacion(request, form.cleaned_data["correo"])
    return render(request, "djangom/portal/recuperar.html", _base(request, enviado=enviado))


def _enlace_invalido(request, estado: int = 404):
    return render(request, "djangom/portal/enlace_invalido.html", _base(request), status=estado)


@publica
@require_http_methods(["GET", "POST"])
def enlace(request, token: str):
    """Reusado, vencido, alterado o de una cuenta revocada: la misma pantalla. El GET no gasta el enlace."""
    if cliente.enlaces_bloqueados(request):
        return _enlace_invalido(request, 429)
    if not cliente.enlace_valido(request, token):
        return _enlace_invalido(request)
    errores, estado = [], 200
    if request.method == "POST":
        form = ContrasenaForm(request.POST)
        if form.is_valid():
            try:
                if not cliente.definir_contrasena(request, token, form.cleaned_data["contrasena"]):
                    return _enlace_invalido(request)
            except ValidationError as error:
                errores, estado = error.messages, 422
            else:
                return redirect(reverse("djangom_portal:entrar") + "?listo=1")
        else:
            errores, estado = [e for lista in form.errors.values() for e in lista], 422
    return render(request, "djangom/portal/contrasena.html", _base(request, errores=errores), status=estado)


@de_portal
@require_POST
def salir(request):
    respuesta = redirect("djangom_portal:entrar")
    cliente.salir(request, request.cuenta_portal, respuesta)
    return respuesta


@de_portal
@require_safe
def inicio(request):
    return render(request, "djangom/portal/inicio.html", _base(request))


def _filas(objetos, campos) -> list[dict]:
    return [{"pk": getattr(o, "pk", None), "celdas": recursos.proyectar(o, campos)} for o in objetos]


def _en_periodo(request, recurso, qs):
    """Mes específico o rango (djangom.periodo); sin periodo, todo lo del contacto."""
    if not recurso.campo_fecha:
        return qs, None, ""
    periodo, aviso = periodo_y_aviso(request.GET, timezone.localdate(), defecto=None)
    if periodo is None:
        return qs, None, aviso
    es_momento = isinstance(qs.model._meta.get_field(recurso.campo_fecha), models.DateTimeField)
    filtro = f"{recurso.campo_fecha}__date__range" if es_momento else f"{recurso.campo_fecha}__range"
    return qs.filter(**{filtro: (periodo.desde, periodo.hasta)}), periodo, aviso


def _listado(request, recurso) -> dict:
    cuenta = request.cuenta_portal
    contexto = {"recurso": recurso, "columnas": [c[0] for c in recurso.campos], "pagina": None, "periodo": None}
    if recurso.modelo is None:
        contexto["filas"] = _filas(recurso.filas(cuenta.contacto), recurso.campos)
        return contexto
    qs, periodo, aviso = _en_periodo(request, recurso, recursos.consulta(recurso, cuenta))
    pagina = paginar(request, qs, POR_PAGINA)
    contexto.update(pagina=pagina, periodo=periodo, aviso_periodo=aviso, filas=_filas(pagina, recurso.campos),
                    con_periodo=bool(recurso.campo_fecha))  # fmt: skip
    return contexto


@de_portal
@require_safe
def recurso(request, clave: str):
    elegido = recursos.exigir(clave)
    return render(request, "djangom/portal/recurso.html", _base(request, **_listado(request, elegido)))


@de_portal
@require_safe
def detalle(request, clave: str, pk: str):
    elegido = recursos.exigir(clave)
    objeto = recursos.obtener(elegido, request.cuenta_portal, pk)
    contexto = _base(
        request, recurso=elegido, celdas=recursos.proyectar(objeto, elegido.campos_detalle),
        adjuntos=cliente.adjuntos_visibles_de(objeto),
    )  # fmt: skip
    return render(request, "djangom/portal/detalle.html", contexto)


@de_portal
@require_safe
def descargar(request, pk: int):
    """Siempre como descarga: nada que subió alguien se abre dentro del dominio del portal. La respuesta la arma
    djangom.adjuntos, y el permiso sale de la cuenta, nunca del módulo «adjuntos»."""
    adjunto = cliente.adjunto_descargable(request.cuenta_portal, pk)
    respuesta = servir(adjunto, descargar=True)
    cliente.anotar_descarga(request, request.cuenta_portal, adjunto)
    return respuesta


def _pantalla_documentos(request, **extra):
    recursos.exigir("documentos")
    cuenta = request.cuenta_portal
    contexto = _base(
        request, filas=cliente.documentos_de(cuenta), adjuntos=cliente.adjuntos_visibles_de(cuenta.contacto), **extra
    )
    return render(request, "djangom/portal/documentos.html", contexto, status=422 if extra.get("error") else 200)


@de_portal
@require_safe
def documentos(request):
    return _pantalla_documentos(request)


@de_portal
@require_POST
def subir(request):
    recursos.exigir("documentos")
    form = SubirForm(request.POST, request.FILES)
    if not form.is_valid():
        return _pantalla_documentos(request, error="Elige el documento y el archivo.")
    try:
        cliente.subir_documento(request, request.cuenta_portal, form.cleaned_data["tipo"], form.cleaned_data["archivo"])
    except (ArchivoRechazado, cliente.Excedida) as error:
        return _pantalla_documentos(request, error=error.messages[0])
    return redirect("djangom_portal:documentos")


@de_portal
@require_http_methods(["GET", "POST"])
def solicitudes(request):
    elegido = recursos.exigir("solicitudes")
    error = ""
    if request.method == "POST":
        form = SolicitudForm(request.POST)
        if form.is_valid():
            try:
                cliente.crear_solicitud(request, request.cuenta_portal, form.cleaned_data["asunto"],
                                        form.cleaned_data["detalle"])  # fmt: skip
            except ValidationError as excepcion:
                error = excepcion.messages[0]
            else:
                return redirect("djangom_portal:solicitudes")
        else:
            error = "Escribe qué necesitas, en menos de 5000 caracteres."
    contexto = _base(request, error=error, **_listado(request, elegido))
    return render(request, "djangom/portal/solicitudes.html", contexto, status=422 if error else 200)
