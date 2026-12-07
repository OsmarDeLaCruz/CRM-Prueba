"""Texto: normalización, búsqueda sin acentos, teléfonos de México y parámetros enteros seguros.

No es app de Django: se importa directo (`from djangom.texto import normalizar, buscar, whatsapp_de`).
"""

from .busqueda import (
    CampoBusqueda,
    IndiceTrigrama,
    SinAcentos,
    buscar,
    con_campos_busqueda,
    palabras_de,
    solo_digitos_sql,
    texto_sin_acentos,
    todas_en,
)
from .normal import (
    abreviar,
    entero_param,
    marcadores,
    minuscula_inicial,
    normalizar,
    numero,
    oracion,
    partes_resaltadas,
    rellenar,
    solo_digitos,
)
from .telefonos import (
    digitos_de_telefono,
    llamada_de,
    parece_telefono,
    telefono_con_pais,
    telefono_de_mexico,
    telefono_legible,
    telefono_nacional,
    telefono_valido,
    validar_telefono,
    whatsapp_de,
)

__all__ = [
    "CampoBusqueda",
    "IndiceTrigrama",
    "SinAcentos",
    "abreviar",
    "buscar",
    "con_campos_busqueda",
    "digitos_de_telefono",
    "entero_param",
    "llamada_de",
    "marcadores",
    "minuscula_inicial",
    "normalizar",
    "numero",
    "oracion",
    "palabras_de",
    "parece_telefono",
    "partes_resaltadas",
    "rellenar",
    "solo_digitos",
    "solo_digitos_sql",
    "telefono_con_pais",
    "telefono_de_mexico",
    "telefono_legible",
    "telefono_nacional",
    "telefono_valido",
    "texto_sin_acentos",
    "todas_en",
    "validar_telefono",
    "whatsapp_de",
]
