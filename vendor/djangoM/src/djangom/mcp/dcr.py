"""Permiso del registro dinámico de clientes (DCR, RFC 7591) de djangom.mcp: abierto, con tope por IP.

DCR es anónimo por diseño (un cliente MCP se registra solo), y cada registro es una Application en la base. Sin tope,
cualquiera escribe filas sin límite. `RegistroConTope` deja pasar hasta DJANGOM["MCP_DCR_POR_MINUTO"] (10) registros
por minuto desde la misma IP; `oauth2_provider()` de `ajustes` lo pone en lugar de AllowAllDCRPermission. La IP sale de
`djangom.web.seguridad.ip_cliente`, la misma del límite de intentos de login: detrás del proxy de producción
(TRUST_X_FORWARDED_FOR / WEB_PROXIES_DE_CONFIANZA) es la del cliente, no la del proxy, que haría el tope global.
La caché por defecto es local al proceso: con varios workers, cada uno cuenta aparte (verificar_produccion lo avisa).
"""

import time

from django.core.cache import cache

from djangom.conf import ajuste
from djangom.web.seguridad import ip_cliente


def tope_por_minuto() -> int:
    return int(ajuste("MCP_DCR_POR_MINUTO", 10))


class RegistroConTope:
    """Registro abierto como AllowAllDCRPermission, pero con tope por IP y minuto."""

    def has_permission(self, request) -> bool:
        ip = ip_cliente(request) or "?"
        llave = f"djangom_mcp_dcr:{ip}:{int(time.time() // 60)}"
        cache.add(llave, 0, timeout=90)
        try:
            cuenta = cache.incr(llave)
        except ValueError:  # la llave salió de la caché entre add e incr
            cache.set(llave, 1, timeout=90)
            cuenta = 1
        return cuenta <= tope_por_minuto()
