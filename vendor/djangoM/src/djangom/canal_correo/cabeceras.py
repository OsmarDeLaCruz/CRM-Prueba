"""Direcciones, identificadores y asuntos. Todo lo que aquí sale limpio puede ir a una cabecera: Anymail arma JSON y no
pasa por la revisión de saltos de línea de `django.core.mail`, así que esa revisión vive aquí."""

import re
import unicodedata
from email.utils import formataddr, getaddresses, parseaddr

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

# Incluye los separadores Unicode, que algún relay convierte en salto de línea.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_ID = re.compile(r"<[\x21-\x3b\x3d\x3f-\x7e]+@[\x21-\x3b\x3d\x3f-\x7e]+>")
_PREFIJO = re.compile(r"^\s*(?:re|res|rv|fw|fwd|aw|sv|tr|enc)\s*(?:\[\d+\])?\s*:\s*", re.I)
_RESPUESTA = re.compile(r"^\s*(?:re|res|aw|sv)\s*(?:\[\d+\])?\s*:", re.I)
TOPE_ASUNTO = 500
TOPE_ID = 255
TOPE_REFERENCIAS = 10
# `normalizar_direccion` no deja pasar estas formas (lee los dos puntos como grupo de RFC 5322 y lo quita): nadie escoge esas identidades.
PREFIJO_SIN_AUTENTICAR = "sin-autenticar:"
PREFIJO_LIGADA = "ligada:"
# Con cualquiera de los dos prefijos, la identidad cabe en sus 255 caracteres. Más larga, se truncaría y dos direcciones colapsarían.
TOPE_DIRECCION_SIN_AUTENTICAR = 230
DMARC_FALLIDO = "dmarc_fail"
REMITENTE_DISTINTO = "remitente_distinto"
MOTIVOS_SIN_AUTENTICAR = {
    "sin_dato": "Resend no entregó resultado de autenticación para este correo.",
    DMARC_FALLIDO: "No pasó DMARC: el dominio del remitente no respalda este correo.",
    "sin_politica": "El dominio no aplica DMARC (sin política o p=none) y el correo no trae firma DKIM válida de ese dominio.",
    "indeterminado": "Resend no pudo evaluar DMARC para este correo.",
    REMITENTE_DISTINTO: "El remitente de este correo no es el que Resend autenticó, o Resend no dijo cuál autenticó.",
}


def limpiar(valor) -> str:
    """Una línea: sin controles y con los espacios colapsados."""
    return " ".join(_CONTROL.sub(" ", str(valor or "")).split())


def normalizar_direccion(valor) -> str:
    """La llave de una persona: dominio en IDNA y todo en minúsculas. «» si no es exactamente una dirección válida.

    No se quitan puntos ni `+etiqueta`: en la mayoría de los dominios son buzones de personas distintas, y juntarlos
    pegaría conversaciones ajenas."""
    valor = str(valor or "")
    if _CONTROL.search(valor):
        return ""
    direccion = parseaddr(valor, strict=True)[1].strip()
    local, arroba, dominio = unicodedata.normalize("NFC", direccion).rpartition("@")
    if not (local and arroba and dominio):
        return ""
    try:
        dominio = dominio.encode("idna").decode("ascii").lower()
        normal = f"{local.lower()}@{dominio}"
        validate_email(normal)
    except (UnicodeError, ValidationError):
        return ""
    return normal if len(normal) <= 254 else ""


def direcciones_de(valores) -> set[str]:
    """Las direcciones normalizadas de una lista de cabeceras o campos, cada uno con una o varias."""
    if isinstance(valores, str):
        valores = [valores]
    partes = [limpiar(v) for v in valores or []]
    return {normal for _, d in getaddresses(partes) if (normal := normalizar_direccion(d))}


def remitente_visible(nombre, direccion: str) -> str:
    return formataddr((limpiar(nombre)[:120], direccion))


def ids_de(valor) -> list[str]:
    """Los Message-ID bien formados de una cabecera, en su orden. Lo que no tenga la forma exacta no existe, y de aquí no
    puede salir un salto de línea."""
    vistos = []
    for encontrado in _ID.findall(str(valor or "")):
        if len(encontrado) <= TOPE_ID and encontrado not in vistos:
            vistos.append(encontrado)
    return vistos


def recortar_referencias(ids: list[str]) -> list[str]:
    """El primero (la raíz) y los más recientes: RFC 5322 no pone tope, pero sí lo tiene el largo de una línea."""
    if len(ids) <= TOPE_REFERENCIAS:
        return ids
    return [ids[0], *ids[-(TOPE_REFERENCIAS - 1) :]]


