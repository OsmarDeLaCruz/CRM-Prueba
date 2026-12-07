"""Modelos de djangom.organizacion: la razón social, quién trabaja en cuál y la que eligió cada credencial de agente."""

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q

from djangom.sat import RegimenFiscal, normalizar_rfc, regimenes_para, rfc_valido, tipo_persona, validar_cp, validar_rfc

prefijo_valido = RegexValidator(r"^[A-Z]{2,6}$", "El prefijo lleva de 2 a 6 letras mayúsculas.")
color_valido = RegexValidator(r"^#[0-9a-fA-F]{6}$", "El color va en hexadecimal: #rrggbb.")
# Solo imagen incrustada: el PDF no pide nada a la red, y una URL de un agente sería un fetch a donde él diga.
_LOGO = re.compile(r"data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+")


def validar_logo(valor: str) -> None:
    if not _LOGO.fullmatch(valor or ""):
        raise ValidationError("El logo va como data:image/png, jpeg o webp en base64.", code="logo")


class Organizacion(models.Model):
    """Una razón social del grupo: sus datos fiscales y lo que pinta el encabezado de sus PDF (ver emisor.py). Con
    historia no se borra: se desactiva."""

    nombre = models.CharField(max_length=120, unique=True, help_text="El que se ve en pantalla.")
    razon_social = models.CharField(
        "razón social", max_length=300, blank=True, help_text="Como en la constancia fiscal."
    )
    rfc = models.CharField("RFC", max_length=13, blank=True, validators=[validar_rfc])
    regimen = models.CharField("régimen fiscal", max_length=3, blank=True, choices=RegimenFiscal.choices)
    cp = models.CharField("código postal", max_length=5, blank=True, validators=[validar_cp])
    direccion = models.TextField("dirección", blank=True)
    telefono = models.CharField("teléfono", max_length=40, blank=True)
    correo = models.EmailField(blank=True)
    sitio = models.CharField("sitio web", max_length=200, blank=True)
    logo = models.TextField(blank=True, validators=[validar_logo], help_text="Imagen incrustada (data:image/…;base64).")
    leyenda = models.CharField(max_length=300, blank=True, help_text="El texto al pie de sus PDF.")
    color = models.CharField(max_length=7, blank=True, validators=[color_valido], help_text="Los acentos de sus PDF.")
    prefijo_folios = models.CharField(
        "prefijo de folios", max_length=6, blank=True, validators=[prefijo_valido],
        help_text="Vacío: usa las series de siempre. Con prefijo: series propias, COE-COT-00001.",
    )  # fmt: skip
    activo = models.BooleanField(default=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "organización"
        verbose_name_plural = "organizaciones"
        constraints = [
            models.UniqueConstraint(
                fields=["prefijo_folios"], condition=~Q(prefijo_folios=""), name="dm_organizacion_prefijo_unico"
            ),
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean_fields(self, exclude=None):
        self.rfc = normalizar_rfc(self.rfc)
        self.prefijo_folios = (self.prefijo_folios or "").strip().upper()
        super().clean_fields(exclude=exclude)

    def clean(self):
        if self.regimen and rfc_valido(self.rfc):
            if self.regimen not in {r.value for r in regimenes_para(tipo_persona(self.rfc))}:
                raise ValidationError({"regimen": "Ese régimen no aplica al tipo de persona de este RFC."})


class Membresia(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membresias")
    organizacion = models.ForeignKey(Organizacion, on_delete=models.CASCADE, related_name="membresias")
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["organizacion", "pk"]
        verbose_name = "membresía"
        verbose_name_plural = "membresías"
        constraints = [models.UniqueConstraint(fields=["usuario", "organizacion"], name="dm_membresia_unica")]

    def __str__(self) -> str:
        return f"{self.usuario} en {self.organizacion}"


class ActivaDeAgente(models.Model):
    """La sesión de un agente, que no tiene: la organización elegida por usuario y credencial (`token_id` del contexto).
    Por credencial y no por usuario: dos agentes de la misma cuenta no se cambian la organización a media operación."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    token_id = models.CharField(max_length=64, blank=True)
    organizacion = models.ForeignKey(Organizacion, on_delete=models.CASCADE, related_name="+")
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "organización activa de un agente"
        verbose_name_plural = "organizaciones activas de agentes"
        constraints = [models.UniqueConstraint(fields=["usuario", "token_id"], name="dm_activa_agente_unica")]

    def __str__(self) -> str:
        return f"{self.usuario} · {self.organizacion}"
