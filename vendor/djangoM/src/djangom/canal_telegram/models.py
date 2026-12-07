"""Lo que el núcleo de la bandeja no tiene por qué saber de Telegram: si se le puede escribir a un chat."""

from django.db import models
from django.utils import timezone


class EstadoChat(models.TextChoices):
    ACTIVO = "activo", "Activo"
    BLOQUEADO = "bloqueado", "Bloqueó el bot"
    DESACTIVADO = "desactivado", "Cuenta desactivada"


class EstadoDeChat(models.Model):
    """El estado de un chat privado. Solo hay fila desde el primer problema, y va por `chat_id` y no por identidad: el
    aviso de bloqueo puede llegar de alguien que nunca escribió. `desde` ordena los avisos, que llegan desordenados."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.CASCADE, related_name="+")
    chat_id = models.CharField(max_length=64)
    estado = models.CharField(max_length=12, choices=EstadoChat.choices)
    desde = models.DateTimeField(default=timezone.now)
    motivo = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-desde", "-pk"]
        verbose_name = "estado de chat de Telegram"
        verbose_name_plural = "estados de chat de Telegram"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "chat_id"], name="dm_telegram_estado_chat_unico"),
        ]

    def __str__(self):
        return f"{self.chat_id}: {self.estado}"
