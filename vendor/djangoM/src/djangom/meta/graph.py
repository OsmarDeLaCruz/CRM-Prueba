"""Cliente fino de Graph sobre `httpx` (extra `meta`), con la versión fijada por ajuste y errores tipados.

Reintentos: dentro del proceso solo lo que no puede duplicar. Un límite de tasa y un error de conexión dicen que Meta no
tomó la petición, así que se repiten siempre. Un 5xx o un corte a media respuesta pudieron haber entrado: solo se repiten
si la petición es `idempotente`, y un POST de mensaje no lo es (Cloud API no documenta llave de idempotencia).

Los códigos y los criterios están citados en el docstring del paquete."""

import logging
import re
import time
from urllib.parse import urlsplit

import httpx
from django.core.exceptions import ImproperlyConfigured

from djangom.conf import ajuste

log = logging.getLogger(__name__)

VERSION = "v26.0"
BASE = "https://graph.facebook.com"
CODIGOS_TOKEN = {190}
CODIGOS_TASA = {4, 17, 32, 613, 80007, 130429, 131056}
CODIGOS_TRANSITORIOS = {1, 2, 131000, 131016, 131057, 133004}
HOSTS_MEDIOS = ("fbsbx.com", "facebook.com", "fbcdn.net", "whatsapp.net", "cdninstagram.com")
# Una vez fuera del proceso, lo vuelve a intentar quien llama, con su cola.
ESPERA_TASA = 60
TIEMPOS = httpx.Timeout(30.0, connect=5.0)
TIEMPOS_MEDIOS = httpx.Timeout(120.0, connect=5.0)
RUTA_VALIDA = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*$")

dormir = time.sleep


class _SinConsulta(logging.Filter):
    """httpx anota la URL completa en INFO, y `fb_exchange_token` y `debug_token` llevan secretos en la consulta porque
    así los documenta Meta. Sin esto, un CRM con INFO en su bitácora los guardaría en claro."""

    def filter(self, record):
        if record.args and isinstance(record.args, tuple):
            record.args = tuple(_sin_consulta(a) if isinstance(a, httpx.URL) else a for a in record.args)
        return True


def _sin_consulta(url: httpx.URL) -> str:
    return str(url.copy_with(query=None))


logging.getLogger("httpx").addFilter(_SinConsulta())


class ErrorGraph(Exception):
    def __init__(self, mensaje: str = "", *, status: int = 0, codigo: int | None = None, subcodigo: int | None = None,
                 traza: str = ""):  # fmt: skip
        self.mensaje, self.status, self.codigo, self.subcodigo, self.traza = mensaje, status, codigo, subcodigo, traza
        super().__init__(mensaje)

    def __str__(self):
        codigo = f" código {self.codigo}" if self.codigo is not None else ""
        return f"Graph{codigo} (HTTP {self.status}): {self.mensaje}" if self.status else self.mensaje


class TokenInvalido(ErrorGraph):
    """Vencido o revocado: reintentar no sirve hasta que alguien lo reemplace."""


class LimiteDeTasa(ErrorGraph):
    """`espera`: el Retry-After de Meta, si lo dio. Meta no lo manda siempre."""

    espera: int | None = None

    @property
    def espera_segundos(self) -> int:
        return self.espera if self.espera is not None else ESPERA_TASA


class ErrorTransitorio(ErrorGraph):
    """Del lado de Meta. Un POST pudo haber entrado."""


class ErrorDeRed(ErrorGraph):
    """`ambiguo`: la petición pudo haber llegado y no se sabe qué hizo Meta con ella."""

    ambiguo = True


class MedioCaducado(ErrorGraph):
    """El enlace de descarga ya no sirve (dura 5 minutos): hay que pedir otro."""


class MedioNoPermitido(ErrorGraph):
    """Ni se baja ni se le manda el token: demasiado grande, o a un host que no es de Meta."""


class FaltaConfiguracion(ImproperlyConfigured):
    pass


