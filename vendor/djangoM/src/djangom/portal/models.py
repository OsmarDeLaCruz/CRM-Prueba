"""Modelos de djangom.portal. Una CuentaPortal no es un usuario: no tiene grupos, rol, is_staff ni is_authenticated, y
ninguna función de `permisos` o `auth` la reconoce."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class CuentaPortal(models.Model):
    """Una persona de afuera que entra a ver lo de un contacto. `contrasena` vacía: invitada, sin contraseña todavía."""

    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="cuentas_portal")
    correo = models.EmailField(unique=True)
    nombre = models.CharField(max_length=200, blank=True)
    contrasena = models.CharField("contraseña (hash)", max_length=128, blank=True, editable=False)
    activa = models.BooleanField(default=True)
    invitada_en = models.DateTimeField("invitada el", null=True, blank=True)
    invitada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revocada_en = models.DateTimeField("revocada el", null=True, blank=True)
    revocada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    ultimo_acceso = models.DateTimeField("último acceso", null=True, blank=True)
    creada = models.DateTimeField(default=timezone.now)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "cuenta del portal"
        verbose_name_plural = "cuentas del portal"

    def __str__(self) -> str:
        return self.nombre or self.correo

    @property
    def pendiente(self) -> bool:
        return not self.contrasena

    @property
    def puede_entrar(self) -> bool:
        """Se lee en cada petición: un contacto archivado corta a sus cuentas igual que una revocación."""
        return self.activa and self.contacto.activo

    @property
    def email(self) -> str:
        """Para los validadores de contraseña del proyecto, que comparan contra este atributo."""
        return self.correo


class Motivo(models.TextChoices):
    INVITACION = "invitacion", "Invitación"
    RECUPERAR = "recuperar", "Recuperar contraseña"


class TokenPortal(models.Model):
    """Enlace de un solo uso. Solo se guarda el hash: quien lea la base no puede armar un enlace."""

    cuenta = models.ForeignKey(CuentaPortal, on_delete=models.CASCADE, related_name="tokens")
    hash = models.CharField(max_length=64, unique=True)
    motivo = models.CharField(max_length=12, choices=Motivo.choices)
    creado = models.DateTimeField(default=timezone.now)
    vence = models.DateTimeField()
    usado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "enlace del portal"
        verbose_name_plural = "enlaces del portal"

    def __str__(self) -> str:
        return f"Enlace {self.pk} ({self.motivo})"


class SesionPortal(models.Model):
    """Sesión del cliente, sin relación con django.contrib.sessions. Solo se guarda el hash de la cookie."""

    cuenta = models.ForeignKey(CuentaPortal, on_delete=models.CASCADE, related_name="sesiones")
    hash = models.CharField(max_length=64, unique=True)
    creada = models.DateTimeField(default=timezone.now)
    visto = models.DateTimeField(default=timezone.now)
    vence = models.DateTimeField()

    class Meta:
        verbose_name = "sesión del portal"
        verbose_name_plural = "sesiones del portal"

    def __str__(self) -> str:
        return f"Sesión {self.pk}"


class EventoAcceso(models.TextChoices):
    ENTRADA = "entrada", "Entró"
    ENTRADA_FALLIDA = "entrada_fallida", "Intento fallido"
    SALIDA = "salida", "Salió"
    RECUPERACION = "recuperacion", "Pidió recuperar"
    ENLACE_USADO = "enlace_usado", "Usó un enlace"
    ENLACE_INVALIDO = "enlace_invalido", "Enlace inválido"
    DESCARGA = "descarga", "Descargó un archivo"
    SUBIDA = "subida", "Subió un archivo"
    SOLICITUD = "solicitud", "Creó una solicitud"


class Acceso(models.Model):
    """Bitácora de lo que pasa en la puerta, y la base del límite de tasa. `correo_hash` en vez del correo: un intento
    con un correo ajeno no deja ese correo en claro. `ip` es texto para no reventar en un inet de Postgres si un proxy
    manda basura."""

    cuenta = models.ForeignKey(CuentaPortal, null=True, blank=True, on_delete=models.SET_NULL, related_name="accesos")
    evento = models.CharField(max_length=16, choices=EventoAcceso.choices)
    correo_hash = models.CharField(max_length=64, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    detalle = models.CharField(max_length=200, blank=True)
    momento = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-momento", "-pk"]
        verbose_name = "acceso al portal"
        verbose_name_plural = "accesos al portal"
        indexes = [
            models.Index(fields=["evento", "correo_hash", "momento"], name="dm_portal_tasa_correo"),
            models.Index(fields=["evento", "ip", "momento"], name="dm_portal_tasa_ip"),
            models.Index(fields=["cuenta", "momento"], name="dm_portal_acceso_cuenta"),
        ]

    def __str__(self) -> str:
        return f"{self.get_evento_display()} ({self.momento:%Y-%m-%d %H:%M})"


class AdjuntoVisible(models.Model):
    """La marca de que el personal decidió mostrar este archivo. Sin fila, el archivo no sale, aunque su dueño sea del
    cliente; con fila, además el dueño tiene que estar en el alcance de la cuenta al momento de bajarlo."""

    adjunto = models.OneToOneField("djangom_adjuntos.Adjunto", on_delete=models.CASCADE, related_name="visible_portal")
    marcado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    marcado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "adjunto visible en el portal"
        verbose_name_plural = "adjuntos visibles en el portal"

    def __str__(self) -> str:
        return f"Adjunto {self.adjunto_id} visible"


class EstatusRevision(models.TextChoices):
    RECIBIDO = "recibido", "Recibido"
    APROBADO = "aprobado", "Aprobado"
    RECHAZADO = "rechazado", "Rechazado"


class RevisionDocumento(models.Model):
    """Lo que el personal dice de un archivo que subió el cliente."""

    adjunto = models.OneToOneField("djangom_adjuntos.Adjunto", on_delete=models.PROTECT, related_name="revision_portal")
    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    cuenta = models.ForeignKey(CuentaPortal, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    estatus = models.CharField(max_length=10, choices=EstatusRevision.choices, default=EstatusRevision.RECIBIDO)
    motivo = models.TextField(blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    revisado_en = models.DateTimeField(null=True, blank=True)
    contaminado = models.BooleanField(default=True, editable=False)
    creado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "revisión de documento"
        verbose_name_plural = "revisiones de documentos"
        indexes = [models.Index(fields=["estatus", "creado"], name="dm_portal_revision_estatus")]

    def __str__(self) -> str:
        return f"Revisión {self.pk}"


class EstadoSolicitud(models.TextChoices):
    NUEVA = "nueva", "Recibida"
    EN_PROCESO = "en_proceso", "En proceso"
    ATENDIDA = "atendida", "Atendida"
    RECHAZADA = "rechazada", "Rechazada"


class Solicitud(models.Model):
    """Lo que un cliente pide desde el portal. `asunto` y `detalle` son texto de terceros; `respuesta` la ve el cliente."""

    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    cuenta = models.ForeignKey(CuentaPortal, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    asunto = models.CharField(max_length=200)
    detalle = models.TextField(blank=True)
    estado = models.CharField(max_length=12, choices=EstadoSolicitud.choices, default=EstadoSolicitud.NUEVA)
    respuesta = models.TextField(blank=True)
    atendida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    atendida_en = models.DateTimeField(null=True, blank=True)
    contaminado = models.BooleanField(default=True, editable=False)
    creada = models.DateTimeField(default=timezone.now)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "solicitud del portal"
        verbose_name_plural = "solicitudes del portal"
        indexes = [models.Index(fields=["estado", "creada"], name="dm_portal_solicitud_estado")]

    def __str__(self) -> str:
        return self.asunto
