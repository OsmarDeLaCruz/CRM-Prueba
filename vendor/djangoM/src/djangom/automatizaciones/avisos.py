"""El paso «notificar»: un Aviso por persona activa y, con `correo`, un correo a quien tenga dirección.

Los avisos de un paso se crean juntos, en una transacción. Al reintentar, la ejecución sigue desde el paso que falló:
un «notificar» que ya terminó no vuelve a avisar.
Un correo que no sale no hace fallar el paso (el aviso ya quedó): se anota en el log y en `correos_fallidos`.
"""

import logging

from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage, get_connection
from django.db import transaction

from djangom import permisos

from .condiciones import ErrorDeRegla, sustituir
from .esquema import enlace_valido
from .models import Aviso

log = logging.getLogger(__name__)

DESTINATARIOS_MAX = 200


def destinatarios(usuarios: list[int], rol: str | None) -> list:
    """Las personas activas de `usuarios` y del rol (el auth.Group que lo guarda), sin repetir, hasta el tope."""
    modelo = get_user_model()
    filtro = modelo.objects.filter(is_active=True)
    personas = {u.pk: u for u in filtro.filter(pk__in=usuarios)} if usuarios else {}
    if rol:
        definicion = permisos.registro.roles.get(rol)
        if definicion is None:
            raise ErrorDeRegla(f"El rol {rol!r} no está registrado.")
        for u in filtro.filter(groups__name=definicion.nombre):
            personas.setdefault(u.pk, u)
    return [personas[pk] for pk in sorted(personas)][:DESTINATARIOS_MAX]


def _enviar(ejecucion, titulo: str, cuerpo: str, personas: list) -> tuple[int, int]:
    """(enviados, fallidos) por una sola conexión al servidor de correo, un mensaje por persona: que falle uno no
    tumba a los demás. Banco de carga 2026-10-31: send_mail por persona abría hasta 200 conexiones SMTP en serie.
    El aviso ya está guardado: un servidor de correo caído no deshace el paso."""
    if not personas:
        return 0, 0
    conexion = get_connection()
    try:
        conexion.open()
    except Exception:
        log.exception("Aviso de la ejecución %s: no se pudo abrir el servidor de correo", ejecucion.pk)
        return 0, len(personas)
    enviados = fallidos = 0
    try:
        for persona in personas:
            try:
                enviados += conexion.send_messages([EmailMessage(titulo, cuerpo, None, [persona.email])]) or 0
            except Exception:
                fallidos += 1
                log.exception("Aviso de la ejecución %s: no salió el correo a %s", ejecucion.pk, persona.pk)
                _reconectar(conexion)
    finally:
        conexion.close()
    return enviados, fallidos


def _reconectar(conexion) -> None:
    """Consejo 2026-10-31: si el servidor cortó a media lista (SMTPServerDisconnected), la conexión queda muerta y
    todos los siguientes fallaban. Se cierra y se vuelve a abrir; si no abre, send_messages lo intenta por mensaje."""
    try:
        conexion.close()
    except Exception:
        log.debug("No se pudo cerrar la conexión de correo", exc_info=True)
    try:
        conexion.open()
    except Exception:
        log.debug("No se pudo reabrir la conexión de correo", exc_info=True)


def notificar(ejecucion, paso: dict, variables: dict) -> dict:
    """Lanza ErrorDeRegla si una variable no existe, el rol no está o el enlace ya sustituido no es válido."""
    titulo = str(sustituir(paso.get("titulo", ""), variables))[:200]
    texto = str(sustituir(paso.get("texto", ""), variables))[:4000]
    enlace = str(sustituir(paso.get("enlace", ""), variables))[:500]
    if enlace and not enlace_valido(enlace):
        raise ErrorDeRegla("El enlace ya sustituido no es una ruta del CRM ni una URL https.")
    personas = destinatarios(paso.get("usuarios") or [], paso.get("rol"))
    with transaction.atomic():
        avisos = Aviso.objects.bulk_create(
            Aviso(usuario=u, titulo=titulo, texto=texto, enlace=enlace, ejecucion=ejecucion) for u in personas
        )
    correos = fallidos = 0
    if paso.get("correo"):
        cuerpo = f"{texto}\n\n{enlace}".strip() if enlace else texto
        correos, fallidos = _enviar(ejecucion, titulo, cuerpo, [p for p in personas if p.email])
    return {"avisos": len(avisos), "usuarios": [u.pk for u in personas], "correos": correos,
            "correos_fallidos": fallidos}  # fmt: skip
