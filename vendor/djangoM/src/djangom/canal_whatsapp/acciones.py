"""Acciones de WhatsApp, con los permisos y el alcance por bandeja de `bandeja`: lo ajeno responde «no encontrado». Para
texto y archivos están `bandeja.responder` e `.iniciar`; `bandeja.opciones_de_envio` dice cómo está la ventana y
`bandeja.ping` si el número está vivo.

Las plantillas las escribe el negocio, así que leerlas no contamina el contexto."""

from django.core.exceptions import ImproperlyConfigured
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.bandeja.apps import MODULO as BANDEJA
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Conversacion
from djangom.meta import graph, tokens

from . import plantillas, servicios

VER = f"{BANDEJA}.ver"
EDITAR = f"{BANDEJA}.editar"
ADMINISTRAR = f"{BANDEJA}.administrar"
ERRORES = (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida, ImproperlyConfigured)

SIN_ACCION = {
    "exigir_canal": "regla interna de cada acción de este módulo",
}


def _saliente(m) -> dict:
    return {"id": m.pk, "conversacion": m.conversacion_id, "tipo": m.tipo, "estado": m.estado}


class ConectarIn(Entrada):
    id: int = Field(description="La bandeja.")
    phone_number_id: str = Field(pattern=r"^\d{1,64}$")
    waba_id: str = Field(pattern=r"^\d{1,64}$")
    cuenta: str = Field(min_length=1, max_length=80, description="La clave de la cuenta de Meta con el token.")


class IdIn(Entrada):
    id: int


class PlantillasIn(PaginaIn):
    id: int = Field(description="La bandeja.")
    estado: str | None = Field(None, max_length=30, description="Como lo dice Meta: APPROVED, PAUSED, REJECTED…")
    nombre: str | None = Field(None, max_length=200)


class EnviarPlantillaIn(Entrada):
    id: int = Field(description="La conversación.")
    nombre: str = Field(min_length=1, max_length=200)
    idioma: str = Field("", max_length=20)
    variables: dict = Field(default_factory=dict, description="Por nombre o por posición («1»); {\"encabezado\": {...}}.")


class IniciarPlantillaIn(Entrada):
    id: int = Field(description="La bandeja.")
    destino: str = Field(min_length=1, max_length=255, description="Teléfono con código de país, o BSUID.")
    nombre: str = Field(min_length=1, max_length=200)
    idioma: str = Field("", max_length=20)
    variables: dict = Field(default_factory=dict)
    nombre_visible: str = Field("", max_length=200)


@accion("canal_whatsapp.conectar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ConectarIn, modelo=Bandeja,
        evento="canal_whatsapp.conectada", servicio=servicios.conectar)  # fmt: skip
def conectar(usuario, b: Bandeja, datos: ConectarIn):
    """Liga la bandeja a su número, su WABA y su token. Lo que Meta mandó antes para ese número entra ahora."""
    hecha = servicios.conectar(usuario, b, phone_number_id=datos.phone_number_id, waba_id=datos.waba_id, cuenta=datos.cuenta)
    return {"id": hecha.pk, "config": hecha.config, "credencial": hecha.credencial}


@accion("canal_whatsapp.plantillas", permiso=VER, efecto=Efecto.LEE, entrada=PlantillasIn, modelo=Bandeja)
def lista_plantillas(usuario, b: Bandeja, datos: PlantillasIn):
    """Las plantillas de la WABA de esta bandeja, con lo que piden. Solo APPROVED se puede enviar."""
    servicios.exigir_canal(b)
    qs = plantillas.de_bandeja(b)
    if datos.estado:
        qs = qs.filter(estado=datos.estado)
    if datos.nombre:
        qs = qs.filter(nombre=datos.nombre)
    filas, pagina = paginar(qs, datos)
    return {**pagina, "plantillas": [plantillas.resumen(f) for f in filas]}


@accion("canal_whatsapp.sincronizar_plantillas", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn,
        modelo=Bandeja, evento="canal_whatsapp.plantillas_sincronizadas", externa=True, errores=ERRORES,
        servicio=servicios.sincronizar_plantillas)  # fmt: skip
def sincronizar_plantillas(usuario, b: Bandeja, datos: IdIn):
    """Trae la lista completa de Meta. Lo que ya no aparece queda como eliminado."""
    return servicios.sincronizar_plantillas(usuario, b)


@accion("canal_whatsapp.enviar_plantilla", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EnviarPlantillaIn,
        modelo=Conversacion, evento="canal_whatsapp.plantilla_enviada", externa=True,
        servicio=servicios.enviar_plantilla)  # fmt: skip
def enviar_plantilla(usuario, c: Conversacion, datos: EnviarPlantillaIn):
    """Manda una plantilla aprobada con sus variables, revisadas antes de poner el mensaje en cola. Lo único que cabe con
    la ventana cerrada."""
    return _saliente(servicios.enviar_plantilla(usuario, c, datos.nombre, datos.idioma, datos.variables))


@accion("canal_whatsapp.iniciar_con_plantilla", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IniciarPlantillaIn,
        modelo=Bandeja, evento="canal_whatsapp.iniciada", externa=True, servicio=servicios.iniciar_con_plantilla)  # fmt: skip
def iniciar_con_plantilla(usuario, b: Bandeja, datos: IniciarPlantillaIn):
    """Le escribe primero a un teléfono o a un BSUID con una plantilla aprobada."""
    return _saliente(servicios.iniciar_con_plantilla(usuario, b, datos.destino, datos.nombre, datos.idioma, datos.variables,
                                                     datos.nombre_visible))  # fmt: skip


@accion("canal_whatsapp.redescargar_adjunto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=AdjuntoDeMensaje,
        evento="canal_whatsapp.adjunto_redescargado", externa=True, servicio=servicios.redescargar_adjunto)  # fmt: skip
def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje, datos: IdIn):
    """Vuelve a intentar un medio cuya descarga se agotó. Meta lo guarda 7 días desde que llegó."""
    hecha = servicios.redescargar_adjunto(usuario, fila)
    return {"id": hecha.pk, "estado": hecha.estado, "intentos": hecha.intentos}
