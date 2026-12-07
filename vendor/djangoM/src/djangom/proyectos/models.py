"""Modelos de djangom.proyectos: Proyecto, PaqueteHoras (horas contratadas), RegistroHoras (horas trabajadas) y
EnvioReporte (la marca de cada reporte semanal al cliente).

Nada con historia se borra: un paquete se cancela (`activo`), unas horas se anulan (`anulado`), y las FK protegen.
Todo cambio pasa por servicios.py, que deja la bitácora.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from djangom.conf import ajuste

ESTADOS_DEFECTO = (("abierto", "Abierto"), ("cerrado", "Cerrado"))
HORAS_MINIMAS = Decimal("0.01")
HORAS_POR_REGISTRO = Decimal("24")


def estados() -> list[tuple[str, str]]:
    """DJANGOM["PROYECTOS_ESTADOS"]. Es `choices` como función: cambiar el catálogo en settings no pide migración."""
    return [(str(v), str(e)) for v, e in ajuste("PROYECTOS_ESTADOS", ESTADOS_DEFECTO)]


def estado_inicial() -> str:
    return estados()[0][0]


def estados_cerrados() -> set[str]:
    return {str(e) for e in ajuste("PROYECTOS_ESTADOS_CERRADOS", ["cerrado"])}


class Proyecto(models.Model):
    """Trabajo para un contacto. A él se cargan las horas y contra él se miden las contratadas.

    `miembros` es quien puede cargarle horas sin ser su responsable: sin eso, con el alcance por persona, nadie más que
    el responsable podría registrar la primera hora. `aviso_agotamiento` recuerda que ya se publicó el evento de «por
    agotarse», para mandarlo una vez cada vez que cruza el umbral y no con cada hora."""

    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="proyectos")
    nombre = models.CharField(max_length=200)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="proyectos_a_cargo"
    )
    miembros = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="proyectos_en_equipo")
    estado = models.CharField(max_length=30, choices=estados, default=estado_inicial)
    inicio = models.DateField(null=True, blank=True)
    fin = models.DateField(null=True, blank=True)
    extra = models.JSONField(default=dict, blank=True)
    reporte_semanal = models.BooleanField("reporte semanal al cliente", default=False)
    correo_reporte = models.EmailField(
        "correo del reporte", blank=True, help_text="Vacío: el correo del contacto."
    )
    aviso_agotamiento = models.BooleanField(default=False, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "proyecto"
        verbose_name_plural = "proyectos"
        ordering = ["contacto__nombre", "nombre", "pk"]
        indexes = [models.Index(fields=["contacto", "estado"], name="dm_proyecto_contacto")]
        constraints = [
            models.CheckConstraint(
                condition=Q(inicio__isnull=True) | Q(fin__isnull=True) | Q(fin__gte=F("inicio")),
                name="dm_proyecto_fechas",
                violation_error_message="El fin no puede ser antes del inicio.",
            )
        ]

    def __str__(self) -> str:
        return self.nombre

    def get_absolute_url(self) -> str:
        return reverse("djangom_proyectos:detalle", args=[self.pk])

    @property
    def cerrado(self) -> bool:
        return self.estado in estados_cerrados()

    @property
    def destinatario_reporte(self) -> str:
        return self.correo_reporte or self.contacto.correo


class PaqueteHoras(models.Model):
    """Horas contratadas para un proyecto: cada recarga es un paquete. Sin `vence`, no caduca."""

    proyecto = models.ForeignKey(Proyecto, on_delete=models.PROTECT, related_name="paquetes")
    horas = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(HORAS_MINIMAS)])
    inicio = models.DateField("vigente desde", default=timezone.localdate)
    vence = models.DateField("vigente hasta", null=True, blank=True)
    notas = models.TextField(blank=True)
    activo = models.BooleanField(default=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "paquete de horas"
        verbose_name_plural = "paquetes de horas"
        ordering = ["inicio", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(horas__gt=0), name="dm_paquete_horas_positivas",
                violation_error_message="Las horas contratadas deben ser más que cero.",
            ),
            models.CheckConstraint(
                condition=Q(vence__isnull=True) | Q(vence__gte=F("inicio")), name="dm_paquete_vigencia",
                violation_error_message="La vigencia no puede terminar antes de empezar.",
            ),
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.horas} h desde {self.inicio:%d/%m/%Y}"


class RegistroHoras(models.Model):
    """Horas de una persona en un proyecto, un día. Solo `facturable` consume paquete."""

    proyecto = models.ForeignKey(Proyecto, on_delete=models.PROTECT, related_name="horas")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="horas_registradas")
    fecha = models.DateField(default=timezone.localdate)
    horas = models.DecimalField(
        max_digits=4, decimal_places=2,
        validators=[MinValueValidator(HORAS_MINIMAS), MaxValueValidator(HORAS_POR_REGISTRO)],
    )  # fmt: skip
    descripcion = models.TextField("descripción", blank=True)
    facturable = models.BooleanField(default=True)
    anulado = models.BooleanField(default=False, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "registro de horas"
        verbose_name_plural = "registros de horas"
        ordering = ["-fecha", "-pk"]
        indexes = [
            models.Index(fields=["proyecto", "fecha"], name="dm_horas_proyecto"),
            models.Index(fields=["usuario", "fecha"], name="dm_horas_usuario"),
            models.Index(fields=["fecha"], name="dm_horas_fecha"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(horas__gt=0, horas__lte=HORAS_POR_REGISTRO), name="dm_horas_rango",
                violation_error_message="Las horas de un registro van de más de cero a 24.",
            )
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.horas} h · {self.fecha:%d/%m/%Y}"


class EstadoEnvio(models.TextChoices):
    APARTADO = "apartado", "Apartado"
    ENVIADO = "enviado", "Enviado"


class EnvioReporte(models.Model):
    """Un reporte semanal al cliente: a lo más uno por proyecto y semana (hatch-crm fedda0c).

    Se aparta en una transacción corta antes de mandar y el correo sale fuera de ella (docs/dominio.md «Escritura»): si
    sale pasa a «enviado»; si falla se borra y la siguiente corrida lo reintenta; si dos corridas coinciden, la segunda
    choca con la restricción única. «apartado» que no avanza = el proceso murió a media entrega; pasado
    PROYECTOS_REPORTE_APARTADO_VENCE_MIN se reaparta. `apartado` es cuándo se apartó por última vez."""

    proyecto = models.ForeignKey(Proyecto, on_delete=models.PROTECT, related_name="envios_reporte")
    semana = models.DateField("lunes de la semana")
    correo = models.EmailField()
    horas = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"))
    estado = models.CharField(max_length=10, choices=EstadoEnvio.choices, default=EstadoEnvio.APARTADO)
    apartado = models.DateTimeField(default=timezone.now)
    enviado = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "envío de reporte semanal"
        verbose_name_plural = "envíos de reporte semanal"
        ordering = ["-semana", "pk"]
        constraints = [models.UniqueConstraint(fields=["proyecto", "semana"], name="dm_reporte_una_vez_por_semana")]

    def __str__(self) -> str:
        return f"{self.proyecto} · semana del {self.semana:%d/%m/%Y}"
