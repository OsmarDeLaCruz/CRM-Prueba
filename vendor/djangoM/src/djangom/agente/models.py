"""Consumo de la API de Anthropic por el bucle de agente: una fila por llamada, para los topes de gasto.

Aparte de `ConsumoIA` de djangom.automatizaciones a propósito: aquel cuelga de una regla y su ejecución, y este de una
persona (o cuenta de servicio), una vía y un hilo (la conversación del asistente, la del chatbot). Así `agente` no
depende de que `automatizaciones` esté instalada, y ninguna de las dos tablas cambia para servir a la otra.
"""

from django.conf import settings
from django.db import models


class ConsumoAgente(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="consumos_agente"
    )
    via = models.CharField(max_length=20)
    # La conversación a la que se carga el gasto («asistente:12», «chatbot:7»); la nombra quien llama a `correr`.
    hilo = models.CharField(max_length=64)
    dia = models.DateField()
    modelo = models.CharField(max_length=60)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_cache_escritos = models.PositiveIntegerField(default=0)
    tokens_cache_leidos = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)
    costo_usd = models.DecimalField(max_digits=12, decimal_places=6)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "consumo del agente"
        verbose_name_plural = "consumos del agente"
        indexes = [
            models.Index(fields=["dia", "usuario"], name="dm_agente_consumo_dia"),
            models.Index(fields=["hilo"], name="dm_agente_consumo_hilo"),
        ]

    def __str__(self) -> str:
        return f"{self.hilo} {self.dia} {self.modelo} ${self.costo_usd}"