def version() -> str:
    valor = ajuste("META_GRAPH_VERSION", VERSION)
    if not re.fullmatch(r"v\d+\.\d+", str(valor)):
        raise FaltaConfiguracion(f"META_GRAPH_VERSION inválida: {valor!r}. Debe ser como «v26.0».")
    return valor


def _espera_de(respuesta: httpx.Response) -> int | None:
    try:
        return max(int(respuesta.headers.get("Retry-After", "")), 0)
    except ValueError:
        return None


def clasificar(respuesta: httpx.Response, token: str = "") -> ErrorGraph:
    """El error tipado de una respuesta que no salió bien. El código manda sobre el HTTP: Meta contesta 400 con 130429."""
    try:
        cuerpo = respuesta.json()
    except ValueError:
        cuerpo = None
    cuerpo = cuerpo if isinstance(cuerpo, dict) else {}
    detalle = cuerpo.get("error")
    # api.instagram.com contesta plano: {"error_type", "code", "error_message"}.
    detalle = detalle if isinstance(detalle, dict) else {"message": cuerpo.get("error_message")}
    codigo = detalle.get("code")
    mensaje = str(detalle.get("message") or respuesta.reason_phrase or "sin detalle")
    data = detalle.get("error_data")
    if isinstance(data, dict) and data.get("details"):
        mensaje = f"{mensaje}: {data['details']}"
    if token:
        mensaje = mensaje.replace(token, "***")
    campos = {"status": respuesta.status_code, "codigo": codigo, "subcodigo": detalle.get("error_subcode"),
              "traza": str(detalle.get("fbtrace_id") or "")}  # fmt: skip
    if codigo in CODIGOS_TOKEN or respuesta.status_code == 401:
        return TokenInvalido(mensaje, **campos)
    if codigo in CODIGOS_TASA or respuesta.status_code == 429:
        error = LimiteDeTasa(mensaje, **campos)
        error.espera = _espera_de(respuesta)
        return error
    if respuesta.status_code >= 500 or codigo in CODIGOS_TRANSITORIOS or detalle.get("is_transient") is True:
        return ErrorTransitorio(mensaje, **campos)
    return ErrorGraph(mensaje, **campos)


def _host_de_meta(url: str) -> bool:
    partes = urlsplit(str(url))
    host = (partes.hostname or "").lower()
    permitidos = ajuste("META_HOSTS_MEDIOS", HOSTS_MEDIOS)
    return partes.scheme == "https" and any(host == h or host.endswith(f".{h}") for h in permitidos)


