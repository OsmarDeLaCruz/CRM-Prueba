"""Salida a URLs que no son nuestras (webhooks, Web Push) sin abrir la puerta a la red interna.

`ip_permitida` dice si una IP es pública (IPv4 e IPv6, también la IPv4 dentro de una IPv6); `HTTPFijo` y `HTTPSFijo`
conectan a la IP ya revisada en vez de volver a resolver el host, así que un DNS que cambia entre revisar y conectar
no lleva la petición adentro. El certificado y el SNI siguen siendo los del host. http.client no sigue redirecciones.
"""

import http.client
import ipaddress
import socket
import ssl


def ip_permitida(ip: str) -> bool:
    direccion = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(direccion, ipaddress.IPv6Address):
        incrustada = direccion.ipv4_mapped or direccion.sixtofour or (direccion.teredo or (None, None))[1]
        if incrustada is not None and not ip_permitida(str(incrustada)):
            return False
    return direccion.is_global and not (
        direccion.is_private or direccion.is_loopback or direccion.is_link_local or direccion.is_multicast
        or direccion.is_reserved or direccion.is_unspecified
    )  # fmt: skip


def resolver(host: str, puerto: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, puerto, type=socket.SOCK_STREAM)]


class HTTPFijo(http.client.HTTPConnection):
    def __init__(self, host, ip, **opciones):
        super().__init__(host, **opciones)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class HTTPSFijo(http.client.HTTPSConnection):
    """Conecta a la IP revisada, pero el certificado y el SNI siguen siendo los del host."""

    def __init__(self, host, ip, **opciones):
        super().__init__(host, context=ssl.create_default_context(), **opciones)
        self._ip = ip

    def connect(self):
        crudo = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(crudo, server_hostname=self.host)
