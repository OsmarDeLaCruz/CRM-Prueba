"""Modelos de djangom.servicio: Estado y Categoria (configurables), PoliticaTiempo, Ticket, Comentario y el aviso que
hace idempotente a `servicio.vencido`."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone

from djangom.texto import CampoBusqueda

from . import reloj
from .reloj import FINALES, GrupoEstado

TONOS = [("neutro", "Gris"), ("activo", "Azul"), ("aviso", "Ámbar"), ("bien", "Verde"), ("error", "Rojo")]


class Prioridad(models.TextChoices):
    BAJA = "baja", "Baja"
    MEDIA = "media", "Media"
    ALTA = "alta", "Alta"
    URGENTE = "urgente", "Urgente"


class Estado(models.Model):
    """Una columna del tablero. El `grupo` decide el comportamiento: transiciones, reloj y si cuenta como abierto.
    Con historia no se borra, se desactiva, y su grupo ya no cambia: dejaría a sus tickets con el reloj al revés."""

    nombre = models.CharField(max_length=60)
    orden = models.PositiveSmallIntegerField(default=0)
    grupo = models.CharField(max_length=10, choices=GrupoEstado.choices, default=GrupoEstado.ABIERTO)
    tono = models.CharField(max_length=10, choices=TONOS, default="neutro")
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "estado"
        verbose_name_plural = "estados"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"), name="dm_servicio_estado_unico",
                violation_error_message="Ya hay un estado con ese nombre.",
            )
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())
        if self.pk and self.tickets.exists():
            anterior = Estado.objects.filter(pk=self.pk).values_list("grupo", flat=True).first()
            if anterior != self.grupo:
                raise ValidationError({"grupo": "Este estado ya tiene tickets: su grupo no cambia. Crea otro estado."})

    @property
    def final(self) -> bool:
        return self.grupo in FINALES


class Categoria(models.Model):
    nombre = models.CharField(max_length=80)
    orden = models.PositiveSmallIntegerField(default=0)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "categoría"
        verbose_name_plural = "categorías"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"), name="dm_servicio_categoria_unica",
                violation_error_message="Esa categoría ya existe.",
            )
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())


class PoliticaTiempo(models.Model):
    """Horas de reloj corrido para responder y resolver. Una prioridad sin política no tiene vencimientos."""

    prioridad = models.CharField(max_length=10, choices=Prioridad.choices, unique=True)
    horas_respuesta = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    horas_resolucion = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        verbose_name = "política de tiempo"
        verbose_name_plural = "políticas de tiempo"
        constraints = [
            models.CheckConstraint(
                condition=Q(horas_respuesta__gte=1, horas_resolucion__gte=1), name="dm_servicio_politica_horas"
            )
        ]

    def __str__(self) -> str:
        return f"{self.get_prioridad_display()}: {self.horas_respuesta} h / {self.horas_resolucion} h"


class Ticket(models.Model):
    """`__str__` es el folio a propósito: el asunto puede venir de fuera y el str llega a la bitácora y a los eventos.

    `pausa_segundos` acumula lo que el reloj estuvo detenido y `detenido_desde` marca la pausa en curso. Los segundos de
    respuesta y de resolución se guardan al ocurrir, sin pausas, para promediarlos en SQL. `creado` no es auto_now_add:
    una importación conserva su fecha.
    """

    folio = models.CharField(max_length=40, unique=True, editable=False)
    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="tickets")
    asunto = models.CharField(max_length=200)
    descripcion = models.TextField("descripción", blank=True)
    prioridad = models.CharField(max_length=10, choices=Prioridad.choices, default=Prioridad.MEDIA)
    categoria = models.ForeignKey(
        Categoria, verbose_name="categoría", null=True, blank=True, on_delete=models.PROTECT, related_name="tickets"
    )
    estado = models.ForeignKey(Estado, on_delete=models.PROTECT, related_name="tickets")
    asignado = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    contaminado = models.BooleanField(default=False, editable=False, help_text="Asunto o descripción venidos de fuera.")
    vence_respuesta = models.DateTimeField("vence la respuesta", null=True, blank=True)
    vence_resolucion = models.DateTimeField("vence la resolución", null=True, blank=True)
    primera_respuesta = models.DateTimeField(null=True, blank=True)
    resuelto_en = models.DateTimeField(null=True, blank=True)
    cerrado_en = models.DateTimeField(null=True, blank=True)
    detenido_desde = models.DateTimeField(null=True, blank=True, editable=False)
    pausa_segundos = models.PositiveBigIntegerField(default=0, editable=False)
    segundos_respuesta = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    segundos_resolucion = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("folio", "asunto", "descripcion")

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "ticket"
        verbose_name_plural = "tickets"
        indexes = [
            models.Index(fields=["estado", "vence_resolucion"], name="dm_tkt_estado_vence"),
            models.Index(fields=["estado", "vence_respuesta"], name="dm_tkt_estado_responde"),
            models.Index(fields=["asignado", "estado"], name="dm_tkt_asignado"),
            models.Index(fields=["creado"], name="dm_tkt_creado"),
            models.Index(fields=["primera_respuesta"], name="dm_tkt_respondido"),
            models.Index(fields=["resuelto_en"], name="dm_tkt_resuelto"),
        ]

    def __str__(self) -> str:
        return self.folio

    def get_absolute_url(self) -> str:
        return reverse("djangom_servicio:detalle", args=[self.pk])

    def clean(self):
        self.asunto = " ".join((self.asunto or "").split())

    @property
    def reloj(self) -> reloj.Reloj:
        return reloj.de_ticket(self)


class Comentario(models.Model):
    """Público o interno. `externo`: lo escribió el cliente (no es respuesta nuestra) y `autor_externo` dice quién.
    Nada se borra ni se edita. `__str__` no lleva el texto: el texto interno no sale de la lectura que lo protege."""

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="comentarios")
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    autor_externo = models.CharField(max_length=120, blank=True)
    texto = models.TextField()
    publico = models.BooleanField("público", default=False)
    externo = models.BooleanField(default=False)
    contaminado = models.BooleanField(default=False, editable=False)
    creado = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["creado", "pk"]
        verbose_name = "comentario"
        verbose_name_plural = "comentarios"
        indexes = [models.Index(fields=["ticket", "publico", "creado"], name="dm_tkt_comentarios")]
        constraints = [
            models.CheckConstraint(condition=Q(externo=False) | Q(publico=True), name="dm_tkt_externo_es_publico")
        ]

    def __str__(self) -> str:
        return f"Comentario {self.pk}"


class AvisoVencimiento(models.Model):
    """Ya se publicó `servicio.vencido` de este ticket, tipo y fecha. La restricción única da la idempotencia, también
    con dos corridas simultáneas; un vencimiento recorrido es otra fecha y puede avisarse."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="avisos")
    tipo = models.CharField(max_length=10, choices=[("respuesta", "Respuesta"), ("resolucion", "Resolución")])
    vence = models.DateTimeField()
    publicado = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "aviso de vencimiento"
        verbose_name_plural = "avisos de vencimiento"
        constraints = [models.UniqueConstraint(fields=["ticket", "tipo", "vence"], name="dm_tkt_aviso_unico")]

    def __str__(self) -> str:
        return f"{self.ticket_id} {self.tipo} {self.vence:%Y-%m-%d %H:%M}"
