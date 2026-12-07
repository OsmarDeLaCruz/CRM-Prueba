"""Lo propio de Instagram que una persona o un agente dispara. Responder un DM sigue siendo de `bandeja`: aquí está el login,
conectar la cuenta, la respuesta privada y recuperar lo que falló. Toda función pública tiene su acción."""

from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction

from djangom.auditoria import Evento, registrar
from djangom.bandeja import salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    EstadoAdjunto,
    IdentidadDeCanal,
    Mensaje,
    base,
)
from djangom.meta import enrutador
from djangom.meta import servicios as meta_servicios
from djangom.meta.models import CuentaMeta

from . import login, perfiles, ruteo
from .apps import OBJETO, SLUG
from .models import ComentarioInstagram, hilo_de

ORIGEN = "canal_instagram"


def exigir_canal(bandeja: Bandeja) -> None:
    if bandeja.canal != SLUG:
        raise ValidationError("Esa bandeja no es de Instagram.")


def url_autorizacion(usuario, bandeja: Bandeja, redirect_uri: str) -> str:
    exigir_canal(bandeja)
    return login.url_de_autorizacion(bandeja, usuario, redirect_uri)


def conectar(usuario, bandeja: Bandeja, *, cuenta: str) -> Bandeja:
    """Liga la bandeja a la cuenta dueña del token y le pide a Meta sus webhooks. Lo que llegó antes de esa cuenta entra ahora.
    Exige vía «instagram» y `expira_en`: sin ellos, el token se vencería sin renovarse."""
    exigir_canal(bandeja)
    fila = CuentaMeta.objects.filter(clave=cuenta).first()
    if fila is None:
        raise ValidationError({"cuenta": "No hay una cuenta de Meta con esa clave."})
    if fila.renovacion != login.VIA or fila.expira_en is None:
        raise ValidationError({"cuenta": f"Esa cuenta necesita renovación «{login.VIA}» y su `expira_en`."})
    conexion = login.cliente(fila)
    datos = login.de_la_cuenta(conexion)
    ig_id, username = str(datos.get("user_id") or ""), str(datos.get("username") or "")
    if not ig_id.isdigit():
        raise ValidationError({"cuenta": "Meta no dijo de qué cuenta de Instagram es ese token."})
    if ruteo.bandeja_de_cuenta(ig_id) not in (None, bandeja):
        raise ValidationError({"cuenta": "Esa cuenta de Instagram ya está en otra bandeja activa."})
    login.suscribir(conexion, ig_id)
    CuentaMeta.objects.filter(pk=fila.pk).update(id_externo=ig_id)
    bandeja.config = {**bandeja.config, "ig_id": ig_id, "username": username}
    bandeja.credencial = cuenta
    bandeja.save(update_fields=["config", "credencial"])
    registrar(bandeja, usuario, Evento.CAMPO, {"ig_id": [None, ig_id], "credencial": [None, cuenta]}, origen=ORIGEN)
    transaction.on_commit(partial(enrutador.reenrutar_sin_destino, OBJETO), robust=True, using=base())
    return bandeja


def completar_login(usuario, bandeja: Bandeja, *, codigo: str, estado: str, redirect_uri: str, clave: str) -> Bandeja:
    """La vuelta del OAuth: canjea el código y conecta. Sobre una cuenta que ya existe, es su reautorización."""
    exigir_canal(bandeja)
    login.revisar_estado(estado, bandeja, usuario)
    fila = CuentaMeta.objects.filter(clave=clave).first()
    if fila is not None and fila.renovacion != login.VIA:
        raise ValidationError({"clave": "Esa clave ya la usa una cuenta que no es de Instagram."})
    token, expira_en = login.canjear_codigo(codigo, redirect_uri)
    if fila is None:
        meta_servicios.crear_cuenta(usuario, clave=clave, nombre=bandeja.nombre[:120], tipo="instagram", token=token,
                                    expira_en=expira_en, renovacion=login.VIA)  # fmt: skip
    else:
        meta_servicios.reemplazar_token(usuario, fila, token, expira_en)
    return conectar(usuario, bandeja, cuenta=clave)


def responder_en_privado(usuario, comentario: ComentarioInstagram, texto: str) -> Mensaje:
    """Por la bandeja, que bloquea la conversación y pregunta a `ventana`; el canal toma el candado al enviar."""
    conversacion = Conversacion.objects.filter(bandeja_id=comentario.bandeja_id, hilo_externo=hilo_de(comentario.id_externo)).first()
    if conversacion is None:
        raise ValidationError("Ese comentario todavía no tiene conversación.")
    return bandeja_servicios.responder(usuario, conversacion, texto)


def actualizar_perfil(usuario, identidad: IdentidadDeCanal) -> IdentidadDeCanal:
    exigir_canal(identidad.bandeja)
    antes = identidad.nombre_visible
    if perfiles.aplicar(identidad, perfiles.traer(identidad.bandeja, identidad.id_externo)):
        registrar(identidad, usuario, Evento.CAMPO, {"nombre_visible": [antes, identidad.nombre_visible]}, origen=ORIGEN)
    return identidad


def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje) -> AdjuntoDeMensaje:
    """Otra tanda para un medio cuya descarga se agotó, como tras una caída de red. Si la URL de CDN caducó, vuelve a fallar."""
    exigir_canal(fila.mensaje.bandeja)
    if fila.estado != EstadoAdjunto.FALLIDO:
        raise ValidationError("Solo se vuelve a bajar un adjunto cuya descarga falló.")
    AdjuntoDeMensaje.objects.filter(pk=fila.pk).update(estado=EstadoAdjunto.PENDIENTE, intentos=0, error="")
    fila.refresh_from_db()
    transaction.on_commit(partial(salida.programar_adjuntos, fila.mensaje_id), robust=True, using=base())
    return fila
