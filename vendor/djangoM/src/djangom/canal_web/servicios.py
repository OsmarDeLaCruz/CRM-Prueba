"""Lo que una persona o un agente del CRM configura del canal. Lo del visitante está en `publico.py`."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.templatetags.static import static
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.html import format_html

from djangom.auditoria import Evento, registrar
from djangom.bandeja.models import Bandeja, Cambio, base
from djangom.conf import ajuste

from . import seguridad
from .canal import SLUG
from .models import VisitanteWeb

ORIGEN = "canal_web"


def configurar(usuario, bandeja: Bandeja, *, origenes: list[str] | None = None, adjuntos: bool | None = None) -> Bandeja:
    """Solo cambia lo que venga. Sin orígenes el widget rechaza todo, y subir archivos arranca apagado."""
    if bandeja.canal != SLUG:
        raise ValidationError({"id": "Esa bandeja no es del canal web."})
    limpios = sorted({seguridad.normalizar_origen(o) for o in origenes}) if origenes is not None else None
    with transaction.atomic(using=base()):
        bandeja = Bandeja.objects.select_for_update().get(pk=bandeja.pk)
        config, bitacora = dict(bandeja.config or {}), {}
        for campo, valor in (("origenes", limpios), ("adjuntos", adjuntos)):
            if valor is not None and config.get(campo) != valor:
                bitacora[campo] = [config.get(campo), valor]
                config[campo] = valor
        if bitacora:
            bandeja.config = config
            bandeja.save(update_fields=["config"])
            registrar(bandeja, usuario, Evento.CAMPO, bitacora, origen=ORIGEN)
    return bandeja


def revocar(usuario, visitante: VisitanteWeb) -> VisitanteWeb:
    """Sus fichas dejan de servir de inmediato. Si vuelve, es un visitante nuevo, sin acceso a esta conversación."""
    if visitante.revocado_en is None:
        visitante.revocado_en = timezone.now()
        visitante.save(update_fields=["revocado_en"])
        registrar(visitante, usuario, Evento.ESTADO, {"revocado": [False, True]}, estado="revocado", origen=ORIGEN)
        for conversacion in visitante.identidad.conversaciones.all():
            Cambio.anotar(conversacion, "identidad")
    return visitante


def fragmento(bandeja: Bandeja) -> str | None:
    """El HTML que se pega en el sitio; None si el CRM no montó `djangom.canal_web.urls`. Con ruta relativa si falta
    CANAL_WEB_URL_BASE."""
    try:
        api = reverse("djangom_canal_web:abrir", args=[bandeja.clave]).removesuffix("abrir/")
    except NoReverseMatch:
        return None
    raiz = str(ajuste("CANAL_WEB_URL_BASE", "")).rstrip("/")
    return format_html('<script src="{}" data-api="{}" defer></script>', raiz + static("djangom/canal_web/widget.js"),
                       raiz + api)  # fmt: skip
