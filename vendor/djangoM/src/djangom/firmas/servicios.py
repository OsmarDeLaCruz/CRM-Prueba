"""Firmar un registro, qué firmas tiene y si su contenido sigue siendo el que se firmó.

    from djangom.firmas import servicios as firmas
    captura = firmas.trazo.validar(request.POST["trazo"])          # o el CampoFirma de un formulario
    firma = firmas.firmar(servicio, request.user, rol="cliente", nombre="Ana Ruiz", captura=captura,
                          ip=ip_cliente(request), user_agent=request.headers.get("User-Agent", ""))
    firmas.firmas_de(servicio)                   # la vigente de cada rol; todas=True con las reemplazadas
    firmas.verificar(firma).coincide             # ¿el registro sigue como cuando se firmó? None si ya no existe

La huella (`sha256`) es del contenido firmable del registro: el que da DJANGOM["FIRMAS_CONTENIDO"] (función o ruta,
`objeto -> str | bytes`) o, sin ella, `representacion()`. Se calcula cuando el servidor **recibe** la firma, no cuando
se dibujó: si la firma esperó en la cola sin señal (djangom.sinconexion), el registro pudo cambiar entre una cosa y la
otra, y la huella es la del momento de llegada. Por eso la firma guarda las dos horas: `capturada_en` (la del teléfono)
y `recibida_en` (la del servidor).
"""

import hashlib
import ipaddress
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils.module_loading import import_string

from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste

from . import trazo
from .models import Firma

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
NO_ADMITE = "Este registro ya no admite firmas."


def modulo() -> str:
    """La clave del módulo de permisos, leída al momento de la petición."""
    return ajuste("FIRMAS_MODULO", "firmas")


def roles() -> dict[str, str]:
    """{clave: etiqueta} de DJANGOM["FIRMAS_ROLES"]; acepta una lista de claves (la etiqueta es la clave)."""
    crudos = ajuste("FIRMAS_ROLES", {})
    if isinstance(crudos, dict):
        return {str(k): str(v) for k, v in crudos.items()}
    return {str(k): str(k) for k in crudos}


def etiqueta_rol(rol: str) -> str:
    return roles().get(rol, rol)


def modelo_permitido(content_type: ContentType):
    """La clase del modelo si DJANGOM["FIRMAS_MODELOS"] lo admite; si no, None."""
    permitidos = {m.lower() for m in ajuste("FIRMAS_MODELOS", ())}
    if f"{content_type.app_label}.{content_type.model}" not in permitidos:
        return None
    return content_type.model_class()


def llega_al_dueno(usuario, modelo, nivel: str) -> bool:
    """¿El usuario tiene `nivel` en el módulo del modelo dueño? Igual que djangom.adjuntos: ver la fila no basta (T1-01).
    El módulo sale de DJANGOM["FIRMAS_MODULO_POR_MODELO"] o de `permisos.registrar_modulo(..., modelos=)`; sin él, solo
    el administrador."""
    from djangom import permisos

    if permisos.es_admin(usuario):
        return True
    llave = modelo._meta.concrete_model._meta.label_lower
    propios = {str(k).lower(): v for k, v in ajuste("FIRMAS_MODULO_POR_MODELO", {}).items()}
    clave_modulo = (propios[llave] or None) if llave in propios else permisos.modulo_del_modelo(modelo)
    return clave_modulo is not None and permisos.puede(usuario, clave_modulo, nivel)


def puede_firmar(usuario, objeto, rol: str | None = None) -> bool:
    """¿El CRM deja firmar `objeto` en `rol`? Lo decide DJANGOM["FIRMAS_PUEDE_FIRMAR"] (función o ruta punteada,
    `(usuario, objeto, rol) -> bool`); sin él, siempre. Con `rol=None`, si deja firmar en alguno de FIRMAS_ROLES.
    No revisa permisos: eso va antes (llega_al_dueno). Ej.: un servicio cerrado ya no admite firmas ni reemplazos."""
    funcion = ajuste("FIRMAS_PUEDE_FIRMAR", None)
    if funcion is None:
        return True
    if isinstance(funcion, str):
        funcion = import_string(funcion)
    return any(bool(funcion(usuario, objeto, r)) for r in ([rol] if rol is not None else roles()))


