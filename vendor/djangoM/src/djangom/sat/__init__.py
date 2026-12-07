"""Catálogos del SAT para CFDI 4.0 y validadores de RFC, código postal y claves.

Estado: en incubación (ver docs/dominio.md). Lo usarán contactos, catálogo de productos, ventas y CFDI.

No es app de Django: se importa directo.

    from djangom.sat import FormaPago, RegimenFiscal, UsoCFDI, validar_rfc, usos_para

    class Cliente(models.Model):
        rfc = models.CharField(max_length=13, validators=[validar_rfc])
        regimen_fiscal = models.CharField(max_length=3, choices=RegimenFiscal.choices)
        uso_cfdi = models.CharField(max_length=4, choices=UsoCFDI.choices, default=UsoCFDI.G03)

Los catálogos (`catalogos.py`) se generan del Excel oficial `catCFDI` del Anexo 20 con
`herramientas/generar_sat.py`; la cabecera de ese archivo dice de qué versión salieron. Cuando el SAT publique uno
nuevo: descargarlo, regenerar y correr las pruebas.

Moneda y ClaveUnidad son subconjuntos de uso frecuente; para agregar una clave, sumarla en el generador y regenerar.
c_ClaveProdServ (~52 mil claves) no vive en código: hay validación de forma, la clave genérica 01010101 y
`djangom.sat.fuente.claves_prod_serv(ruta)` para que el proyecto que lo necesite cargue el catálogo a su tabla.
"""

from .catalogos import (
    CLAVE_PROD_SERV_GENERICA,
    CLAVE_PROD_SERV_GENERICA_DESCRIPCION,
    FUENTE,
    MONEDA_DECIMALES,
    REGIMENES_PERSONA_FISICA,
    REGIMENES_PERSONA_MORAL,
    USO_REGIMENES_RECEPTOR,
    USOS_PERSONA_FISICA,
    USOS_PERSONA_MORAL,
    VERSIONES,
    ClaveUnidad,
    Exportacion,
    FormaPago,
    Impuesto,
    Meses,
    MetodoPago,
    Moneda,
    MotivoCancelacion,
    ObjetoImp,
    Periodicidad,
    RegimenFiscal,
    TipoDeComprobante,
    TipoFactor,
    UsoCFDI,
)
from .validadores import (
    PERSONA_FISICA,
    PERSONA_MORAL,
    RFC_GENERICO_EXTRANJERO,
    RFC_GENERICO_NACIONAL,
    es_rfc_generico,
    normalizar_rfc,
    regimenes_para,
    rfc_valido,
    tipo_persona,
    usos_para,
    validar_clave_prod_serv,
    validar_clave_unidad,
    validar_cp,
    validar_rfc,
)

__all__ = [
    "CLAVE_PROD_SERV_GENERICA",
    "CLAVE_PROD_SERV_GENERICA_DESCRIPCION",
    "FUENTE",
    "MONEDA_DECIMALES",
    "PERSONA_FISICA",
    "PERSONA_MORAL",
    "REGIMENES_PERSONA_FISICA",
    "REGIMENES_PERSONA_MORAL",
    "RFC_GENERICO_EXTRANJERO",
    "RFC_GENERICO_NACIONAL",
    "USOS_PERSONA_FISICA",
    "USOS_PERSONA_MORAL",
    "USO_REGIMENES_RECEPTOR",
    "VERSIONES",
    "ClaveUnidad",
    "Exportacion",
    "FormaPago",
    "Impuesto",
    "Meses",
    "MetodoPago",
    "Moneda",
    "MotivoCancelacion",
    "ObjetoImp",
    "Periodicidad",
    "RegimenFiscal",
    "TipoDeComprobante",
    "TipoFactor",
    "UsoCFDI",
    "es_rfc_generico",
    "normalizar_rfc",
    "regimenes_para",
    "rfc_valido",
    "tipo_persona",
    "usos_para",
    "validar_clave_prod_serv",
    "validar_clave_unidad",
    "validar_cp",
    "validar_rfc",
]
