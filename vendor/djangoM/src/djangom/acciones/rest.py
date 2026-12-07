"""Adaptador REST: el catálogo y el ejecutor detrás de `Authorization: Bearer <token>`, por la vía "rest".

    GET  catalogo/            -> {"acciones": [{nombre, efecto, permiso, version, descripcion, esquema}]}
    POST <nombre>/            <- {"datos": {...}, "simular": false, "clave_idempotencia": "", "confirmacion": null}
                              -> {"resultado": "ok"|"simulada"|"repetida", "ejecucion": id, "salida": ...}

Sin sesión ni CSRF: solo el token, que tiene que ser de vía "rest". El catálogo trae solo lo que el token puede ejecutar
(rol de su usuario, alcance global y alcance propio). Un error responde {"error": <tipo>, "mensaje", "errores"} y, en
428, "confirmacion": el id que una persona aprueba en el CRM antes de repetir la llamada con él.
"""

import json

from django.contrib.auth.decorators import login_not_required
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from djangom.web.cuerpo import leer_cuerpo

from . import errores as e
from .ejecutor import catalogo as catalogo_de
from .ejecutor import ejecutar as ejecutar_accion
from .tokens import autenticar, usar_token

# El orden importa: una subclase antes que su base (LimiteDeTasa es un TopeExcedido).
CODIGOS = (
    (e.EntradaInvalida, 400),
    (e.NoSimulable, 400),
    (e.SinPermiso, 403),
    (e.FueraDeAlcance, 403),
    (e.LimiteDeTasa, 429),
    (e.TopeExcedido, 403),
    (e.AccionDesconocida, 404),
    (e.NoEncontrado, 404),
    (e.ClaveEnConflicto, 409),
    (e.EnCurso, 409),
    (e.ReglaDeNegocio, 409),
    (e.ConfirmacionInvalida, 409),
    (e.RequiereConfirmacion, 428),
    (e.TokenInvalido, 401),
)


def codigo_de(error: e.ErrorDeAccion) -> int:
    return next((codigo for tipo, codigo in CODIGOS if isinstance(error, tipo)), 400)


def _error(error: e.ErrorDeAccion) -> JsonResponse:
    cuerpo = {"error": type(error).__name__, "mensaje": error.mensaje, "errores": error.errores}
    if isinstance(error, e.RequiereConfirmacion):
        cuerpo["confirmacion"] = error.confirmacion
    respuesta = JsonResponse(cuerpo, status=codigo_de(error))
    if isinstance(error, e.TokenInvalido):
        respuesta["WWW-Authenticate"] = 'Bearer realm="djangom"'
    return respuesta


def _token(request):
    tipo, _, valor = request.headers.get("Authorization", "").partition(" ")
    if tipo.lower() != "bearer" or not valor.strip():
        raise e.TokenInvalido("Falta el token: Authorization: Bearer <token>.")
    return autenticar(valor.strip(), via="rest")


@csrf_exempt
@login_not_required
@require_GET
def catalogo(request):
    try:
        token = _token(request)
    except e.TokenInvalido as error:
        return _error(error)
    with usar_token(token):
        lista = catalogo_de(token.usuario)
    filas = [
        {"nombre": a.nombre, "efecto": a.efecto.value, "permiso": a.permiso, "version": a.version,
         "descripcion": a.descripcion, "esquema": a.esquema()}
        for a in lista
    ]  # fmt: skip
    return JsonResponse({"acciones": filas})


@csrf_exempt
@login_not_required
@require_POST
def ejecutar(request, nombre: str):
    try:
        token = _token(request)
    except e.TokenInvalido as error:
        return _error(error)
    try:
        cuerpo = json.loads(leer_cuerpo(request) or b"{}")
    except (ValueError, UnicodeDecodeError):
        return _error(e.EntradaInvalida("El cuerpo no es JSON."))
    if not isinstance(cuerpo, dict):
        cuerpo = {"datos": None}
    confirmacion = cuerpo.get("confirmacion")
    if (
        set(cuerpo) - {"datos", "simular", "clave_idempotencia", "confirmacion"}
        or not isinstance(cuerpo.get("datos", {}), dict)
        or not isinstance(cuerpo.get("simular", False), bool)
        or not isinstance(cuerpo.get("clave_idempotencia", ""), str)
        or not (confirmacion is None or (isinstance(confirmacion, int) and not isinstance(confirmacion, bool)))
    ):
        return _error(
            e.EntradaInvalida(
                'El cuerpo es {"datos": {...}, "simular": bool, "clave_idempotencia": str, "confirmacion": id}.'
            )
        )
    with usar_token(token):
        try:
            hecho = ejecutar_accion(
                nombre, token.usuario, cuerpo.get("datos") or {}, simular=cuerpo.get("simular", False),
                clave_idempotencia=cuerpo.get("clave_idempotencia", ""), confirmacion=confirmacion,
            )  # fmt: skip
        except e.ErrorDeAccion as error:
            return _error(error)
    estado = "simulada" if hecho.simulada else ("repetida" if hecho.repetida else "ok")
    return JsonResponse({"resultado": estado, "ejecucion": hecho.ejecucion, "salida": hecho.salida})