def ref_de(objeto) -> str:
    """«app.modelo:pk», la referencia con que un agente nombra al registro firmado."""
    tipo = ContentType.objects.get_for_model(objeto)
    return f"{tipo.app_label}.{tipo.model}:{clave(objeto)}"


def _valor(campo, objeto):
    valor = campo.value_from_object(objeto)
    if valor is None or isinstance(valor, bool | int | float | str):
        return valor
    if isinstance(valor, datetime):
        return valor.astimezone(UTC).isoformat() if valor.tzinfo else valor.isoformat()
    if isinstance(valor, date | Decimal):
        return str(valor)
    if isinstance(valor, dict | list):
        # Un JSONField: pasa por el codificador del campo (fechas, decimales) y vuelve con las llaves ordenadas, para
        # que la huella no dependa del orden en que se armó el dict.
        encoder = getattr(campo, "encoder", None)
        return json.loads(json.dumps(valor, cls=encoder, sort_keys=True, ensure_ascii=False))
    return campo.value_to_string(objeto)


def representacion(objeto) -> bytes:
    """El contenido firmable por defecto: JSON canónico (llaves ordenadas, sin espacios, UTF-8) con el modelo, la llave
    y cada campo concreto del registro (`attname`: las llaves foráneas como su id). Fechas con hora en UTC, decimales
    como texto. Quedan fuera los `auto_now`, que cambian con cualquier guardado aunque el contenido no cambie.
    Los registros relacionados (partidas, notas) no entran: el CRM que los quiera firmados da FIRMAS_CONTENIDO."""
    campos = {c.attname: _valor(c, objeto) for c in objeto._meta.concrete_fields if not getattr(c, "auto_now", False)}
    datos = {"modelo": objeto._meta.label_lower, "pk": str(objeto.pk), "campos": campos}
    return json.dumps(datos, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def contenido_de(objeto) -> bytes:
    funcion = ajuste("FIRMAS_CONTENIDO", None)
    if funcion is None:
        return representacion(objeto)
    if isinstance(funcion, str):
        funcion = import_string(funcion)
    contenido = funcion(objeto)
    if isinstance(contenido, str):
        return contenido.encode()
    if isinstance(contenido, bytes):
        return contenido
    raise TypeError(f"FIRMAS_CONTENIDO debe devolver str o bytes, no {type(contenido).__name__}.")


def huella(objeto) -> str | None:
    """SHA-256 del contenido firmable del registro tal como está en la base (no como esté en memoria). None si el
    registro ya no está en la base: nunca se calcula sobre la instancia en memoria, que ya no es lo que se firmó.
    Se lee siempre como el modelo concreto, el que guarda ContentType: firmar un proxy y verificar con la instancia que
    devuelve `Firma.objeto` dan el mismo contenido (la etiqueta y FIRMAS_CONTENIDO ven la misma clase)."""
    modelo = objeto._meta.concrete_model
    fresco = modelo._base_manager.filter(pk=objeto.pk).first() if objeto.pk is not None else None
    return None if fresco is None else hashlib.sha256(contenido_de(fresco)).hexdigest()


def nombre_firmante(nombre: str) -> str:
    """El nombre escrito, en NFC, sin caracteres de control ni espacios repetidos. ValidationError si queda vacío."""
    limpio = " ".join(_CONTROL.sub(" ", unicodedata.normalize("NFC", str(nombre or ""))).split())
    if len(limpio) < 2:
        raise ValidationError({"nombre": "Escribe el nombre de quien firma."})
    if len(limpio) > 160:
        raise ValidationError({"nombre": "El nombre pasa de 160 caracteres."})
    return limpio


def _ip(valor: str) -> str | None:
    try:
        return str(ipaddress.ip_address((valor or "").strip()))
    except ValueError:
        return None


def _vigente(tipo, objeto, rol: str):
    return Firma.objects.vigentes().filter(content_type=tipo, object_id=clave(objeto), rol=rol).first()


def firmar(objeto, usuario, *, rol: str, nombre: str, captura: trazo.Captura, ip: str = "", user_agent: str = ""):
    """Guarda la firma de `rol` sobre `objeto`. Si ya había una vigente en ese rol, la nueva la reemplaza y la anterior
    se conserva intacta. ValidationError si el registro ya no existe o si FIRMAS_PUEDE_FIRMAR lo niega (código
    «no_admite»); el gancho ve el registro releído bajo el candado, no la instancia en memoria. En SQLite ese candado
    no bloquea: una firma que llega mientras otra petición cierra el registro puede pasar el gancho (Postgres sí espera).

    Dos firmas a la vez en el mismo rol nunca quedan vigentes las dos. En Postgres el dueño se bloquea con
    `select_for_update` y la segunda espera y reemplaza a la primera. En SQLite ese candado no bloquea, y lo cierra la
    base: `reemplaza` es único y solo una firma por registro y rol puede no reemplazar a nadie (dm_firmas_primera_por_rol).
    La que choca vuelve a leer la vigente y reintenta una vez; si choca otra vez, ValidationError «concurrente»."""
    if rol not in roles():
        raise ValidationError({"rol": "Ese rol de firma no existe."})
    nombre = nombre_firmante(nombre)
    tipo = ContentType.objects.get_for_model(objeto)
    try:
        return _guardar(objeto, usuario, tipo, rol, nombre, captura, ip, user_agent)
    except IntegrityError:
        pass  # otra firma del rol entró entre la lectura de la vigente y el INSERT: se relee y se reintenta
    try:
        return _guardar(objeto, usuario, tipo, rol, nombre, captura, ip, user_agent)
    except IntegrityError:
        raise ValidationError(
            "Otra firma de ese rol llegó al mismo tiempo: vuelve a intentarlo.", code="concurrente"
        ) from None


def _guardar(objeto, usuario, tipo, rol, nombre, captura, ip, user_agent):
    with transaction.atomic():
        fresco = type(objeto)._base_manager.select_for_update().filter(pk=objeto.pk).first()
        if fresco is None:
            raise ValidationError("El registro que se firma ya no existe.", code="no_existe")
        if not puede_firmar(usuario, fresco, rol):
            raise ValidationError(NO_ADMITE, code="no_admite")
        anterior = _vigente(tipo, objeto, rol)
        ubicacion = captura.ubicacion or {}
        return Firma.objects.create(
            content_type=tipo,
            object_id=clave(objeto),
            rol=rol,
            nombre=nombre,
            trazo=captura.trazo,
            capturada_en=captura.capturada_en,
            latitud=ubicacion.get("lat"),
            longitud=ubicacion.get("lng"),
            precision_m=ubicacion.get("precision"),
            user_agent=(user_agent or "")[:400],
            ip=_ip(ip),
            capturada_por=usuario if getattr(usuario, "pk", None) else None,
            sha256=huella(objeto),
            reemplaza=anterior,
        )


def firmas_de(objeto, *, todas: bool = False):
    """Las firmas del registro, de la más nueva a la más vieja; sin `todas`, solo las vigentes (una por rol)."""
    tipo = ContentType.objects.get_for_model(objeto)
    qs = Firma.objects.filter(content_type=tipo, object_id=clave(objeto)).select_related("reemplazada_por")
    return qs if todas else qs.vigentes()


@dataclass(frozen=True)
class Verificacion:
    """`coincide`: el contenido actual da la misma huella; None si el registro ya no existe (la página pública dice «el
    documento ya no está disponible»)."""

    firma: Firma
    coincide: bool | None
    reemplazada: bool


def verificar(firma: Firma) -> Verificacion:
    objeto = firma.objeto
    actual = None if objeto is None else huella(objeto)
    coincide = None if actual is None else actual == firma.sha256
    return Verificacion(firma, coincide, Firma.objects.filter(reemplaza=firma).exists())


def por_token(token: str) -> Firma | None:
    """La firma de un token de verificación; None si no existe o no tiene forma de token."""
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token):
        return None
    return Firma.objects.filter(token=token).first()


def url_verificacion(firma: Firma, request=None) -> str:
    """La URL pública de verificación: con DJANGOM["FIRMAS_URL_BASE"] («https://crm.ejemplo.com»), absoluta desde ahí;
    si no, desde la petición; sin ninguna, la ruta sola."""
    ruta = reverse("djangom_firmas:verificar", args=[firma.token])
    base = str(ajuste("FIRMAS_URL_BASE", "") or "").rstrip("/")
    if base:
        return base + ruta
    return request.build_absolute_uri(ruta) if request is not None else ruta
