"""Señales de djangom.embudo, para los módulos que reaccionan a una oportunidad sin que embudo los conozca.

from djangom.embudo.senales import oportunidad_ganada

@receiver(oportunidad_ganada)
def al_ganar(sender, oportunidad, usuario, nueva, **kwargs): ...
"""

from django.dispatch import Signal

# Cuando una oportunidad llega a una etapa ganada por cualquier ruta del servicio (`mover`, `ganar`, soltar la tarjeta
# en el tablero, o `crear` con una etapa ganada: `nueva=True`), no solo por la acción `embudo.ganar`. Sale en
# `transaction.on_commit` y robusta: quien escucha ve la oportunidad ya guardada, y si falla queda en el log sin
# deshacer la ganada. Pasar de una etapa ganada a otra ganada no la vuelve a emitir; reabrir y volver a ganar, sí.
# Argumentos: `oportunidad`, `usuario` y `nueva`. Origen T1-12 (hatch-crm 704251a se colgaba de post_save).
oportunidad_ganada = Signal()
