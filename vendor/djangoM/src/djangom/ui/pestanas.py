"""Pestañas del lado del servidor: enlaces `?pestana=<clave>` que recargan la página con otra sección, sin JS.

    actual, pestanas = elegir(request, [("datos", "Datos"), ("documentos", "Documentos")])
    # plantilla:
    {% include "djangom/ui/_pestanas.html" with pestanas=pestanas etiqueta="Secciones del cliente" %}

Una opción puede traer un tercer elemento, la cuenta (`("documentos", "Documentos", 4)`): se pinta como `.dm-cuenta`
junto al rótulo; None o sin él, no hay cuenta.

La vista calcula y pinta solo la pestaña `actual`. Cada enlace conserva el resto del query string (el periodo, los
filtros) y quita la página: la página 3 de una lista no existe en la otra pestaña.
"""

from dataclasses import dataclass

PARAMETROS_DE_PAGINA = ("pagina", "page")


@dataclass(frozen=True)
class Pestana:
    clave: str
    titulo: str
    url: str
    actual: bool
    cuenta: int | None = None


def elegir(
    request, opciones: list[tuple[str, str] | tuple[str, str, int | None]], *, parametro: str = "pestana"
) -> tuple[str, list[Pestana]]:
    """(clave actual, pestañas) de `opciones` [(clave, título) o (clave, título, cuenta)]. La actual es `?<parametro>=` si está entre las
    claves; si no, la primera. Sin opciones: ("", [])."""
    if not opciones:
        return "", []
    claves = [opcion[0] for opcion in opciones]
    pedida = request.GET.get(parametro)
    actual = pedida if pedida in claves else claves[0]
    pestanas = []
    for clave, titulo, *resto in opciones:
        consulta = request.GET.copy()
        for nombre in PARAMETROS_DE_PAGINA:
            consulta.pop(nombre, None)
        consulta[parametro] = clave
        cuenta = resto[0] if resto else None
        pestanas.append(Pestana(clave, titulo, f"?{consulta.urlencode()}", clave == actual, cuenta))
    return actual, pestanas
