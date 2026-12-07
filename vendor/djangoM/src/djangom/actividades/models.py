"""Modelos de djangom.actividades: la actividad (tarea o recordatorio) y la marca de cada aviso enviado."""

from datetime import datetime

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from djangom.conf import ajuste

TIPOS_DEFECTO = (
    ("llamada", "Llamada"),
    ("correo", "Correo"),
    ("reunion", "Reunión"),
    ("visita", "Visita"),
    ("tarea", "Tarea"),
    ("otro", "Otro"),
)


def tipos() -> list[tuple[str, str]]:
    """Los tipos de actividad del proyecto (DJANGOM["ACTIVIDADES_TIPOS"]) o los de siempre.

    Es el `choices` del campo como función: cambiar los tipos en settings no pide una migración.
    """
    return [(str(valor), str(etiqueta)) for valor, etiqueta in ajuste("ACTIVIDADES_TIPOS", TIPOS_DEFECTO)]


def tipo_por_defecto() -> str:
    """ACTIVIDADES_TIPO_DEFECTO si es uno de los tipos; si no, «tarea» o el primero."""
    valores = [valor for valor, _ in tipos()]
    for candidato in (ajuste("ACTIVIDADES_TIPO_DEFECTO", "tarea"), "tarea"):
        if candidato in valores:
            return candidato
    return valores[0] if valores else "tarea"


def orden():
    """Del día más viejo al más lejano; en el mismo día, primero las de todo el día y luego por hora. Igual en
    SQLite (nulos primero) y en Postgres (nulos al final si no se dice)."""
    return ["vence", F("hora").asc(nulls_first=True), "pk"]


class Estado(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    HECHA = "hecha", "Hecha"
    CANCELADA = "cancelada", "Cancelada"


class Actividad(models.Model):
    """Algo que alguien tiene que hacer en una fecha: llamar, visitar, enviar, revisar (cimejal Tarea).

    `vence` es el día y `hora` la hora opcional, en la zona horaria del proyecto (cimejal: fecha + hora). Así «hoy»
    y «vencida» son comparaciones de días contra `timezone.localdate()`, sin que la medianoche UTC mueva nada.
    El objeto relacionado es opcional (una tarea suelta vale): `content_type` + `object_id` de texto, como
    djangom.auditoria.Registro, con `objeto_texto` para pintar la lista sin leer cada objeto. `anterior` encadena
    el seguimiento: completar con «programar siguiente» deja la nueva apuntando a la que se cerró.
    Nada se borra: se cancela, con su motivo en `resultado`.
    """

    tipo = models.CharField(max_length=30, choices=tipos, default=tipo_por_defecto)
    titulo = models.CharField("título", max_length=200)
    notas = models.TextField(blank=True)
    vence = models.DateField("fecha")
    hora = models.TimeField(null=True, blank=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="actividades_a_cargo",
    )
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    resultado = models.TextField(blank=True)
    cerrada_en = models.DateTimeField("cerrada el", null=True, blank=True)
    cerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="tipo de registro"
    )
    object_id = models.CharField("registro", max_length=64, blank=True)
    objeto = GenericForeignKey("content_type", "object_id")
    objeto_texto = models.CharField("relacionado con", max_length=200, blank=True)
    anterior = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="siguientes",
        verbose_name="seguimiento de",
    )
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creada_en = models.DateTimeField("creada el", default=timezone.now, editable=False)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = orden()
        verbose_name = "actividad"
        verbose_name_plural = "actividades"
        indexes = [
            models.Index(fields=["estado", "vence"], name="dm_actividad_estado"),
            models.Index(fields=["responsable", "estado", "vence"], name="dm_actividad_responsable"),
            models.Index(fields=["content_type", "object_id", "estado"], name="dm_actividad_objeto"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(content_type__isnull=True, object_id="") | Q(content_type__isnull=False) & ~Q(object_id=""),
                name="dm_actividad_objeto_completo",
            ),
            models.CheckConstraint(
                condition=Q(estado=Estado.PENDIENTE, cerrada_en__isnull=True)
                | ~Q(estado=Estado.PENDIENTE) & Q(cerrada_en__isnull=False),
                name="dm_actividad_cierre_con_fecha",
            ),
        ]

    def __str__(self) -> str:
        return self.titulo

    @property
    def pendiente(self) -> bool:
        return self.estado == Estado.PENDIENTE

    def vencida_al(self, hoy) -> bool:
        return self.pendiente and self.vence < hoy

    @property
    def vencida(self) -> bool:
        return self.vencida_al(timezone.localdate())

    @property
    def es_hoy(self) -> bool:
        return self.vence == timezone.localdate()

    @property
    def vence_en(self) -> datetime | None:
        """El instante con hora, en la zona del proyecto; None si no tiene hora (cuenta el día entero)."""
        if self.hora is None:
            return None
        return timezone.make_aware(datetime.combine(self.vence, self.hora))

    @property
    def tono(self) -> str:
        """El `data-tono` del chip de estado de djangom.ui."""
        if self.estado == Estado.HECHA:
            return "bien"
        if self.estado == Estado.CANCELADA:
            return "neutro"
        hoy = timezone.localdate()
        if self.vence < hoy:
            return "error"
        return "activo" if self.vence == hoy else "neutro"

    @property
    def url_objeto(self) -> str:
        """La página del objeto relacionado (su get_absolute_url) o vacío. Lee el objeto: en una lista, con
        prefetch_related("objeto")."""
        if not self.content_type_id:
            return ""
        objeto = self.objeto
        url = getattr(objeto, "get_absolute_url", None)
        return url() if callable(url) else ""


class EstadoRecordatorio(models.TextChoices):
    APARTADO = "apartado", "Apartado"
    ENVIADO = "enviado", "Enviado"


class RecordatorioEnviado(models.Model):
    """La marca de un aviso por correo: a lo más uno por usuario, día y clase de aviso (cimejal).

    Se aparta en una transacción corta antes de mandar y el correo sale fuera de ella (enviar_recordatorios, T1-04):
    si el correo sale pasa a «enviado»; si falla se borra y la siguiente corrida lo reintenta; si dos corridas
    coinciden, la segunda choca con la restricción única. «apartado» que no avanza = el proceso murió a media entrega;
    pasado ACTIVIDADES_APARTADO_VENCE_MIN se reintenta. Mientras está apartado, `enviado_en` es cuándo se apartó.
    """

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    fecha = models.DateField()
    aviso = models.CharField(max_length=30, default="resumen_diario")
    correo = models.EmailField(blank=True)
    num_actividades = models.PositiveIntegerField(default=0)
    enviado_en = models.DateTimeField(default=timezone.now)
    estado = models.CharField(max_length=10, choices=EstadoRecordatorio.choices, default=EstadoRecordatorio.ENVIADO)

    class Meta:
        verbose_name = "recordatorio enviado"
        verbose_name_plural = "recordatorios enviados"
        constraints = [
            models.UniqueConstraint(fields=["usuario", "fecha", "aviso"], name="dm_recordatorio_unico"),
        ]

    def __str__(self) -> str:
        return f"{self.aviso} {self.fecha} → {self.correo}"
