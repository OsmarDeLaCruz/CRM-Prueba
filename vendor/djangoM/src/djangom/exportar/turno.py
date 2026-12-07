"""Tope de archivos pesados (Excel y PDF) generándose a la vez en un mismo proceso: `DJANGOM["EXPORTAR_SIMULTANEOS"]` (2).

Banco de carga, 2026-10-31: un PDF de WeasyPrint pide unos 175 MB y un Excel grande unos 60 MB mientras se arma. Con
gunicorn de 8 hilos, varios exportes a la vez llevaron un worker a 690 MB y el contenedor de 1 GB al OOM. Son trabajo de
CPU bajo el GIL: más de dos a la vez no termina antes ninguno, solo suma memoria. Los demás esperan su turno.
"""

import threading
from contextlib import contextmanager

from djangom.conf import ajuste

_candado = threading.Lock()
_semaforo: tuple[int, threading.BoundedSemaphore] | None = None
_local = threading.local()


def _del_tope() -> threading.BoundedSemaphore:
    global _semaforo
    tope = max(1, int(ajuste("EXPORTAR_SIMULTANEOS", 2)))
    with _candado:
        if _semaforo is None or _semaforo[0] != tope:
            _semaforo = (tope, threading.BoundedSemaphore(tope))
        return _semaforo[1]


@contextmanager
def turno():
    """Espera a que haya lugar y lo ocupa mientras dura el bloque. Reentrante por hilo: un PDF dentro de un Excel (o al
    revés) no se espera a sí mismo."""
    if getattr(_local, "dentro", False):
        yield
        return
    semaforo = _del_tope()
    with semaforo:
        _local.dentro = True
        try:
            yield
        finally:
            _local.dentro = False
