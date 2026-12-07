"""Acciones de Instagram, con los permisos y el alcance por bandeja de `bandeja`: lo ajeno responde «no encontrado». Para los DM
están `bandeja.responder` y `bandeja.opciones_de_envio`, que dice cómo está la ventana; `bandeja.ping` si la cuenta está viva.
El token se renueva con `meta.renovar_token`. Los comentarios los escribió un tercero: leerlos contamina el contexto."""

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, Secreto, accion, paginar
from djangom.bandeja import canales
from djangom.bandeja.apps import MODULO as BANDEJA
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, IdentidadDeCanal, Mensaje
from djangom.meta import graph, tokens
from djangom.periodo import periodo_y_aviso

from . import servicios
from .models import ComentarioInstagram, hilo_de

VER = f"{BANDEJA}.ver"
EDITAR = f"{BANDEJA}.editar"
ADMINISTRAR = f"{BANDEJA}.administrar"
ERRORES = (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida, ImproperlyConfigured)
URL_HTTPS = r"^https://[^\s]{1,2000}$"

SIN_ACCION = {
    "exigir_canal": "regla interna de cada acción de este módulo",
    "hilo_de": "arma un nombre de hilo: no hace nada que se pueda pedir",
}


def _resumen(c: ComentarioInstagram, mensajes: dict) -> dict:
    conversacion, texto = mensajes.get((c.bandeja_id, hilo_de(c.id_externo)), (None, ""))
    return {
        "id": c.pk, "bandeja": c.bandeja_id, "id_externo": c.id_externo, "autor": c.autor, "media_id": c.media_id,
        "producto": c.producto, "padre_id": c.padre_id, "en_vivo": c.en_vivo, "mencion": c.mencion,
        "comentado_en": c.comentado_en.isoformat(), "responder_antes_de": c.cierra_en.isoformat(),
        "respondido": c.respuesta_id is not None, "conversacion": conversacion, "texto": texto, "contaminado": True,
    }  # fmt: skip


def _mensajes_de(filas: list) -> dict:
    hilos = [hilo_de(c.id_externo) for c in filas]
    consulta = Mensaje.objects.filter(id_externo__in=hilos).values_list("bandeja_id", "id_externo", "conversacion_id", "cuerpo")
    return {(bandeja, hilo): (conversacion, cuerpo) for bandeja, hilo, conversacion, cuerpo in consulta}


class IdIn(Entrada):
    id: int


class UrlIn(Entrada):
    id: int = Field(description="La bandeja.")
    redirect_uri: str = Field(pattern=URL_HTTPS, description="Tal como está en el panel de Meta.")


class ConectarIn(Entrada):
    id: int = Field(description="La bandeja.")
    cuenta: str = Field(min_length=1, max_length=80, description="La clave de la cuenta de Meta con el token.")


class LoginIn(Entrada):
    id: int = Field(description="La bandeja.")
    codigo: Secreto = Field(min_length=1, max_length=2048, description="`code` de la redirección.")
    estado: str = Field(min_length=1, max_length=500, description="`state` de la redirección.")
    redirect_uri: str = Field(pattern=URL_HTTPS)
    clave: str = Field(min_length=1, max_length=80, pattern=r"^[-a-zA-Z0-9_]+$", description="La cuenta de Meta donde queda.")


class ComentariosIn(PeriodoIn, PaginaIn):
    bandeja: int | None = None
    sin_responder: bool = False
    mencion: bool | None = None


class PrivadaIn(Entrada):
    id: int = Field(description="El comentario.")
    texto: str = Field(min_length=1, max_length=1000)


@accion("canal_instagram.url_autorizacion", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=UrlIn, modelo=Bandeja,
        errores=ERRORES, servicio=servicios.url_autorizacion)  # fmt: skip
def url_autorizacion(usuario, b: Bandeja, datos: UrlIn):
    """La página de Instagram donde una persona autoriza la cuenta. La vuelta llega a `redirect_uri`, y es de un usuario y una
    bandeja: la completa quien la pidió, dentro de una hora."""
    return {"url": servicios.url_autorizacion(usuario, b, datos.redirect_uri)}


@accion("canal_instagram.completar_login", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=LoginIn, modelo=Bandeja,
        evento="canal_instagram.login_completado", externa=True, errores=ERRORES, servicio=servicios.completar_login)  # fmt: skip
