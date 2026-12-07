"""Cliente mínimo de la Bot API. El token nunca toca un objeto de httpx que alguien pueda imprimir: httpx escribe la URL en
su log INFO y la guarda en sus excepciones, así que la ruta lleva una marca y el transporte pone el token al final. Las
excepciones se levantan fuera del `except`, limpias y sin encadenar: un `log.exception` o un agregador de errores no
encuentra la original."""

import re
from urllib.parse import quote

import httpx

API = "https://api.telegram.org"
MARCA = "TOKEN-OCULTO"
# El tope de `getFile`. Sin tope propio, un archivo inesperado se comería la memoria del proceso.
MAXIMO_DESCARGA = 20 * 1024 * 1024
TIEMPOS = httpx.Timeout(connect=5, read=30, write=60, pool=5)
_PARECE_TOKEN = re.compile(r"\d+(?::|%3A)[A-Za-z0-9_-]{20,}")
# La petición no llegó a salir: repetirla no duplica nada. Después de conectar ya no se puede saber.
_SIN_ENVIAR = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
_ERRORES_HTTPX = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError)


class ErrorTelegram(Exception):
    """`codigo`: el HTTP de la API. `retry_after`: segundos pedidos con un 429. `de_red`: no se llegó a mandar.
    `sin_certeza`: se mandó y no se sabe si Telegram lo hizo. El mensaje nunca lleva el token."""

    def __init__(self, mensaje: str, *, codigo: int | None = None, retry_after: int = 0, de_red: bool = False,
                 sin_certeza: bool = False):  # fmt: skip
        super().__init__(mensaje)
        self.codigo, self.retry_after, self.de_red, self.sin_certeza = codigo, retry_after, de_red, sin_certeza


def _red() -> httpx.BaseTransport:
    return httpx.HTTPTransport()


class _TransporteConToken(httpx.BaseTransport):
    def __init__(self, token: str, interno: httpx.BaseTransport):
        self._marca, self._real, self._interno = MARCA.encode(), quote(token, safe=":").encode(), interno

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        ruta = request.url.raw_path.replace(self._marca, self._real, 1)
        real = httpx.Request(request.method, request.url.copy_with(raw_path=ruta), headers=request.headers,
                             stream=request.stream, extensions=request.extensions)  # fmt: skip
        return self._interno.handle_request(real)

    def close(self) -> None:
        self._interno.close()


class Cliente:
    def __init__(self, token: str):
        if not token:
            raise ErrorTelegram("Falta el `token` del bot en las credenciales de la bandeja.")
        self._token = token

    def _limpio(self, texto) -> str:
        return _PARECE_TOKEN.sub(MARCA, str(texto).replace(self._token, MARCA))

    def _http(self) -> httpx.Client:
        return httpx.Client(base_url=API, transport=_TransporteConToken(self._token, _red()), timeout=TIEMPOS,
                            follow_redirects=False)  # fmt: skip

    def _de_red(self, error: Exception) -> ErrorTelegram:
        sin_enviar = isinstance(error, _SIN_ENVIAR)
        return ErrorTelegram(f"{type(error).__name__}: {self._limpio(error)}", de_red=sin_enviar, sin_certeza=not sin_enviar)

    def _interpretar(self, respuesta: httpx.Response):
        try:
            cuerpo = respuesta.json()
        except ValueError:
            cuerpo = None
        estado = respuesta.status_code
        if not isinstance(cuerpo, dict):
            raise ErrorTelegram(f"Respuesta ilegible de Telegram (HTTP {estado}).", codigo=estado, sin_certeza=estado < 400)
        if cuerpo.get("ok") is True:
            return cuerpo.get("result")
        parametros = cuerpo.get("parameters")
        espera = parametros.get("retry_after") if isinstance(parametros, dict) else None
        if not isinstance(espera, int) or espera < 1:
            espera = 1 if estado == 429 else 0
        raise ErrorTelegram(self._limpio(cuerpo.get("description") or f"HTTP {estado}"), codigo=estado, retry_after=espera)

    def llamar(self, metodo: str, *, cuerpo: dict | None = None, data: dict | None = None, files: dict | None = None):
        """`cuerpo` va como JSON; `data` y `files`, como multipart para subir un archivo. Devuelve `result`."""
        fallo = None
        try:
            with self._http() as http:
                respuesta = http.post(f"/bot{MARCA}/{metodo}", json=cuerpo, data=data, files=files)
        except _ERRORES_HTTPX as error:
            fallo = self._de_red(error)
        if fallo is not None:
            raise fallo
        return self._interpretar(respuesta)

    def descargar(self, ruta: str, maximo: int = MAXIMO_DESCARGA) -> bytes:
        """Baja un `file_path`. ErrorTelegram con `codigo` 413 si pasa de `maximo`."""
        fallo, partes, total = None, [], 0
        try:
            with self._http() as http, http.stream("GET", f"/file/bot{MARCA}/{quote(ruta, safe='/')}") as respuesta:
                if respuesta.status_code != 200:
                    fallo = ErrorTelegram(f"La descarga respondió HTTP {respuesta.status_code}.", codigo=respuesta.status_code)
                else:
                    for parte in respuesta.iter_bytes():
                        total += len(parte)
                        if total > maximo:
                            fallo = ErrorTelegram(f"El archivo pasa de {maximo} bytes.", codigo=413)
                            break
                        partes.append(parte)
        except _ERRORES_HTTPX as error:
            fallo = self._de_red(error)
        if fallo is not None:
            raise fallo
        return b"".join(partes)