class Graph:
    """Sin token sirve para lo que se autentica de otro modo. El token no se guarda en ningún mensaje de error. `base` es
    el host: Instagram Login vive en graph.instagram.com. `sin_version`: los canjes de token de Instagram van sin versión
    en la ruta, como los documenta Meta."""

    def __init__(self, token: str = "", *, version_graph: str | None = None, base: str = BASE, sin_version: bool = False):
        self._token = token
        self._version = version_graph or version()
        self._raiz = base if sin_version else f"{base}/{self._version}"

    def __repr__(self):
        return f"<Graph {self._version}>"

    def _cabeceras(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def _cliente(self, **opciones) -> httpx.Client:
        return httpx.Client(transport=ajuste("META_GRAPH_TRANSPORTE", None), **opciones)

    def _insistir(self, operacion, *, idempotente: bool):
        """Corre `operacion()` con reintentos en el proceso. Una espera más larga que META_GRAPH_ESPERA_MAX no bloquea al
        trabajador: el error sube y la cola espera."""
        intentos = max(int(ajuste("META_GRAPH_INTENTOS", 3)), 1)
        tope = float(ajuste("META_GRAPH_ESPERA_MAX", 5))
        for intento in range(1, intentos + 1):
            espera = min(0.5 * 2 ** (intento - 1), tope)
            try:
                return operacion()
            except LimiteDeTasa as error:
                if intento == intentos or (error.espera or 0) > tope:
                    raise
                espera = max(espera, error.espera or 0)
            except ErrorTransitorio:
                if intento == intentos or not idempotente:
                    raise
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                if intento == intentos:
                    fallo = ErrorDeRed(f"Sin conexión con Meta: {type(error).__name__}")
                    fallo.ambiguo = False
                    raise fallo from error
            except httpx.TransportError as error:
                if intento == intentos or not idempotente:
                    raise ErrorDeRed(f"Se cortó la llamada a Meta: {type(error).__name__}") from error
            log.info("Reintento %s de Graph en %.1f s", intento, espera)
            dormir(espera)
        raise AssertionError("inalcanzable")

    def pedir(self, metodo: str, ruta: str, *, params=None, json=None, data=None, files=None,
              idempotente: bool | None = None, cabeceras=None) -> dict:  # fmt: skip
        """La respuesta JSON de `<versión>/<ruta>`. `idempotente`, por defecto, solo GET y DELETE."""
        ruta = ruta.lstrip("/")
        if not RUTA_VALIDA.fullmatch(ruta) or ".." in ruta:
            raise ValueError(f"Ruta de Graph inválida: {ruta!r}")
        idempotente = metodo.upper() in ("GET", "DELETE") if idempotente is None else idempotente
        url = f"{self._raiz}/{ruta}"

        def llamar():
            with self._cliente(timeout=TIEMPOS) as cliente:
                respuesta = cliente.request(metodo, url, params=params, json=json, data=data, files=files,
                                            headers=cabeceras or self._cabeceras())  # fmt: skip
            if not respuesta.is_success:
                raise clasificar(respuesta, self._token)
            try:
                return respuesta.json()
            except ValueError:
                raise ErrorTransitorio("Graph respondió algo que no es JSON.", status=respuesta.status_code) from None

        return self._insistir(llamar, idempotente=idempotente)

    def paginas(self, ruta: str, *, params=None, tope_paginas: int = 100):
        """Cada elemento de una lista paginada. Sigue el cursor `after`, nunca `paging.next`: ese enlace lleva el token."""
        params = dict(params or {})
        for _ in range(tope_paginas):
            cuerpo = self.pedir("GET", ruta, params=params)
            yield from cuerpo.get("data") or []
            paginacion = cuerpo.get("paging") or {}
            despues = (paginacion.get("cursors") or {}).get("after")
            if not despues or not paginacion.get("next"):
                return
            params["after"] = despues
        raise ErrorGraph(f"La lista de {ruta} pasó de {tope_paginas} páginas.")

    def bajar(self, url: str, *, tope_bytes: int) -> tuple[bytes, str]:
        """(contenido, tipo) de un enlace de medio. El token solo va a hosts de Meta, también tras una redirección, y se
        corta en `tope_bytes` para que un archivo no agote la memoria del trabajador."""

        def revisar_destino(peticion: httpx.Request):
            if not _host_de_meta(peticion.url):
                raise MedioNoPermitido(f"El medio apunta a un host que no es de Meta: {peticion.url.host}")

        def llamar():
            with self._cliente(timeout=TIEMPOS_MEDIOS, follow_redirects=True,
                               event_hooks={"request": [revisar_destino]}) as cliente:  # fmt: skip
                with cliente.stream("GET", url, headers=self._cabeceras()) as respuesta:
                    if respuesta.status_code == 404:
                        raise MedioCaducado("El enlace del medio caducó.", status=404)
                    if not respuesta.is_success:
                        respuesta.read()
                        raise clasificar(respuesta, self._token)
                    trozos, total = [], 0
                    for trozo in respuesta.iter_bytes():
                        total += len(trozo)
                        if total > tope_bytes:
                            raise MedioNoPermitido(f"El medio pasa de {tope_bytes} bytes.")
                        trozos.append(trozo)
                    return b"".join(trozos), respuesta.headers.get("Content-Type", "")

        return self._insistir(llamar, idempotente=True)