def completar_login(usuario, b: Bandeja, datos: LoginIn):
    """Canjea el código por un token de 60 días, lo guarda cifrado y conecta la cuenta. También sirve para reautorizar."""
    hecha = servicios.completar_login(usuario, b, codigo=datos.codigo, estado=datos.estado, redirect_uri=datos.redirect_uri,
                                      clave=datos.clave)  # fmt: skip
    return {"id": hecha.pk, "config": hecha.config, "credencial": hecha.credencial}


@accion("canal_instagram.conectar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ConectarIn, modelo=Bandeja,
        evento="canal_instagram.conectada", externa=True, errores=ERRORES, servicio=servicios.conectar)  # fmt: skip
def conectar(usuario, b: Bandeja, datos: ConectarIn):
    """Liga la bandeja a la cuenta dueña del token y le pide a Meta sus webhooks. Lo mandado antes para esa cuenta entra ahora."""
    hecha = servicios.conectar(usuario, b, cuenta=datos.cuenta)
    return {"id": hecha.pk, "config": hecha.config, "credencial": hecha.credencial}


@accion("canal_instagram.comentarios", permiso=VER, efecto=Efecto.LEE, entrada=ComentariosIn)
def comentarios(usuario, datos: ComentariosIn):
    """Los comentarios de las bandejas que se ven, con su conversación y hasta cuándo se pueden responder en privado. Filtra por
    bandeja, sin responder, mención y periodo."""
    qs = permisos.visibles(usuario, ComentarioInstagram)
    if datos.bandeja is not None:
        qs = qs.filter(bandeja_id=datos.bandeja)
    if datos.sin_responder:
        qs = qs.filter(respuesta__isnull=True)
    if datos.mencion is not None:
        qs = qs.filter(mencion=datos.mencion)
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    if periodo is not None:
        qs = qs.filter(comentado_en__date__range=(periodo.desde, periodo.hasta))
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()
    mensajes = _mensajes_de(filas)
    return {**pagina, "aviso": aviso, "comentarios": [_resumen(c, mensajes) for c in filas]}


@accion("canal_instagram.responder_en_privado", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=PrivadaIn,
        modelo=ComentarioInstagram, evento="canal_instagram.respondido_en_privado", externa=True,
        errores=(canales.CanalDesconocido,), servicio=servicios.responder_en_privado,
        solo_personas="Meta admite una sola respuesta privada por comentario: la gasta una persona, no un agente.")  # fmt: skip
def responder_en_privado(usuario, c: ComentarioInstagram, datos: PrivadaIn):
    """Manda por DM la única respuesta privada que Instagram admite por comentario, dentro de 7 días. Solo una persona: tampoco
    por `bandeja.responder` puede un agente. Después, solo se le puede seguir escribiendo si la persona contesta, y eso ya llega
    como DM."""
    m = servicios.responder_en_privado(usuario, c, datos.texto)
    return {"id": m.pk, "conversacion": m.conversacion_id, "tipo": m.tipo, "estado": m.estado}


@accion("canal_instagram.actualizar_perfil", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=IdentidadDeCanal,
        evento="canal_instagram.perfil_actualizado", externa=True, errores=ERRORES,
        servicio=servicios.actualizar_perfil)  # fmt: skip
def actualizar_perfil(usuario, i: IdentidadDeCanal, datos: IdIn):
    """Trae de Meta el nombre de esta persona. Solo funciona si ya le escribió a la cuenta; quien solo comentó da error."""
    contexto.contaminar()
    hecha = servicios.actualizar_perfil(usuario, i)
    return {"id": hecha.pk, "nombre_visible": hecha.nombre_visible, "contaminado": True}


@accion("canal_instagram.redescargar_adjunto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=AdjuntoDeMensaje,
        evento="canal_instagram.adjunto_redescargado", externa=True, servicio=servicios.redescargar_adjunto)  # fmt: skip
def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje, datos: IdIn):
    """Vuelve a intentar un medio cuya descarga se agotó."""
    hecha = servicios.redescargar_adjunto(usuario, fila)
    return {"id": hecha.pk, "estado": hecha.estado, "intentos": hecha.intentos}
