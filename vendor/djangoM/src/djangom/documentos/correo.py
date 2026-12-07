"""El envío de un documento por correo: revisar a quién se manda y mandar el PDF adjunto con su nota en la bitácora.

Quien llama abre la transacción, hace la transición del documento (un borrador pasa a enviado) y genera el PDF; luego
llama `enviar_pdf` dentro de la misma transacción: si el correo falla, ni la transición ni la nota quedan.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email

from djangom.auditoria import Evento, registrar


def correos(texto) -> list[str]:
    """Los correos de un texto separado por comas o punto y coma. ValidationError si uno no tiene forma de correo."""
    lista = [c.strip() for c in str(texto or "").replace(";", ",").split(",") if c.strip()]
    for correo in lista:
        validate_email(correo)
    return lista


def destinatarios(para, copia="") -> tuple[list[str], list[str]]:
    """(para, con copia) ya revisados. ValidationError con la llave «para» si falta o sobra algo."""
    try:
        principales, con_copia = correos(para), correos(copia)
    except ValidationError:
        raise ValidationError({"para": "Revisa los correos: uno no tiene la forma nombre@dominio."}) from None
    if not principales:
        raise ValidationError({"para": "Escribe al menos un correo."})
    return principales, con_copia


def enviar_pdf(
    documento, usuario, para: list[str], copia: list[str], asunto: str, mensaje: str, *, archivo: bytes, nombre: str,
    remitente: str | None = None,
) -> list[str]:  # fmt: skip
    """Manda `archivo` (el PDF) adjunto con el backend de correo de Django y lo anota en la bitácora del documento. Sin
    asunto va el `titulo` del documento; sin `remitente`, DEFAULT_FROM_EMAIL. Devuelve a quiénes se mandó."""
    correo = EmailMessage(
        # En un renglón: un salto de línea en el asunto hace que EmailMessage lance ValueError (500).
        subject=" ".join((asunto or documento.titulo).split())[:200], body=mensaje or "", to=para, cc=copia,
        from_email=remitente or settings.DEFAULT_FROM_EMAIL,
        reply_to=[usuario.email] if getattr(usuario, "email", "") else None,
    )  # fmt: skip
    correo.attach(nombre, archivo, "application/pdf")
    registrar(
        documento, usuario, Evento.NOTA, nota=f"Se envió por correo a {', '.join(para + copia)}.",
        datos={"para": para, "copia": copia, "asunto": correo.subject},
    )  # fmt: skip
    correo.send()
    return para + copia
