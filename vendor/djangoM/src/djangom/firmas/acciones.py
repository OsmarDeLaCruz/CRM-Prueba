"""Acciones de firmas: firmar un registro, ver sus firmas y verificar una (docs/plataforma.md, «Contratos → acciones»).

`firmas.firmar` es solo de personas: una firma autógrafa la pone alguien en pantalla, no un agente ni una integración.
La vista web le pasa la IP y el user agent de la petición en campos que no están en el esquema ni en la bitácora; el
trazo queda en la bitácora como su huella, no completo (ya vive en la Firma).

Lectura: `firmas.listar` (lo que pinta la lista del registro) y `firmas.verificar` (lo que dice la página pública, con
la evidencia completa para quien llega al registro). La página pública por token no pasa por aquí: no hay usuario.

El registro viaja como «app.modelo:pk» (servicios.ref_de), solo de los modelos de FIRMAS_MODELOS.
"""

import hashlib
import json
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.http import Http404
from pydantic import Field, field_serializer
from pydantic.json_schema import SkipJsonSchema

from djangom import permisos
from djangom.acciones import Efecto, Entrada, accion

from . import servicios, trazo
from .models import Firma

# Como en djangom.adjuntos: el módulo de permisos se lee al cargar las acciones (FIRMAS_MODULO es de settings).
# shortcut: las vistas lo leen en cada petición; si un proyecto lo cambia en caliente, las acciones siguen con el valor
# del arranque. Mejorarlo si el ejecutor admite un permiso calculado por ajuste.
VER = f"{servicios.modulo()}.ver"
EDITAR = f"{servicios.modulo()}.editar"

SIN_ACCION = {
    "modulo": "lo usa el permiso de las acciones",
    "roles": "configuración del CRM (FIRMAS_ROLES): la da firmas.listar en `roles`",
    "etiqueta_rol": "texto de presentación: va como `rol_etiqueta` en cada firma",
    "modelo_permitido": "regla interna: un modelo fuera de FIRMAS_MODELOS responde «no encontrado» en toda acción",
    "llega_al_dueno": "regla interna: sin el módulo del dueño, toda acción responde «no encontrado»",
    "ref_de": "formato de la referencia: firmas.listar ya devuelve `objeto.ref`",
    "representacion": "regla interna de la huella: la usa contenido_de",
    "contenido_de": "regla interna de la huella: la usan firmar y verificar",
    "huella": "regla interna: firmas.firmar la guarda y firmas.verificar la compara",
    "nombre_firmante": "regla interna de firmas.firmar",
    "por_token": "la usa la página pública de verificación, que no tiene usuario",
    "url_verificacion": "va como `verificacion` en cada firma",
    "puede_firmar": "regla del CRM (FIRMAS_PUEDE_FIRMAR): firmas.firmar la aplica y responde «no admite firmas»",
}


def _dueno(usuario, ref: str, nivel: str = "ver"):
    """El registro de «app.modelo:pk» si su modelo admite firmas y el usuario lo ve; si no, Http404."""
    etiqueta, _, pk = str(ref or "").partition(":")
    app_label, _, modelo = etiqueta.partition(".")
    if not (app_label and modelo and pk) or len(pk) > 64:
        raise Http404("Registro no encontrado")
    try:
        tipo = ContentType.objects.get_by_natural_key(app_label, modelo)
    except ContentType.DoesNotExist:
        raise Http404("Registro no encontrado") from None
    clase = servicios.modelo_permitido(tipo)
    if clase is None or not servicios.llega_al_dueno(usuario, clase, nivel):
        raise Http404("Registro no encontrado")
    try:
        return permisos.obtener(usuario, clase, pk=clase._meta.pk.to_python(pk))
    except (ValidationError, ValueError):
        raise Http404("Registro no encontrado") from None


def _de_la_firma(usuario, firma: Firma, nivel: str = "ver") -> bool:
    """¿El usuario llega a la firma con todo su registro? True si llega al módulo del registro y lo ve (Firma hereda
    el alcance del registro); False si el registro ya se borró y quien pregunta administra todo. Http404 si no llega.

    Con el registro borrado no queda alcance por fila que revisar: solo un administrador consulta esas firmas por id,
    para que quien tiene el módulo no las enumere (la página pública pide el token, no el id)."""
    clase = servicios.modelo_permitido(firma.content_type)
    if clase is None or not servicios.llega_al_dueno(usuario, clase, nivel):
        raise Http404("Firma no encontrada")
    objeto = firma.objeto
    if objeto is None:
        if not permisos.es_admin(usuario):
            raise Http404("Firma no encontrada")
        return False
    permisos.exigir(usuario, objeto)
    return True


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def resumen(firma: Firma, *, reemplazada: bool | None = None) -> dict:
    """Una firma con su evidencia, para quien llega al registro."""
    if reemplazada is None:
        reemplazada = firma.reemplazada
    ubicacion = None
    if firma.latitud is not None:
        ubicacion = {"lat": firma.latitud, "lng": firma.longitud, "precision": firma.precision_m}
    quien = firma.capturada_por
    return {
        "id": firma.pk,
        "rol": firma.rol,
        "rol_etiqueta": servicios.etiqueta_rol(firma.rol),
        "nombre": firma.nombre,
        "recibida_en": _momento(firma.recibida_en),
        "capturada_en": _momento(firma.capturada_en),
        "capturada_por": {"id": quien.pk, "nombre": quien.get_full_name() or quien.get_username()} if quien else None,
        "ubicacion": ubicacion,
        "ip": firma.ip,
        "user_agent": firma.user_agent,
        "sha256": firma.sha256,
        "reemplaza": firma.reemplaza_id,
        "vigente": not reemplazada,
        "verificacion": servicios.url_verificacion(firma),
    }


