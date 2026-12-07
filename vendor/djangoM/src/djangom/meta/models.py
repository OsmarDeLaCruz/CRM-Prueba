"""Modelos de djangom.meta. Ni el secreto de la app ni la llave de cifrado viven en la base: están en los ajustes."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class EstadoCuenta(models.TextChoices):
    ACTIVA = "activa", "Activa"
    REAUTORIZAR = "reautorizar", "Requiere reautorizar"


class CuentaMeta(models.Model):
    """Un token de un activo de Meta. `clave` es lo que un canal nombra en `Bandeja.credencial`. `token_cifrado` sin
    límite de largo: Meta dice que un token es opaco y de largo variable. `renovacion` es el nombre de un renovador
    registrado en `tokens`, o «manual»."""

    clave = models.SlugField(max_length=80, unique=True)
    nombre = models.CharField(max_length=120)
    tipo = models.CharField(max_length=20)
    id_externo = models.CharField(max_length=64, blank=True)
    token_cifrado = models.TextField()
    expira_en = models.DateTimeField(null=True, blank=True)
    renovacion = models.CharField(max_length=30, default="manual")
    estado = models.CharField(max_length=12, choices=EstadoCuenta.choices, default=EstadoCuenta.ACTIVA)
    error = models.TextField(blank=True)
    renovada_en = models.DateTimeField(null=True, blank=True)
    avisada_en = models.DateTimeField(null=True, blank=True)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["clave"]
        verbose_name = "cuenta de Meta"
        verbose_name_plural = "cuentas de Meta"

    def __str__(self):
        return self.clave


class EstadoEvento(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    ENRUTADO = "enrutado", "Enrutado"
    SIN_DESTINO = "sin_destino", "Sin destino"
    IGNORADO = "ignorado", "Ignorado"
    INVALIDO = "invalido", "Inválido"


class EventoMeta(models.Model):
    """El POST tal como llegó, ya con la firma revisada: se guarda antes de enrutar. `sin_destino` conserva lo que llegó
    para un número aún sin bandeja; se vuelve a enrutar al conectarlo, y si no, cae con la retención."""

    objeto = models.CharField(max_length=40, blank=True)
    id_evento = models.CharField(max_length=64, unique=True)
    crudo = models.BinaryField()
    estado = models.CharField(max_length=12, choices=EstadoEvento.choices, default=EstadoEvento.PENDIENTE)
    intentos = models.PositiveSmallIntegerField(default=0)
    proximo_intento = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    recibido_en = models.DateTimeField(default=timezone.now)
    enrutado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-pk"]
        verbose_name = "evento de Meta"
        verbose_name_plural = "eventos de Meta"
        indexes = [
            models.Index(fields=["proximo_intento"], condition=Q(estado="pendiente"), name="dm_meta_ev_pend"),
            models.Index(fields=["estado", "objeto"], name="dm_meta_ev_estado"),
        ]

    def __str__(self):
        return f"Evento {self.objeto} {self.pk}"


class IntentoAlta(models.Model):
    """Lo que hace de un solo uso al estado firmado del botón de alta. El estado en sí no se guarda: solo su `nonce`, que al
    usarse queda marcado."""

    nonce = models.CharField(max_length=64, unique=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    creado = models.DateTimeField(default=timezone.now)
    usado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "intento de alta de WhatsApp"
        verbose_name_plural = "intentos de alta de WhatsApp"

    def __str__(self):
        return f"Intento {self.pk}"


class PasoAlta(models.TextChoices):
    """El paso que falta, en orden. Es lo que permite retomar: cada uno se confirma en la base antes del siguiente."""

    CANJE = "canje", "Canje del código"
    VERIFICAR = "verificar", "Verificación de la cuenta"
    SUSCRIBIR = "suscribir", "Suscripción de la cuenta a la app"
    REGISTRAR = "registrar", "Registro del número"
    BANDEJA = "bandeja", "Alta de la bandeja"
    COMPLETA = "completa", "Completa"


class AltaWhatsapp(models.Model):
    """Un número dado de alta con Embedded Signup. `phone_number_id` único es lo que impide duplicar: otra vuelta por el
    mismo número retoma esta fila. El token vive aquí cifrado hasta que pasa a su `CuentaMeta`, y el PIN hasta que el número
    queda registrado. `error` cita a Meta: es texto de un tercero."""

    phone_number_id = models.CharField(max_length=64, unique=True)
    waba_id = models.CharField(max_length=64)
    business_id = models.CharField(max_length=64, blank=True)
    nombre = models.CharField(max_length=120, blank=True)
    paso = models.CharField(max_length=12, choices=PasoAlta.choices, default=PasoAlta.CANJE)
    error = models.TextField(blank=True)
    token_cifrado = models.TextField(blank=True)
    pin_cifrado = models.TextField(blank=True)
    token_expira_en = models.DateTimeField(null=True, blank=True)
    cuenta = models.ForeignKey(CuentaMeta, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creada = models.DateTimeField(default=timezone.now)
    actualizada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-actualizada", "-pk"]
        verbose_name = "alta de WhatsApp"
        verbose_name_plural = "altas de WhatsApp"

    def __str__(self):
        return f"Alta {self.phone_number_id}"

    def pasos(self) -> list[dict]:
        """Cada paso con su estado: hecho, fallo o pendiente."""
        orden = [p for p in PasoAlta if p != PasoAlta.COMPLETA]
        actual = len(orden) if self.paso == PasoAlta.COMPLETA else orden.index(PasoAlta(self.paso))
        filas = []
        for indice, paso in enumerate(orden):
            estado = "hecho" if indice < actual else "fallo" if indice == actual and self.error else "pendiente"
            filas.append({"paso": paso.value, "nombre": paso.label, "estado": estado})
        return filas
