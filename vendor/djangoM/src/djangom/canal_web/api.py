"""La API pública del widget. Todo pasa por `publica`, que revisa en un orden que importa: lo barato y lo que no depende
del cuerpo va primero, y el cuerpo no se lee hasta que se conoce al visitante y se sabe que cabe. Solo un origen permitido
recibe encabezados CORS; un rechazo de origen no se le deja leer ni al navegador.

Sin cookies ni sesión: la credencial es un encabezado que otro sitio no puede poner, por eso no hace falta CSRF."""

import json
from functools import wraps

from django.core.exceptions import RequestDataTooBig, ValidationError
from django.http import FileResponse, HttpResponse, JsonResponse
from django.http.multipartparser import MultiPartParserError
from django.views.decorators.csrf import csrf_exempt

from djangom.bandeja.models import Bandeja
from djangom.conf import ajuste
from djangom.web.cuerpo import leer_cuerpo
from djangom.web.seguridad import ip_cliente
from djangom.web.vistas import id_entero

from . import publico, seguridad
from .canal import SLUG

SOBRA_MULTIPART = 64 * 1024


def _error(estado: int, codigo: str, mensaje: str = "", **encabezados) -> JsonResponse:
    return JsonResponse({"error": codigo, "mensaje": mensaje}, status=estado, headers=encabezados or None)


def _sin_guardar(respuesta):
    respuesta["Cache-Control"] = "no-store"
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta


def _con_cors(respuesta, origen: str):
    respuesta["Access-Control-Allow-Origin"] = origen
    respuesta["Access-Control-Expose-Headers"] = "Retry-After"
    respuesta["Vary"] = "Origin"
    return _sin_guardar(respuesta)


