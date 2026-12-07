"""Modelos de djangom.adjuntos: tipos de documento del expediente y archivos sobre cualquier registro."""

import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone

from djangom.conf import ajuste


def _lista(texto: str) -> list[str]:
    return [e for e in (p.strip().lower().lstrip(".") for p in (texto or "").replace(";", ",").split(",")) if e]


class TipoDocumento(models.Model):
    """Un documento del expediente: «Acta constitutiva», «Comprobante de domicilio» (cimejal TipoDocumento).

    `modelos`: a qué modelos aplica (vacío: a todos). Lo que en cimejal era `aplica_a` por tipo de persona se resuelve
    con DJANGOM["ADJUNTOS_TIPOS_PARA"], una función (objeto, queryset) → queryset del proyecto.
    `extensiones`: «pdf, jpg» para pedir solo esas (vacío: las de ADJUNTOS_EXTENSIONES).
    `vigencia_dias`: un archivo de este tipo vence tantos días después de subirse, si no se le da otra fecha.
    """

    nombre = models.CharField(max_length=160, unique=True)
    descripcion = models.CharField("descripción", max_length=255, blank=True)
    modelos = models.ManyToManyField(ContentType, blank=True, related_name="+", verbose_name="aplica a")
    requerido = models.BooleanField(default=False)
    extensiones = models.CharField(max_length=200, blank=True, help_text="Separadas por coma: «pdf, jpg».")
    vigencia_dias = models.PositiveIntegerField("vigencia (días)", null=True, blank=True)
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "tipo de documento"
        verbose_name_plural = "tipos de documento"

    def __str__(self) -> str:
        return self.nombre

    @property
    def lista_extensiones(self) -> list[str]:
        return _lista(self.extensiones)


def ruta_adjunto(instancia: "Adjunto", nombre: str) -> str:
    """adjuntos/2026/10/<32 hex>.pdf: sin el nombre original ni el id del dueño (ni datos personales en el bucket ni
    rutas adivinables). La extensión es la ya validada (servicios.revisar), no la que mandó el navegador."""
    _, punto, extension = nombre.rpartition(".")
    extension = extension.lower() if punto and extension.isalnum() and len(extension) <= 10 else ""
    carpeta = ajuste("ADJUNTOS_CARPETA", "adjuntos").strip("/")
    return f"{carpeta}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}{'.' + extension if extension else ''}"


class Adjunto(models.Model):
    """Un archivo sobre cualquier registro (cimejal Archivo, que colgaba solo de Empresa).

    `object_id` es texto, como en djangom.auditoria: cabe una pk entera o un UUID (sin guiones).
    Versiones (Creativo Diseno/VersionDiseno): todas las de un documento comparten `grupo`; la nueva apunta con
    `reemplaza` a la que sustituye y solo una tiene `actual`. Ninguna se borra: archivar marca el grupo entero.
    `mime` sale del contenido (firmas.detectar), nunca de la extensión ni del navegador; `sha256` del contenido.
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    object_id = models.CharField(max_length=64)
    objeto = GenericForeignKey("content_type", "object_id")
    tipo = models.ForeignKey(
        TipoDocumento, null=True, blank=True, on_delete=models.PROTECT, related_name="adjuntos",
        verbose_name="documento",
    )  # fmt: skip
    archivo = models.FileField(upload_to=ruta_adjunto, max_length=300)
    nombre = models.CharField("nombre original", max_length=255)
    tamano = models.PositiveBigIntegerField("tamaño (bytes)")
    mime = models.CharField("tipo de contenido", max_length=100)
    sha256 = models.CharField(max_length=64, db_index=True)
    descripcion = models.CharField("descripción", max_length=255, blank=True)
    subido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    subido_en = models.DateTimeField(default=timezone.now)
    vence = models.DateField(null=True, blank=True)
    grupo = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    version = models.PositiveIntegerField("versión", default=1)
    reemplaza = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reemplazado_por"
    )
    actual = models.BooleanField(default=True)
    archivado = models.BooleanField(default=False)
    archivado_en = models.DateTimeField(null=True, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-subido_en", "-pk"]
        verbose_name = "adjunto"
        verbose_name_plural = "adjuntos"
        indexes = [models.Index(fields=["content_type", "object_id", "actual"], name="dm_adjuntos_objeto")]
        constraints = [
            models.UniqueConstraint(fields=["grupo", "version"], name="dm_adjuntos_version_unica"),
            models.UniqueConstraint(fields=["grupo"], condition=models.Q(actual=True), name="dm_adjuntos_una_actual"),
        ]

    def __str__(self) -> str:
        return self.nombre

    @property
    def extension(self) -> str:
        return self.nombre.rpartition(".")[2].lower() if "." in self.nombre else ""

    @property
    def en_linea(self) -> bool:
        """PDF e imágenes se abren en el navegador; lo demás se descarga."""
        return self.mime in MIME_EN_LINEA

    def vencido(self, hoy=None) -> bool:
        """Vence al terminar el día de `vence`: ese día todavía vale."""
        return self.vence is not None and self.vence < (hoy or timezone.localdate())


MIME_EN_LINEA = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"}
