"""Acciones del correo, con los permisos y el alcance de la bandeja: lo ajeno responde «no encontrado». Responder y
reintentar van por `bandeja.responder` y `bandeja.reintentar`; aquí solo lo propio del correo."""

from pydantic import Field

from djangom import contexto
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.adjuntos.acciones import ArchivoIn, _archivo
from djangom.bandeja import canales
from djangom.bandeja.acciones import ADMINISTRAR, EDITAR, VER, _contacto, _saliente, resumen_conversacion
from djangom.bandeja.models import Bandeja, Conversacion, Mensaje

from . import servicios
from .models import CorreoIgnorado, Supresion

SIN_ACCION = {
    "correo_de": "lo lee canal_correo.correo, que le agrega el HTML y revisa el alcance",
    "html_para_mostrar": "lo devuelve canal_correo.correo",
    "revision_de": "la devuelven canal_correo.correo y canal_correo.por_revisar",
}


class IdIn(Entrada):
    id: int


class DeBandejaIn(PaginaIn):
    id: int


def _resumen_supresion(s: Supresion) -> dict:
    return {
        "id": s.pk, "bandeja": s.bandeja_id, "direccion": s.direccion, "motivo": s.motivo, "detalle": s.detalle,
        "creada": s.creada.isoformat(), "contaminado": True,
    }  # fmt: skip


def _resumen_ignorado(i: CorreoIgnorado) -> dict:
    return {
        "id": i.pk, "bandeja": i.bandeja_id, "remitente": i.remitente, "asunto": i.asunto, "motivo": i.motivo,
        "detalle": i.detalle, "creado": i.creado.isoformat(), "contaminado": True,
    }  # fmt: skip


@accion("canal_correo.correo", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Mensaje)
def correo(usuario, m: Mensaje, datos: IdIn):
    """Lo propio del correo de un mensaje: asunto, HTML limpio, autenticación e incidencia. `html` va en un iframe sandbox."""
    contexto.contaminar()
    fila = servicios.correo_de(m)
    if fila is None:
        return {"id": m.pk, "es_correo": False, "contaminado": True}
    return {
        "id": m.pk, "es_correo": True, "asunto": fila.asunto, "message_id": fila.id_en_el_correo,
        "html": servicios.html_para_mostrar(m), "imagenes_bloqueadas": fila.imagenes_bloqueadas,
        "autenticacion": fila.autenticacion, "incidencia": fila.incidencia, "incidencia_detalle": fila.incidencia_detalle,
        "revision": servicios.revision_de(m.conversacion), "contaminado": True,
    }  # fmt: skip


@accion("canal_correo.por_revisar", permiso=VER, efecto=Efecto.LEE, entrada=DeBandejaIn, modelo=Bandeja,
        servicio=servicios.por_revisar)  # fmt: skip
def por_revisar(usuario, b: Bandeja, datos: DeBandejaIn):
    """Las conversaciones de correos sin autenticar, sin contacto y sin bot, con el motivo. Se ligan con
    `canal_correo.ligar_conversacion` o se descartan resolviéndolas con `bandeja.cambiar_estado`."""
    filas, pagina = paginar(servicios.por_revisar(b), datos)
    if filas:
        contexto.contaminar()
    return {"conversaciones": [{**resumen_conversacion(c, usuario), "revision": servicios.revision_de(c)} for c in filas],
            **pagina}  # fmt: skip


class LigarConversacionIn(Entrada):
    id: int = Field(description="La conversación en revisión.")
    contacto_id: int


@accion("canal_correo.ligar_conversacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=LigarConversacionIn,
        modelo=Conversacion, evento="canal_correo.conversacion_ligada", servicio=servicios.ligar_conversacion,
        solo_personas="Decir de quién es un correo sin autenticar le toca a una persona: un agente lo leería de quien lo falsificó.")  # fmt: skip
