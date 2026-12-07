"""Vistas de firmas: la página de firmar un registro y la verificación pública por token.

`firmar` pide el permiso del módulo (DJANGOM["FIRMAS_MODULO"], «firmas»: ver para abrir, editar para firmar), el mismo
nivel en el módulo del modelo dueño y el registro visible para el usuario; lo ajeno responde 404. Solo se firma sobre
los modelos de DJANGOM["FIRMAS_MODELOS"]. Firma por `acciones.ejecutar("firmas.firmar")`.

`verificar` no pide sesión y solo muestra rol, nombre de quien firmó, fecha, si el contenido sigue igual y si la firma
fue reemplazada: nada del registro ni la ubicación. Tiene tope por IP (FIRMAS_VERIFICAR_POR_MINUTO, 30) en la caché,
con la misma ventana por minuto de djangom.canal_web; el token es de 256 bits y no se puede recorrer. El tope solo
sirve con la IP real (WEB_PROXIES_DE_CONFIANZA detrás de un proxy) y una caché compartida entre workers
(djangom_firmas.W001).
"""

import hashlib
import time
from functools import wraps

from django.contrib.auth.decorators import login_not_required
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from djangom import acciones, permisos
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste
from djangom.permisos.vistas import revisar
from djangom.web.seguridad import ip_cliente
from djangom.web.vistas import errores_de, responder

from . import servicios
from .forms import FirmarForm

VENTANA_SEGUNDOS = 60
PLANTILLA = "djangom/firmas/pagina.html"


def con_permiso(nivel: str):
    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            respuesta = revisar(request, f"{servicios.modulo()}.{nivel}")
            return respuesta if respuesta is not None else vista(request, *args, **kwargs)

        return envoltura

    return decorador


def url_de(objeto, rol: str | None = None) -> str:
    """La página de firmar el registro; con `rol`, ya fijo en ese rol."""
    ct = ContentType.objects.get_for_model(objeto)
    url = reverse("djangom_firmas:firmar", args=[ct.pk, clave(objeto)])
    return f"{url}?rol={rol}" if rol else url


def _dueno(request, ct_id: int, oid: str, nivel: str):
    try:
        ct = ContentType.objects.get_for_id(ct_id)
    except ContentType.DoesNotExist:
        raise Http404("Registro no encontrado") from None
    modelo = servicios.modelo_permitido(ct)
    if modelo is None or not servicios.llega_al_dueno(request.user, modelo, nivel):
        raise Http404("Registro no encontrado")
    try:
        pk = modelo._meta.pk.to_python(oid)
    except ValidationError:
        raise Http404("Registro no encontrado") from None
    return permisos.obtener(request.user, modelo, pk=pk)


def _contexto(request, objeto, form, rol: str | None = None) -> dict:
    """`puede_firmar` oculta el formulario sin permiso o si FIRMAS_PUEDE_FIRMAR lo niega; en ese caso `aviso_firmas`
    dice por qué (a quien no tiene permiso no se le explica nada)."""
    con_permiso = permisos.puede(request.user, f"{servicios.modulo()}.editar") and servicios.llega_al_dueno(
        request.user, type(objeto), "editar"
    )
    admite = con_permiso and servicios.puede_firmar(request.user, objeto, rol)
    return {
        "objeto": objeto,
        "form": form,
        "firmas": servicios.firmas_de(objeto).select_related("capturada_por"),
        "puede_firmar": admite,
        "aviso_firmas": servicios.NO_ADMITE if con_permiso and not admite else "",
        "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"),
    }


def _admite(request, objeto):
    """El formulario solo ofrece los roles que FIRMAS_PUEDE_FIRMAR deja firmar; el servicio lo vuelve a revisar bajo
    candado al guardar."""
    return lambda rol: servicios.puede_firmar(request.user, objeto, rol)