class FirmarIn(Entrada):
    objeto: str = Field(min_length=1, max_length=200, description="Registro que se firma, «app.modelo:pk».")
    rol: str = Field(min_length=1, max_length=40, description="Una clave de FIRMAS_ROLES (firmas.listar `roles`).")
    nombre: str = Field(min_length=1, max_length=200, description="Nombre escrito de quien firma.")
    trazo: dict | str = Field(description="El JSON del lienzo (ver djangom.firmas.trazo), como objeto o como texto.")
    # Solo la vista web: la petición de quien firma. Fuera del esquema y de la bitácora.
    ip: SkipJsonSchema[str] = Field("", exclude=True)
    user_agent: SkipJsonSchema[str] = Field("", exclude=True)

    @field_serializer("trazo", when_used="json")
    def _huella(self, valor: Any) -> str:
        texto = valor if isinstance(valor, str) else json.dumps(valor, sort_keys=True, separators=(",", ":"))
        return f"sha256:{hashlib.sha256(texto.encode()).hexdigest()}"


@accion("firmas.firmar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=FirmarIn, evento="firmas.firmada",
        servicio=servicios.firmar,
        solo_personas="Una firma autógrafa la pone una persona en pantalla, no un agente ni una integración.")  # fmt: skip
def firmar(usuario, datos: FirmarIn):
    """Guarda la firma de un rol sobre el registro, con la huella de su contenido. Si ya había una en ese rol, la nueva
    la reemplaza y la anterior se conserva."""
    objeto = _dueno(usuario, datos.objeto, "editar")
    try:
        captura = trazo.validar(datos.trazo)
    except ValidationError as error:
        raise ValidationError({"trazo": error.messages}) from None
    return servicios.firmar(
        objeto, usuario, rol=datos.rol, nombre=datos.nombre, captura=captura, ip=datos.ip, user_agent=datos.user_agent
    )


class ListarIn(Entrada):
    objeto: str = Field(min_length=1, max_length=200, description="Registro, «app.modelo:pk».")
    todas: bool = Field(False, description="También las reemplazadas.")


@accion("firmas.listar", permiso=VER, efecto=Efecto.LEE, entrada=ListarIn, servicio=servicios.firmas_de)
def listar(usuario, datos: ListarIn):
    """Las firmas del registro (la vigente de cada rol, o todas), de la más nueva a la más vieja, y los roles que se
    pueden firmar."""
    objeto = _dueno(usuario, datos.objeto)
    firmas = list(servicios.firmas_de(objeto, todas=datos.todas)[:200])
    reemplazadas = set(Firma.objects.filter(reemplaza__in=firmas).values_list("reemplaza_id", flat=True))
    return {
        "objeto": {"ref": servicios.ref_de(objeto), "texto": str(objeto)},
        "roles": [{"clave": k, "etiqueta": v} for k, v in servicios.roles().items()],
        "firmas": [resumen(f, reemplazada=f.pk in reemplazadas) for f in firmas],
    }


class FirmaIn(Entrada):
    id: int


@accion("firmas.verificar", permiso=VER, efecto=Efecto.LEE, entrada=FirmaIn, modelo=Firma, servicio=servicios.verificar)
def verificar(usuario, firma: Firma, datos: FirmaIn):
    """Si el contenido actual del registro coincide con el que se firmó (`coincide`) y si una firma posterior del mismo
    rol la reemplazó. Si el registro ya no existe, `coincide` es null y solo va lo que muestra la página pública (rol,
    nombre, fecha, vigencia): sin registro no hay alcance que revisar, así que la evidencia completa no sale."""
    completa = _de_la_firma(usuario, firma)
    resultado = servicios.verificar(firma)
    if not completa:
        return {
            "id": firma.pk,
            "rol": firma.rol,
            "rol_etiqueta": servicios.etiqueta_rol(firma.rol),
            "nombre": firma.nombre,
            "recibida_en": _momento(firma.recibida_en),
            "vigente": not resultado.reemplazada,
            "coincide": None,
        }
    return {**resumen(firma, reemplazada=resultado.reemplazada), "coincide": resultado.coincide}