def ligar_conversacion(usuario, c: Conversacion, datos: LigarConversacionIn):
    """Liga una conversación en revisión a su contacto, y una persona la sigue. Solo esa conversación: el siguiente correo sin
    autenticar de esa dirección vuelve a revisión, y uno autenticado no hereda el contacto ni entra aquí."""
    hecha = servicios.ligar_conversacion(usuario, c, _contacto(usuario, datos.contacto_id))
    return {"id": hecha.pk, "identidad": hecha.identidad_id, "contacto": hecha.identidad.contacto_id, "con_bot": hecha.con_bot}


class IniciarCorreoIn(Entrada):
    id: int
    direccion: str = Field(min_length=3, max_length=254)
    asunto: str = Field(min_length=1, max_length=500)
    texto: str = Field("", max_length=100_000)
    archivos: list[ArchivoIn] = Field(default_factory=list, max_length=10)
    nombre: str = Field("", max_length=200)
    contacto_id: int | None = None


@accion("canal_correo.iniciar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IniciarCorreoIn, modelo=Bandeja,
        evento="canal_correo.iniciado", externa=True, errores=(canales.CanalDesconocido,),
        servicio=servicios.iniciar)  # fmt: skip
def iniciar(usuario, b: Bandeja, datos: IniciarCorreoIn):
    """Manda un correo nuevo, en su propia conversación. Sale al confirmar."""
    mensaje = servicios.iniciar(usuario, b, datos.direccion, asunto=datos.asunto, texto=datos.texto,
                                archivos=[_archivo(a) for a in datos.archivos], nombre=datos.nombre,
                                contacto=_contacto(usuario, datos.contacto_id))  # fmt: skip
    return _saliente(mensaje)


@accion("canal_correo.supresiones", permiso=VER, efecto=Efecto.LEE, entrada=DeBandejaIn, modelo=Bandeja)
def supresiones(usuario, b: Bandeja, datos: DeBandejaIn):
    """Las direcciones a las que no se le manda nada por esta bandeja, y por qué."""
    filas, pagina = paginar(Supresion.objects.filter(bandeja=b), datos)
    if filas:
        contexto.contaminar()  # el detalle de un rebote lo escribe el servidor del destinatario
    return {"supresiones": [_resumen_supresion(s) for s in filas], **pagina}


class SuprimirIn(Entrada):
    id: int
    direccion: str = Field(min_length=3, max_length=254)
    detalle: str = Field("", max_length=2000)


@accion("canal_correo.suprimir", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=SuprimirIn, modelo=Bandeja,
        evento="canal_correo.suprimida", servicio=servicios.suprimir)  # fmt: skip
def suprimir(usuario, b: Bandeja, datos: SuprimirIn):
    """Deja de mandarle a esa dirección por esta bandeja."""
    fila = servicios.suprimir(usuario, b, datos.direccion, datos.detalle)
    return {"id": fila.pk, "bandeja": fila.bandeja_id, "direccion": fila.direccion, "motivo": fila.motivo}


@accion("canal_correo.quitar_supresion", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=Supresion,
        evento="canal_correo.supresion_quitada", servicio=servicios.quitar_supresion)  # fmt: skip
def quitar_supresion(usuario, s: Supresion, datos: IdIn):
    """Vuelve a permitir esa dirección. Si Resend la tiene en su propia lista, hay que quitarla allá también."""
    direccion = s.direccion
    servicios.quitar_supresion(usuario, s)
    return {"direccion": direccion, "quitada": True}


@accion("canal_correo.ignorados", permiso=VER, efecto=Efecto.LEE, entrada=DeBandejaIn, modelo=Bandeja)
def ignorados(usuario, b: Bandeja, datos: DeBandejaIn):
    """Los correos que no abrieron conversación, con su motivo: autorrespuestas, listas y, si el CRM lo pide, DMARC fallido."""
    filas, pagina = paginar(CorreoIgnorado.objects.filter(bandeja=b), datos)
    if filas:
        contexto.contaminar()
    return {"ignorados": [_resumen_ignorado(i) for i in filas], **pagina}
