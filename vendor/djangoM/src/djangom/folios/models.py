"""Modelos de djangom.folios: la serie (cómo se ve el folio) y su consecutivo por periodo (el último número usado)."""

from datetime import date

from django.db import models

from .formato import FORMATO_POR_DEFECTO, Reinicio, formatear, periodo_de, validar_formato


class Serie(models.Model):
    """Una serie de folios por tipo de documento («pedidos», «cotizaciones», «clientes»…), la configura el proyecto.

    El formato se valida también al guardar (no solo en `full_clean`): una serie con un formato roto daría un error al
    momento de dar de alta un documento."""

    clave = models.CharField(max_length=40, unique=True)
    prefijo = models.CharField(max_length=20, blank=True)
    formato = models.CharField(max_length=100, default=FORMATO_POR_DEFECTO)
    relleno = models.PositiveSmallIntegerField(default=5, help_text="Dígitos del número, rellenado con ceros.")
    reinicio = models.CharField(max_length=10, choices=Reinicio.OPCIONES, default=Reinicio.NUNCA)

    class Meta:
        verbose_name = "serie de folios"
        verbose_name_plural = "series de folios"

    def __str__(self):
        return self.clave

    def save(self, *args, **kwargs):
        validar_formato(self.formato, self.reinicio)
        super().save(*args, **kwargs)

    def clean(self):
        validar_formato(self.formato, self.reinicio)

    def periodo_de(self, dia: date) -> str:
        return periodo_de(self.reinicio, dia)

    def formatear(self, numero: int, dia: date, prefijo: str | None = None) -> str:
        return formatear(
            self.formato,
            prefijo=self.prefijo if prefijo is None else prefijo,
            numero=numero,
            relleno=self.relleno,
            dia=dia,
        )


class Consecutivo(models.Model):
    """Último número usado de una serie en un periodo ('' si la serie no reinicia, '2026' o '2026-10' si sí).

    Se toma con select_for_update dentro de la transacción del documento (djangom.folios.servicios.siguiente)."""

    serie = models.ForeignKey(Serie, on_delete=models.CASCADE, related_name="consecutivos")
    periodo = models.CharField(max_length=7, blank=True)
    ultimo = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "consecutivo"
        verbose_name_plural = "consecutivos"
        constraints = [
            models.UniqueConstraint(fields=["serie", "periodo"], name="djangom_folios_consecutivo_unico"),
        ]

    def __str__(self):
        periodo = f" {self.periodo}" if self.periodo else ""
        return f"{self.serie_id}{periodo}: {self.ultimo}"
