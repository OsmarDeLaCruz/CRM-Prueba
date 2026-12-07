"""Bitácora genérica de cambios sobre cualquier modelo: quién, cuándo, qué evento y qué campos, de qué a qué.

App de Django (`djangom.auditoria`, label `djangom_auditoria`): una sola tabla (Registro) en vez de una bitácora por
modelo. Unifica lo probado en dos CRM: Creativo (CambioEstatus y CambioPago de un pedido; la analítica cuenta un
cancelado en el periodo de su último paso a Cancelado) y cimejal (CambioEtapa con nota y la etapa inicial del alta).

Se escribe a mano desde los servicios, como en los dos CRM, no con señales: el servicio sabe quién, por qué y qué
cuenta como cambio. La escritura va dentro de la transacción del cambio (el `transaction.atomic` del servicio):
si el cambio se revierte, el registro también.

    INSTALLED_APPS = [..., "django.contrib.contenttypes", "djangom.auditoria"]

    from djangom.auditoria import Evento, cambios_entre, foto, registrar
    with transaction.atomic():
        antes = foto(pedido, ["estatus", "total"])
        ...                                  # el servicio cambia y guarda
        registrar(pedido, usuario, Evento.ESTADO, cambios_entre(antes, pedido, ["estatus", "total"]), estado="estatus")

    pedidos.annotate(cancelado_el=ultimo_paso_a(Pedido, "estatus", "cancelado"))
    {% include "djangom/auditoria/historial.html" with registros=historial(pedido) %}   (con auditoria.css)

Ajustes (`DJANGOM`): AUDITORIA_SIN_USUARIO (quién aparece en el historial si no hubo usuario; «El sistema»).

La API vive en djangom.auditoria.bitacora; aquí se reexporta perezosa, porque Django importa este paquete antes de
tener listos los modelos.
"""

_API = (
    "Auditado",
    "Evento",
    "Registro",
    "cambios_entre",
    "foto",
    "historial",
    "nuevo_registro",
    "registrar",
    "registros_de",
    "ultimo_paso_a",
)

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import bitacora

        return getattr(bitacora, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
