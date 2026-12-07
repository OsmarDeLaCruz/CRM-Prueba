"""Lo que comparten las vistas de compras."""

from urllib.parse import urlencode


def consulta_sin(request, claves) -> str:
    """La consulta GET sin `claves` ni vacíos, para armar enlaces de paginación y de periodo."""
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])
