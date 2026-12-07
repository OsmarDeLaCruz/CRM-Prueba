"""Señales de djangom.pagos, para los módulos que ligan su estado a una fila de dinero sin que pagos los conozca."""

from django.dispatch import Signal

# Antes de escribir el reverso, dentro de su transacción y antes de tomar el folio: quien recibe bloquea sus filas (así el
# orden de candados es el mismo que el de quien paga) y pone su estado al día. Un ValidationError cancela el reverso.
# Argumentos: `filas` (las filas de Pago que se revierten), `motivo` y `usuario`.
por_revertir = Signal()
