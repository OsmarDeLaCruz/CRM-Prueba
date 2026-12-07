"""Nodo Impuestos del comprobante CFDI 4.0, armado desde un DocumentoCalculado.

Montos como texto ya formateado (importes a los decimales de la moneda, TasaOCuota con 6), listos para el XML o el
JSON del PAC. Reglas del Anexo 20 que se respetan aquí:

- Retenciones del comprobante: solo Impuesto e Importe, agrupadas por impuesto.
- Traslados: Base, Impuesto, TipoFactor, TasaOCuota e Importe; el exento no lleva TasaOCuota ni Importe.
- TotalImpuestosTrasladados no se informa si todos los traslados son exentos; TotalImpuestosRetenidos, si no hay
  retenciones. Sin traslados ni retenciones (todo «no objeto») el nodo no existe: se devuelve {}.
"""

from decimal import Decimal

from .calculo import DECIMALES_TASA, EXENTO, DocumentoCalculado, decimales_de, redondear


def _texto(valor: Decimal, decimales: int) -> str:
    return f"{redondear(valor, decimales):f}"


def resumen_para_cfdi(documento: DocumentoCalculado) -> dict:
    decimales = decimales_de(documento.moneda)
    resumen = {}
    if documento.retenciones:
        resumen["TotalImpuestosRetenidos"] = _texto(documento.total_retenciones, decimales)
    if any(linea.tipo_factor != EXENTO for linea in documento.traslados):
        resumen["TotalImpuestosTrasladados"] = _texto(documento.total_traslados, decimales)
    if documento.retenciones:
        resumen["Retenciones"] = [
            {"Impuesto": r.impuesto, "Importe": _texto(r.importe, decimales)} for r in documento.retenciones
        ]
    if documento.traslados:
        traslados = []
        for linea in documento.traslados:
            nodo = {"Base": _texto(linea.base, decimales), "Impuesto": linea.impuesto, "TipoFactor": linea.tipo_factor}
            if linea.tipo_factor != EXENTO:
                nodo["TasaOCuota"] = _texto(linea.tasa, DECIMALES_TASA)
                nodo["Importe"] = _texto(linea.importe, decimales)
            traslados.append(nodo)
        resumen["Traslados"] = traslados
    return resumen
