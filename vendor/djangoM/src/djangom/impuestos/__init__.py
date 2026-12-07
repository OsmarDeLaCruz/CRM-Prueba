"""Impuestos de México (IVA, IEPS, retenciones de IVA e ISR) de una partida y de un documento.

Estado: en incubación (ver docs/dominio.md). Es la única fuente de verdad del cálculo para ventas, compras y CFDI;
ninguna plantilla, JS ni SQL recalcula montos por su cuenta. Puro: sin modelos ni settings, se importa directo.

    from decimal import Decimal
    from djangom.impuestos import Partida, calcular, resumen_para_cfdi

    fiscal = {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": None,
              "retiene_iva": Decimal("0.106667"), "retiene_isr": Decimal("0.10")}
    documento = calcular([Partida(Decimal("1"), Decimal("10000.00"), fiscal)], redondeo="partida")
    documento.total                   # Decimal("9533.33")
    resumen_para_cfdi(documento)      # nodo Impuestos del CFDI 4.0, como dicts

`fiscal` es el dict que `djangom.catalogo` guarda en cada producto. IVA como etiqueta ("16", "8", "0", "exento");
IEPS y retenciones como fracción, igual que TasaOCuota del CFDI (0.08, 0.106667, 0.10, 0.0125). Nunca float.

Reglas de redondeo, IEPS antes de IVA, exento contra tasa 0 y desglose de precio con IVA incluido: docstrings de
`calculo.py`. Los casos dorados viven en `casos_dorados.json`, en un formato que cualquier otra implementación
(una vista previa en JS, una consulta SQL) puede recorrer igual que la prueba de Python.
"""

from .calculo import (
    ConfiguracionFiscal,
    DocumentoCalculado,
    ErrorImpuestos,
    LineaImpuesto,
    Partida,
    PartidaCalculada,
    RetencionAgrupada,
    calcular,
    calcular_partida,
)
from .cfdi import resumen_para_cfdi

__all__ = [
    "ConfiguracionFiscal",
    "DocumentoCalculado",
    "ErrorImpuestos",
    "LineaImpuesto",
    "Partida",
    "PartidaCalculada",
    "RetencionAgrupada",
    "calcular",
    "calcular_partida",
    "resumen_para_cfdi",
]
