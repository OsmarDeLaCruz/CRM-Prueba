"""Modelos de prueba: sin migraciones, la suite crea sus tablas directo."""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from djangom.auditoria.bitacora import Auditado


class Nota(models.Model):
    texto = models.CharField(max_length=200)
    detalle = models.CharField(max_length=200, blank=True, null=True)  # noqa: DJ001 - nulo a propósito: Concat con NULL
    telefono = models.CharField(max_length=40, blank=True)

    def __str__(self) -> str:
        return self.texto


class Linea(models.Model):
    """Una línea de negocio y quiénes la atienden: el «solo mis líneas» de las pruebas de djangom.permisos."""

    nombre = models.CharField(max_length=80)
    miembros = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="lineas_prueba")

    def __str__(self) -> str:
        return self.nombre


# --- djangom.auditoria ---------------------------------------------------------------------------------------


class Persona(models.Model):
    nombre = models.CharField(max_length=100)

    def __str__(self) -> str:
        return self.nombre

    def get_absolute_url(self) -> str:
        # La ficha de tests/actividades_urls.py, donde se prueba el include de djangom.actividades.
        return f"/personas/{self.pk}/"


class Ficha(models.Model):
    """Un registro con línea y responsable: el «solo lo mío» y el «solo mis líneas» de djangom.permisos."""

    titulo = models.CharField(max_length=80)
    linea = models.ForeignKey(Linea, on_delete=models.CASCADE, related_name="fichas")
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="fichas_prueba"
    )

    def __str__(self) -> str:
        return self.titulo


class FichaProxy(Ficha):
    """Un proxy de Ficha: djangom.firmas firma con la etiqueta del modelo concreto, como lo guarda ContentType."""

    class Meta:
        proxy = True


class Estado(models.TextChoices):
    ABIERTA = "abierta", "Abierta"
    EN_PROCESO = "en_proceso", "En proceso"
    CERRADA = "cerrada", "Cerrada"
    CANCELADA = "cancelada", "Cancelada"


class Caso(Auditado, models.Model):
    """Objeto auditado con pk entera: un campo de cada tipo que la bitácora tiene que saber mostrar."""

    titulo = models.CharField("título", max_length=100)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.ABIERTA)
    monto = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    vence = models.DateField("vence el", null=True, blank=True)
    responsable = models.ForeignKey(Persona, null=True, blank=True, on_delete=models.SET_NULL)
    urgente = models.BooleanField(default=False)
    alta = models.DateTimeField(null=True, blank=True)

    campos_auditados = ("titulo", "estado", "monto", "vence", "responsable", "urgente", "alta")

    def __str__(self) -> str:
        return self.titulo


class CasoUuid(models.Model):
    """Objeto auditado con pk UUID."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.ABIERTA)

    def __str__(self) -> str:
        return f"Caso {self.id}"


# --- djangom.importar -----------------------------------------------------------------------------------------


class Registro(models.Model):
    """Para djangom.importar: un campo de cada tipo que importa una columna, con la clave como llave."""

    class Tipo(models.TextChoices):
        ALTA = "alta", "Alta prioridad"
        NORMAL = "normal", "Normal"
        BAJA = "baja", "Baja prioridad"

    clave = models.CharField(max_length=20, unique=True)
    nombre = models.CharField("nombre", max_length=60)
    cantidad = models.IntegerField(null=True, blank=True)
    precio = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    fecha = models.DateField(null=True, blank=True)
    activo = models.BooleanField(default=False)
    telefono = models.CharField("teléfono", max_length=20, blank=True)
    tipo = models.CharField(max_length=10, choices=Tipo.choices, blank=True)
    notas = models.TextField(blank=True)

    def __str__(self) -> str:
        return self.nombre


# --- djangom.hoja ---------------------------------------------------------------------------------------------


class Cuenta(models.Model):
    """Para djangom.hoja: un campo por cada editor, con línea para el alcance por fila y un clean de modelo."""

    nombre = models.CharField(max_length=60)
    telefono = models.CharField("teléfono", max_length=20, blank=True)
    cantidad = models.PositiveIntegerField(null=True, blank=True)
    saldo = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    vence = models.DateField("vence el", null=True, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.ABIERTA)
    activa = models.BooleanField(default=True)
    responsable = models.ForeignKey(Persona, null=True, blank=True, on_delete=models.SET_NULL)
    linea = models.ForeignKey(Linea, null=True, blank=True, on_delete=models.SET_NULL, related_name="cuentas")
    alta = models.DateTimeField(null=True, blank=True)
    actualizado = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        if self.estado == Estado.CERRADA and self.saldo:
            raise ValidationError({"estado": "No se puede cerrar con saldo pendiente."})


# --- djangom.contactos ----------------------------------------------------------------------------------------


class Pedido(models.Model):
    """Lo que otro módulo (ventas) colgaría de un contacto: la fusión debe moverlo aunque su relación esté oculta
    (related_name="+") y proteja el borrado."""

    folio = models.CharField(max_length=20)
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    proveedores = models.ManyToManyField("djangom_contactos.Contacto", blank=True, related_name="pedidos_surtidos")

    def __str__(self) -> str:
        return self.folio


class FichaFiscal(models.Model):
    """El OneToOne con que un proyecto extiende a Contacto (docs/dominio.md): dos no se pueden juntar."""

    contacto = models.OneToOneField("djangom_contactos.Contacto", on_delete=models.CASCADE, related_name="ficha_prueba")
    clave = models.CharField(max_length=20)

    def __str__(self) -> str:
        return self.clave


# --- djangom.tablero ------------------------------------------------------------------------------------------


class Encargo(models.Model):
    """Un registro con etapa y responsable: las columnas y el «solo lo mío» de las pruebas de djangom.tablero."""

    class Etapa(models.TextChoices):
        NUEVO = "nuevo", "Nuevo"
        EN_CURSO = "en_curso", "En curso"
        REVISION = "revision", "En revisión"
        LISTO = "listo", "Listo"
        ARCHIVADO = "archivado", "Archivado"

    titulo = models.CharField(max_length=100)
    etapa = models.CharField(max_length=12, choices=Etapa.choices, default=Etapa.NUEVO)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="encargos_prueba"
    )
    alta = models.IntegerField(default=0)  # el orden dentro de la columna

    def __str__(self) -> str:
        return self.titulo


# --- djangom.campos -------------------------------------------------------------------------------------------


class Expediente(models.Model):
    """Registro con `extra`, responsable para el «solo lo mío» y auto_now: el destino de los campos personalizados."""

    titulo = models.CharField(max_length=100, unique=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="expedientes_prueba"
    )
    extra = models.JSONField(default=dict, blank=True)
    actualizado = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.titulo


# --- djangom.despliegue.demo ----------------------------------------------------------------------------------


class Seguimiento(models.Model):
    """Un registro con `extra` que cuelga con CASCADE de un contacto: si el contacto es demo y él no, es dato real."""

    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.CASCADE, related_name="+")
    nota = models.CharField(max_length=100)
    extra = models.JSONField(default=dict, blank=True)

    def __str__(self) -> str:
        return self.nota