@require_http_methods(["GET", "HEAD", "POST"])
@con_permiso("ver")
def firmar(request, ct: int, oid: str):
    """GET: las firmas vigentes y el formulario. POST: firma (pide editar). `?rol=` fija el rol."""
    rol = request.GET.get("rol") or None
    if rol is not None and rol not in servicios.roles():
        raise Http404("Rol no encontrado")
    if request.method != "POST":
        objeto = _dueno(request, ct, oid, "ver")
        form = FirmarForm(rol=rol, admite=_admite(request, objeto))
        return render(request, PLANTILLA, _contexto(request, objeto, form, rol))
    respuesta = revisar(request, f"{servicios.modulo()}.editar")
    if respuesta is not None:
        return respuesta
    objeto = _dueno(request, ct, oid, "editar")
    destino = url_de(objeto, rol)
    form = FirmarForm(request.POST, rol=rol, admite=_admite(request, objeto))
    if not form.is_valid():
        return responder(
            request, destino, errores_de(form), ok=False, form=form, plantilla=PLANTILLA,
            contexto=_contexto(request, objeto, form, rol),
        )  # fmt: skip
    datos = form.cleaned_data
    try:
        hecho = acciones.ejecutar(
            "firmas.firmar",
            request.user,
            {
                "objeto": servicios.ref_de(objeto),
                "rol": datos["rol"],
                "nombre": datos["nombre"],
                "trazo": request.POST.get("trazo", ""),
                "ip": ip_cliente(request),
                "user_agent": request.headers.get("User-Agent", ""),
            },
        )
    except acciones.ErrorDeAccion as error:
        if error.validacion is not None and hasattr(error.validacion, "error_dict"):
            for campo, lista in error.validacion.error_dict.items():
                form.add_error(campo if campo in form.fields else None, lista)
        else:
            form.add_error(None, error.mensaje)
        return responder(
            request, destino, error.mensaje, ok=False, form=form, plantilla=PLANTILLA,
            contexto=_contexto(request, objeto, form, rol),
        )  # fmt: skip
    firma = hecho.valor
    return responder(
        request, destino, f"Firma de {firma.nombre} guardada.", datos={"id": firma.pk, "token": firma.token}
    )


def _espera(request) -> int | None:
    """Cuenta una consulta de verificación de esta IP; los segundos por esperar si pasó del tope, o None."""
    tope = int(ajuste("FIRMAS_VERIFICAR_POR_MINUTO", 30))
    ahora = time.time()
    huella = hashlib.sha256(ip_cliente(request).encode()).hexdigest()[:32]
    llave = f"djangom_firmas_verificar:{huella}:{int(ahora // VENTANA_SEGUNDOS)}"
    cache.add(llave, 0, timeout=VENTANA_SEGUNDOS * 2)
    try:
        cuenta = cache.incr(llave)
    except ValueError:  # la llave salió de la caché entre add e incr
        cache.set(llave, 1, timeout=VENTANA_SEGUNDOS * 2)
        cuenta = 1
    return None if cuenta <= tope else int(VENTANA_SEGUNDOS - ahora % VENTANA_SEGUNDOS) + 1


@login_not_required
@never_cache
@require_safe
def verificar(request, token: str):
    """El token viaja en la URL: ninguna respuesta (tampoco la 404 ni la 429) lo deja salir en el Referer ni se indexa."""
    respuesta = _verificar(request, token)
    respuesta["X-Robots-Tag"] = "noindex"
    respuesta["Referrer-Policy"] = "no-referrer"
    return respuesta


def _verificar(request, token: str):
    espera = _espera(request)
    if espera is not None:
        respuesta = render(request, "djangom/firmas/verificar.html", {"estado": "tope"}, status=429)
        respuesta["Retry-After"] = str(espera)
        return respuesta
    firma = servicios.por_token(token)
    if firma is None:
        return render(request, "djangom/firmas/verificar.html", {"estado": "no_existe"}, status=404)
    resultado = servicios.verificar(firma)
    contexto = {
        "estado": "existe",
        "rol": servicios.etiqueta_rol(firma.rol),
        "nombre": firma.nombre,
        "fecha": firma.recibida_en,
        "coincide": resultado.coincide,
        "reemplazada": resultado.reemplazada,
    }
    return render(request, "djangom/firmas/verificar.html", contexto)
