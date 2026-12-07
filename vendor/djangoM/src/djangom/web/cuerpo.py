"""`leer_cuerpo`: el cuerpo crudo de una petición, también cuando llega con `Transfer-Encoding: chunked`."""

from io import BytesIO

from django.conf import settings
from django.core.exceptions import RequestDataTooBig


def leer_cuerpo(request, maximo: int | None = None) -> bytes:
    """`request.body` que no sale vacío con un cuerpo chunked, con tope en bytes.

    Sin Content-Length, Django lee el cuerpo con límite 0: bajo gunicorn, un JSON válido mandado en chunked salía como
    «no es JSON válido» (cimejal e2a4e08). Gunicorn marca `wsgi.input_terminated`: su wsgi.input termina solo, así que
    se lee hasta el final. Sin esa marca (runserver) no se lee: el flujo no termina solo y la lectura se quedaría
    esperando.

    `maximo`: tope propio del endpoint; sin él, DATA_UPLOAD_MAX_MEMORY_SIZE (None, sin tope). Pasado el tope levanta
    RequestDataTooBig, como `request.body`. Lo leído queda en `request.body`, para que la firma y el resto lo relean.
    """
    if hasattr(request, "_body"):
        cuerpo = request._body
    elif not request.META.get("CONTENT_LENGTH") and request.META.get("wsgi.input_terminated"):
        cuerpo = _leer(request.META["wsgi.input"], settings.DATA_UPLOAD_MAX_MEMORY_SIZE if maximo is None else maximo)
    elif maximo is None:
        return request.body
    else:
        # request.read y no request.body: el tope del endpoint puede pasar de DATA_UPLOAD_MAX_MEMORY_SIZE (Meta manda 3 MB).
        cuerpo = _leer(request, maximo)
    request._body = cuerpo
    request._stream = BytesIO(cuerpo)
    if maximo is not None and len(cuerpo) > maximo:
        raise RequestDataTooBig("El cuerpo pasa del tope del endpoint.")
    return cuerpo


def _leer(entrada, limite: int | None) -> bytes:
    if limite is None:
        return entrada.read()
    partes, leidos = [], 0
    while leidos <= limite:  # read(n) puede devolver menos de n: se sigue hasta el final o hasta pasarse del tope
        parte = entrada.read(limite + 1 - leidos)
        if not parte:
            break
        partes.append(parte)
        leidos += len(parte)
    if leidos > limite:
        raise RequestDataTooBig("El cuerpo excede el tope.")
    return b"".join(partes)