def motivo_sin_autenticar(autenticacion) -> str:
    """Llave de `MOTIVOS_SIN_AUTENTICAR` si el correo no prueba que viene de su `From`; «» si lo prueba.

    Pasa con `dmarc == "pass"`, o con `dmarc == "gray"` y `dkim == "pass"`. Lo segundo es necesario: Gmail y Outlook publican
    `p=none`, que Resend reporta como `gray`, así que exigir `pass` dejaría en revisión a casi toda persona con correo gratuito.
    Y es seguro porque la documentación de `GET /emails/receiving/{id}` de Resend define `dkim: gray` como sin firma o firmado
    por otro dominio: `pass` es una firma del dominio del `From`, que quien falsifica no tiene. Esa semántica sale de la
    documentación y no se ha probado contra Resend real. SPF solo no basta: autentica el sobre, no el `From`.

    La única fuente es `authentication` de `GET /emails/receiving/{id}`, que calcula el servidor receptor de Resend. Nunca
    `Authentication-Results` ni `Received-SPF`, en el MIME o en `headers`, porque esas las puede escribir el remitente. Sin ese
    objeto (`null` en correos viejos, según Resend) no se presume nada. La marca de `con_remitente_revisado` también lo tumba."""
    if not isinstance(autenticacion, dict) or not autenticacion.get("dmarc"):
        return "sin_dato"
    dmarc = autenticacion["dmarc"]
    if dmarc == "pass" or (dmarc == "gray" and autenticacion.get("dkim") == "pass"):
        return REMITENTE_DISTINTO if REMITENTE_DISTINTO in autenticacion else ""
    if dmarc == "fail":
        return DMARC_FALLIDO
    return "sin_politica" if dmarc == "gray" else "indeterminado"


def con_remitente_revisado(autenticacion, remitente: str, de_resend):
    """`authentication` con la marca REMITENTE_DISTINTO si pasa pero Resend la calculó sobre otro `from` que el del MIME (o no
    dijo cuál): sus parsers no leen igual una parte local entre comillas con `@`, ni un nombre con forma de dirección. La marca
    guarda lo que dijo Resend y vive en el JSON de la fila, para que la revisión dé el mismo motivo después."""
    if motivo_sin_autenticar(autenticacion):
        return autenticacion
    autenticado = normalizar_direccion(de_resend)
    return autenticacion if autenticado == remitente else {**autenticacion, REMITENTE_DISTINTO: autenticado}


def identidad_sin_autenticar(direccion: str) -> str:
    """Otra identidad para la misma dirección: el contacto vive en la identidad, y aquí la dirección no prueba nada."""
    return f"{PREFIJO_SIN_AUTENTICAR}{direccion}"


def es_sin_autenticar(id_identidad: str) -> bool:
    return id_identidad.startswith(PREFIJO_SIN_AUTENTICAR)


def identidad_ligada(conversacion_pk: int, direccion: str) -> str:
    """La identidad de una conversación que una persona ligó: el contacto le toca a ella sola. Si fuera la identidad de la
    dirección, sus correos autenticados heredarían ese contacto y entrarían a una conversación que pudo escribir quien falsificó."""
    return f"{PREFIJO_LIGADA}{conversacion_pk}:{direccion}"


def es_ligada(id_identidad: str) -> bool:
    return id_identidad.startswith(PREFIJO_LIGADA)


def direccion_de_identidad(id_identidad: str) -> str:
    if es_ligada(id_identidad):
        return id_identidad.removeprefix(PREFIJO_LIGADA).partition(":")[2]
    return id_identidad.removeprefix(PREFIJO_SIN_AUTENTICAR)


def limpiar_asunto(valor) -> str:
    return limpiar(valor)[:TOPE_ASUNTO]


def llave_asunto(valor) -> str:
    """El asunto sin prefijos «Re:» ni «Fwd:» y sin distinguir mayúsculas, para comparar."""
    asunto = limpiar_asunto(valor)
    while (sin_prefijo := _PREFIJO.sub("", asunto, count=1)) != asunto:
        asunto = sin_prefijo
    return asunto.casefold()[:TOPE_ASUNTO]  # casefold alarga: «ß» pasa a «ss»


def es_respuesta(asunto) -> bool:
    """Un reenvío no cuenta: empieza otra plática."""
    return bool(_RESPUESTA.match(limpiar(asunto)))


def asunto_de_respuesta(asunto) -> str:
    asunto = limpiar_asunto(asunto)
    return asunto if es_respuesta(asunto) else limpiar_asunto(f"Re: {asunto}")


def _valores(mensaje, nombre: str) -> list[str]:
    return [limpiar(v) for v in mensaje.get_all(nombre) or []]


def motivo_de_autorrespuesta(mensaje) -> str:
    """Por qué este correo no lo escribió una persona para nosotros (RFC 3834), o «». Contestarle a uno arma un bucle."""
    for valor in _valores(mensaje, "Auto-Submitted"):
        if valor.split(";")[0].strip().lower() != "no":
            return f"Auto-Submitted: {valor}"[:255]
    for valor in _valores(mensaje, "Precedence"):
        if valor.lower() in {"bulk", "junk", "list", "auto_reply"}:
            return f"Precedence: {valor}"[:255]
    for nombre in ("X-Autoreply", "X-Autorespond", "X-Auto-Response-Suppress", "List-Id", "List-Unsubscribe"):
        if mensaje.get_all(nombre):
            return nombre
    if any(v.strip("<> ") == "" for v in _valores(mensaje, "Return-Path")):
        return "Return-Path vacío"
    if mensaje.get_content_type() == "multipart/report":
        return "Aviso de entrega (multipart/report)"
    remitente = parseaddr(limpiar(mensaje["From"]))[1].partition("@")[0].lower()
    if remitente in {"mailer-daemon", "postmaster"}:
        return f"Remitente {remitente}"
    return ""
