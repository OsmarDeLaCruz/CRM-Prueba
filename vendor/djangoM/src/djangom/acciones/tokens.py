"""Tokens de agente: la credencial con la que entran REST, la CLI y (después) MCP.

    token, valor = crear_token(ana, "Integración n8n", via="rest", caduca_dias=90,
                              alcance={"ver": ["ventas.*"], "mover": []})
    valor                                  # «dm_…»: se muestra una sola vez; en la base solo queda su sha256

    token = autenticar(valor, via="rest")  # TokenInvalido si no existe, caducó, se revocó o es de otra vía
    with usar_token(token):
        acciones.ejecutar("ventas.listar", token.usuario, {...})

Un token actúa como su usuario (persona o cuenta de servicio): pasa por su rol, por el alcance global y por el alcance
propio del token, que se intersecta con el global. Siempre caduca (ACCIONES_TOKEN_DIAS_MAX, 365). Ninguna vía de
agente crea tokens: los crea una persona en el CRM, o un script con acceso al servidor.

El sha256 basta como hash: el valor lleva 256 bits al azar, así que no hay diccionario que probar, y la búsqueda es
por igualdad en un índice único (sin comparar en Python, sin fuga por tiempo).
"""

import hashlib
import secrets
from contextlib import contextmanager
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import router, transaction
from django.utils import timezone

from djangom import contexto
from djangom.conf import ajuste

from . import alcance as alcance_
from .errores import FueraDeAlcance, TokenInvalido
from .models import Token, ViaDeToken

PREFIJO = "dm_"
LARGO_PREFIJO = 11  # «dm_» y 8 caracteres: basta para reconocerlo en una lista sin revelar el resto


def dias_max() -> int:
    return int(ajuste("ACCIONES_TOKEN_DIAS_MAX", 365))


def huella(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def crear_token(
    usuario, nombre: str, *, via: str, caduca_dias: int, alcance: dict | None = None, creado_por=None
) -> tuple[Token, str]:
    """Devuelve el token y su valor en claro, que no se vuelve a poder leer. ValidationError si algo no cuadra;
    FueraDeAlcance si la llamada entró por una vía de agente."""
    if contexto.actual().es_agente:
        raise FueraDeAlcance("Ningún agente crea tokens: los crea una persona en el CRM.")
    nombre = (nombre or "").strip()
    errores = {}
    if not nombre or len(nombre) > 100:
        errores["nombre"] = ["El nombre lleva de 1 a 100 caracteres."]
    if via not in ViaDeToken.values:
        errores["via"] = [f"Vía inválida: elige {', '.join(ViaDeToken.values)}."]
    if isinstance(caduca_dias, bool) or not isinstance(caduca_dias, int) or not 1 <= caduca_dias <= dias_max():
        errores["caduca_dias"] = [f"La caducidad va de 1 a {dias_max()} días."]
    if alcance is not None:
        try:
            alcance_.validar_propio(alcance, "alcance")
        except ImproperlyConfigured as error:
            errores["alcance"] = [str(error)]
    if not getattr(usuario, "is_active", False):
        errores["usuario"] = ["El usuario no está activo."]
    if errores:
        raise ValidationError(errores)
    valor = PREFIJO + secrets.token_urlsafe(32)
    with transaction.atomic(using=router.db_for_write(Token)):
        token = Token.objects.create(
            usuario=usuario, nombre=nombre, prefijo=valor[:LARGO_PREFIJO], hash=huella(valor), via=via, alcance=alcance,
            caduca_en=timezone.now() + timedelta(days=caduca_dias), creado_por=creado_por,
        )  # fmt: skip
    return token, valor


def autenticar(valor: str, via: str) -> Token:
    """El token vigente de ese valor y esa vía, con su usuario activo; si no, TokenInvalido sin decir por qué."""
    if not isinstance(valor, str) or not valor.startswith(PREFIJO) or len(valor) > 200:
        raise TokenInvalido("Token inválido.")
    ahora = timezone.now()
    token = (
        Token.objects.select_related("usuario")
        .filter(hash=huella(valor), via=via, revocado_en__isnull=True, caduca_en__gt=ahora)
        .first()
    )
    if token is None or not token.usuario.is_active:
        raise TokenInvalido("Token inválido.")
    # Un renglón escrito por llamada sería una escritura por cada lectura de un agente: basta al minuto.
    if token.ultimo_uso is None or token.ultimo_uso < ahora - timedelta(minutes=1):
        Token.objects.filter(pk=token.pk).update(ultimo_uso=ahora)
        token.ultimo_uso = ahora
    return token


def revocar(token: Token, por=None) -> Token:
    """Revocar es para siempre; revocar uno ya revocado no cambia la fecha."""
    Token.objects.filter(pk=token.pk, revocado_en__isnull=True).update(revocado_en=timezone.now(), revocado_por=por)
    token.refresh_from_db()
    return token


@contextmanager
def usar_token(token: Token):
    """El contexto de una llamada con este token: su vía, su id y su alcance propio."""
    with contexto.usar(via=token.via, token_id=str(token.pk), alcance=token.alcance) as ctx:
        yield ctx