def _preflight(metodo: str, origen: str) -> HttpResponse:
    respuesta = HttpResponse(status=204)
    respuesta["Access-Control-Allow-Methods"] = f"{metodo}, OPTIONS"
    respuesta["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    respuesta["Access-Control-Max-Age"] = "600"
    return _con_cors(respuesta, origen)


def _ficha_de(request) -> str | None:
    """None si no vino. Solo del encabezado: en la URL acabaría en bitácoras y en el historial."""
    valor = request.headers.get("Authorization", "")
    if not valor:
        return None
    tipo, _, ficha = valor.partition(" ")
    return ficha.strip() if tipo.lower() == "bearer" else ""


def _longitud(request) -> int:
    """Lo que dice `Content-Length`; ausente o inválido cuenta como cero, y entonces `request.body` no lee de más."""
    try:
        return max(int(request.headers.get("Content-Length") or 0), 0)
    except ValueError:
        return 0


def _atender(vista, alcance: str, exige_ficha: bool, request, bandeja, origen: str, kwargs: dict):
    ip = ip_cliente(request) or "?"
    try:
        if espera := seguridad.espera_de_tasa(alcance, "ip", f"{bandeja.pk}:{ip}"):
            return _error(429, "tasa", "Demasiadas peticiones.", **{"Retry-After": str(espera)})
        ficha = _ficha_de(request)
        visitante = None
        if ficha is not None:
            visitante = seguridad.leer_ficha(bandeja, ficha)
            if publico.revocado(bandeja, visitante):
                raise seguridad.FichaInvalida
        elif exige_ficha:
            raise seguridad.FichaInvalida
        if visitante and (espera := seguridad.espera_de_tasa(alcance, "ficha", visitante)):
            return _error(429, "tasa", "Demasiadas peticiones.", **{"Retry-After": str(espera)})
        return vista(request, bandeja, visitante, origen, **kwargs)
    except seguridad.FichaInvalida:
        return _error(401, "ficha", "La sesión del chat ya no sirve.")
    except seguridad.TasaNoDisponible:
        return _error(503, "no_disponible", "El chat no está disponible por ahora.")
    except RequestDataTooBig:
        return _error(413, "tamano", "La petición es demasiado grande.")
    except MultiPartParserError:
        return _error(400, "formato", "Petición inválida.")
    except ValidationError as error:
        return _error(413 if error.error_list[0].code == "tamano" else 400, "invalido", "; ".join(error.messages))


def publica(alcance: str, metodo: str, *, exige_ficha: bool = True):
    def decorador(vista):
        @csrf_exempt
        @wraps(vista)
        def envuelta(request, clave, **kwargs):
            bandeja = Bandeja.objects.filter(clave=clave, activa=True, canal=SLUG).first()
            if bandeja is None:
                return _sin_guardar(_error(404, "no_encontrada"))
            origen = request.headers.get("Origin", "")
            if origen not in seguridad.origenes_de(bandeja):
                return _sin_guardar(_error(403, "origen"))
            if request.method == "OPTIONS":
                return _preflight(metodo, origen)
            if request.method != metodo:
                return _con_cors(_error(405, "metodo"), origen)
            return _con_cors(_atender(vista, alcance, exige_ficha, request, bandeja, origen, kwargs), origen)

        return envuelta

    return decorador


def _json(request) -> dict:
    if request.content_type != "application/json":
        raise ValidationError("Se espera JSON.", code="formato")
    maximo = int(ajuste("CANAL_WEB_MAX_CUERPO_KB", 64)) * 1024
    if _longitud(request) > maximo:
        raise ValidationError("La petición es demasiado grande.", code="tamano")
    try:
        datos = json.loads(leer_cuerpo(request, maximo))
    except (ValueError, RecursionError):
        raise ValidationError("JSON inválido.", code="formato") from None
    if not isinstance(datos, dict):
        raise ValidationError("JSON inválido.", code="formato")
    return datos


def _cadena(datos: dict, campo: str) -> str:
    valor = datos.get(campo, "")
    if not isinstance(valor, str):
        raise ValidationError(f"«{campo}» debe ser texto.", code="formato")
    return valor


@publica("abrir", "POST", exige_ficha=False)
def abrir(request, bandeja, visitante, origen):
    """Sin ficha, una nueva, sin escribir nada en la base. Con ficha buena, la misma: no se alarga la vida de una ficha,
    para que una robada no se pueda mantener viva."""
    ficha = _ficha_de(request) if visitante else seguridad.emitir_ficha(bandeja)
    return JsonResponse({"token": ficha, "reanudada": bool(visitante), "opciones": publico.opciones(bandeja)})


@publica("enviar", "POST")
def enviar(request, bandeja, visitante, origen):
    datos = _json(request)
    mensaje = publico.enviar(bandeja, visitante, texto=_cadena(datos, "texto"), correo=_cadena(datos, "correo"),
                             clave=_cadena(datos, "clave"), origen=origen)  # fmt: skip
    return JsonResponse({"mensaje": publico.a_publico(mensaje)}, status=201)


@publica("leer", "GET")
def mensajes(request, bandeja, visitante, origen):
    filas = publico.leer(bandeja, visitante, desde=id_entero(request.GET.get("desde")) or 0)
    return JsonResponse({"mensajes": filas})


@publica("archivo", "POST")
def archivo(request, bandeja, visitante, origen):
    if not publico.adjuntos_encendidos(bandeja):
        return _error(403, "adjuntos_apagados", "Este chat no recibe archivos.")
    if _longitud(request) > publico.max_bytes_archivo() + SOBRA_MULTIPART:
        raise ValidationError("El archivo es demasiado grande.", code="tamano")
    archivos = request.FILES.getlist("archivo")
    if len(archivos) != 1:
        raise ValidationError("Manda un archivo.", code="formato")
    mensaje = publico.subir(bandeja, visitante, archivos[0], texto=request.POST.get("texto", ""),
                            clave=request.POST.get("clave", ""), origen=origen)  # fmt: skip
    return JsonResponse({"mensaje": publico.a_publico(mensaje)}, status=201)


@publica("descarga", "GET")
def descarga(request, bandeja, visitante, origen, pk):
    """Siempre pasa por aquí y siempre como descarga: una URL firmada del storage abriría el archivo sin ficha, y una
    redirección a otro dominio perdería el encabezado."""
    fila = publico.archivo_de(bandeja, visitante, pk)
    if fila is None or not fila.archivo or not fila.archivo.storage.exists(fila.archivo.name):
        return _error(404, "no_encontrado")
    respuesta = FileResponse(fila.archivo.open("rb"), as_attachment=True, filename=fila.nombre, content_type=fila.mime)
    respuesta["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return respuesta
