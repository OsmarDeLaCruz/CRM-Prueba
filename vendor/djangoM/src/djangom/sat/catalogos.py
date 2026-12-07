"""Catálogos del SAT para CFDI 4.0. ARCHIVO GENERADO por herramientas/generar_sat.py: no editar a mano.

Fuente: catálogo oficial catCFDI del Anexo 20.
    archivo: catCFDI_V_4_20261015.xls
    fecha del catálogo: 2026-10-15
    sha256: fde78b456d1e0d90366bfc68f8312f9edce5703ad5dc8ccebf09c462db13a079
    descarga: http://omawww.sat.gob.mx/tramitesyservicios/Paginas/documentos/catCFDI_V_4_20261015.xls
    página: http://omawww.sat.gob.mx/tramitesyservicios/Paginas/anexo_20.htm

c_MotivoCancelacion no viene en el catCFDI:
    claves: https://www.sat.gob.mx/cs/Satellite?blobcol=urldata&blobkey=id&blobtable=MungoBlobs&blobwhere=1461175072574&ssbinary=true
    descripciones: https://www.sat.gob.mx/minisitio/Factura/cancela_procesocancelacion.htm

Versión de cada catálogo dentro del archivo: VERSIONES. Solo se incluyen claves vigentes (sin fin de vigencia).
Para regenerar: uv run --with xlrd python herramientas/generar_sat.py RUTA/catCFDI_V_4_AAAAMMDD.xls
"""

from django.db import models

FUENTE = {
    "archivo": "catCFDI_V_4_20261015.xls",
    "fecha": "2026-10-15",
    "sha256": "fde78b456d1e0d90366bfc68f8312f9edce5703ad5dc8ccebf09c462db13a079",
    "url": "http://omawww.sat.gob.mx/tramitesyservicios/Paginas/documentos/catCFDI_V_4_20261015.xls",
}

VERSIONES = {
    "c_RegimenFiscal": "versión 1, revisión 0",
    "c_UsoCFDI": "versión 2, revisión 0, publicada 2023-04-22",
    "c_FormaPago": "versión 1, revisión 0",
    "c_MetodoPago": "versión 1, revisión 0",
    "c_ObjetoImp": "versión 4, revisión 0, publicada 2024-12-13",
    "c_Impuesto": "versión 1, revisión 0",
    "c_TipoFactor": "versión 1, revisión 0",
    "c_TipoDeComprobante": "versión 1, revisión 0",
    "c_Exportacion": "versión 2, revisión 1, publicada 2022-02-24",
    "c_Periodicidad": "versión 1, revisión 0",
    "c_Meses": "versión 1, revisión 0",
    "c_Moneda": "versión 1, revisión 1",
    "c_ClaveUnidad": "versión 1, revisión 0",
    "c_ClaveProdServ": "versión 2, revisión 2, publicada 2025-12-31",
}


class RegimenFiscal(models.TextChoices):
    """Régimen fiscal del emisor o del receptor. c_RegimenFiscal, versión 1, revisión 0."""

    C601 = "601", "General de Ley Personas Morales"
    C603 = "603", "Personas Morales con Fines no Lucrativos"
    C605 = "605", "Sueldos y Salarios e Ingresos Asimilados a Salarios"
    C606 = "606", "Arrendamiento"
    C607 = "607", "Régimen de Enajenación o Adquisición de Bienes"
    C608 = "608", "Demás ingresos"
    C610 = "610", "Residentes en el Extranjero sin Establecimiento Permanente en México"
    C611 = "611", "Ingresos por Dividendos (socios y accionistas)"
    C612 = "612", "Personas Físicas con Actividades Empresariales y Profesionales"
    C614 = "614", "Ingresos por intereses"
    C615 = "615", "Régimen de los ingresos por obtención de premios"
    C616 = "616", "Sin obligaciones fiscales"
    C620 = "620", "Sociedades Cooperativas de Producción que optan por diferir sus ingresos"
    C621 = "621", "Incorporación Fiscal"
    C622 = "622", "Actividades Agrícolas, Ganaderas, Silvícolas y Pesqueras"
    C623 = "623", "Opcional para Grupos de Sociedades"
    C624 = "624", "Coordinados"
    C625 = "625", "Régimen de las Actividades Empresariales con ingresos a través de Plataformas Tecnológicas"
    C626 = "626", "Régimen Simplificado de Confianza"


# Regímenes que aplican a cada tipo de persona (columnas «Física» y «Moral» del catálogo).
REGIMENES_PERSONA_FISICA = frozenset(
    {"605", "606", "607", "608", "610", "611", "612", "614", "615", "616", "621", "625", "626"}
)
REGIMENES_PERSONA_MORAL = frozenset({"601", "603", "610", "620", "622", "623", "624", "626"})


class UsoCFDI(models.TextChoices):
    """Uso que el receptor dará al comprobante. c_UsoCFDI, versión 2, revisión 0, publicada 2023-04-22."""

    G01 = "G01", "Adquisición de mercancías."
    G02 = "G02", "Devoluciones, descuentos o bonificaciones."
    G03 = "G03", "Gastos en general."
    I01 = "I01", "Construcciones."
    I02 = "I02", "Mobiliario y equipo de oficina por inversiones."
    I03 = "I03", "Equipo de transporte."
    I04 = "I04", "Equipo de computo y accesorios."
    I05 = "I05", "Dados, troqueles, moldes, matrices y herramental."
    I06 = "I06", "Comunicaciones telefónicas."
    I07 = "I07", "Comunicaciones satelitales."
    I08 = "I08", "Otra maquinaria y equipo."
    D01 = "D01", "Honorarios médicos, dentales y gastos hospitalarios."
    D02 = "D02", "Gastos médicos por incapacidad o discapacidad."
    D03 = "D03", "Gastos funerales."
    D04 = "D04", "Donativos."
    D05 = "D05", "Intereses reales efectivamente pagados por créditos hipotecarios (casa habitación)."
    D06 = "D06", "Aportaciones voluntarias al SAR."
    D07 = "D07", "Primas por seguros de gastos médicos."
    D08 = "D08", "Gastos de transportación escolar obligatoria."
    D09 = "D09", "Depósitos en cuentas para el ahorro, primas que tengan como base planes de pensiones."
    D10 = "D10", "Pagos por servicios educativos (colegiaturas)."
    S01 = "S01", "Sin efectos fiscales."
    CP01 = "CP01", "Pagos"
    CN01 = "CN01", "Nómina"


# Usos que aplican a cada tipo de persona receptora (columnas «Física» y «Moral» del catálogo).
USOS_PERSONA_FISICA = frozenset(
    {
        "CN01",
        "CP01",
        "D01",
        "D02",
        "D03",
        "D04",
        "D05",
        "D06",
        "D07",
        "D08",
        "D09",
        "D10",
        "G01",
        "G02",
        "G03",
        "I01",
        "I02",
        "I03",
        "I04",
        "I05",
        "I06",
        "I07",
        "I08",
        "S01",
    }
)
USOS_PERSONA_MORAL = frozenset(
    {"CP01", "G01", "G02", "G03", "I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08", "S01"}
)
# Regímenes fiscales del receptor con los que se admite cada uso (columna «Régimen Fiscal Receptor»).
USO_REGIMENES_RECEPTOR = {
    "G01": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "G02": frozenset({"601", "603", "606", "612", "616", "620", "621", "622", "623", "624", "625", "626"}),
    "G03": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I01": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I02": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I03": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I04": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I05": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I06": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I07": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "I08": frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"}),
    "D01": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D02": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D03": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D04": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D05": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D06": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D07": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D08": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D09": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "D10": frozenset({"605", "606", "607", "608", "611", "612", "614", "615", "625"}),
    "S01": frozenset(
        {
            "601",
            "603",
            "605",
            "606",
            "607",
            "608",
            "610",
            "611",
            "612",
            "614",
            "615",
            "616",
            "620",
            "621",
            "622",
            "623",
            "624",
            "625",
            "626",
        }
    ),
    "CP01": frozenset(
        {
            "601",
            "603",
            "605",
            "606",
            "607",
            "608",
            "610",
            "611",
            "612",
            "614",
            "615",
            "616",
            "620",
            "621",
            "622",
            "623",
            "624",
            "625",
            "626",
        }
    ),
    "CN01": frozenset({"605"}),
}


class FormaPago(models.TextChoices):
    """Forma en que se pagó (o «99 Por definir» con método PPD). c_FormaPago, versión 1, revisión 0."""

    C01 = "01", "Efectivo"
    C02 = "02", "Cheque nominativo"
    C03 = "03", "Transferencia electrónica de fondos"
    C04 = "04", "Tarjeta de crédito"
    C05 = "05", "Monedero electrónico"
    C06 = "06", "Dinero electrónico"
    C08 = "08", "Vales de despensa"
    C12 = "12", "Dación en pago"
    C13 = "13", "Pago por subrogación"
    C14 = "14", "Pago por consignación"
    C15 = "15", "Condonación"
    C17 = "17", "Compensación"
    C23 = "23", "Novación"
    C24 = "24", "Confusión"
    C25 = "25", "Remisión de deuda"
    C26 = "26", "Prescripción o caducidad"
    C27 = "27", "A satisfacción del acreedor"
    C28 = "28", "Tarjeta de débito"
    C29 = "29", "Tarjeta de servicios"
    C30 = "30", "Aplicación de anticipos"
    C31 = "31", "Intermediario pagos"
    C99 = "99", "Por definir"


class MetodoPago(models.TextChoices):
    """Pago en una exhibición (PUE) o en parcialidades o diferido (PPD). c_MetodoPago, versión 1, revisión 0."""

    PUE = "PUE", "Pago en una sola exhibición"
    PPD = "PPD", "Pago en parcialidades o diferido"


class ObjetoImp(models.TextChoices):
    """Si el concepto es objeto de impuesto. c_ObjetoImp, versión 4, revisión 0, publicada 2024-12-13."""

    C01 = "01", "No objeto de impuesto."
    C02 = "02", "Sí objeto de impuesto."
    C03 = "03", "Sí objeto del impuesto y no obligado al desglose."
    C04 = "04", "Sí objeto del impuesto y no causa impuesto."
    C05 = "05", "Sí objeto del impuesto, IVA crédito PODEBI."
    C06 = "06", "Sí objeto del IVA, No traslado IVA."
    C07 = "07", "No traslado del IVA, Sí desglose IEPS."
    C08 = "08", "No traslado del IVA, No desglose IEPS."


class Impuesto(models.TextChoices):
    """Impuesto federal. c_Impuesto, versión 1, revisión 0."""

    C001 = "001", "ISR"
    C002 = "002", "IVA"
    C003 = "003", "IEPS"


class TipoFactor(models.TextChoices):
    """Cómo se aplica el impuesto: tasa, cuota o exento. c_TipoFactor, versión 1, revisión 0."""

    TASA = "Tasa", "Tasa"
    CUOTA = "Cuota", "Cuota"
    EXENTO = "Exento", "Exento"


class TipoDeComprobante(models.TextChoices):
    """Ingreso, egreso, traslado, nómina o pago. c_TipoDeComprobante, versión 1, revisión 0."""

    INGRESO = "I", "Ingreso"
    EGRESO = "E", "Egreso"
    TRASLADO = "T", "Traslado"
    NOMINA = "N", "Nómina"
    PAGO = "P", "Pago"


class Exportacion(models.TextChoices):
    """Si el comprobante ampara una exportación. c_Exportacion, versión 2, revisión 1, publicada 2022-02-24."""

    C01 = "01", "No aplica"
    C02 = "02", "Definitiva con clave A1"
    C03 = "03", "Temporal"
    C04 = "04", "Definitiva con clave distinta a A1 o cuando no existe enajenación en términos del CFF"


class Periodicidad(models.TextChoices):
    """Periodicidad de la factura global. c_Periodicidad, versión 1, revisión 0."""

    C01 = "01", "Diario"
    C02 = "02", "Semanal"
    C03 = "03", "Quincenal"
    C04 = "04", "Mensual"
    C05 = "05", "Bimestral"


class Meses(models.TextChoices):
    """Mes o bimestre de la factura global. c_Meses, versión 1, revisión 0."""

    C01 = "01", "Enero"
    C02 = "02", "Febrero"
    C03 = "03", "Marzo"
    C04 = "04", "Abril"
    C05 = "05", "Mayo"
    C06 = "06", "Junio"
    C07 = "07", "Julio"
    C08 = "08", "Agosto"
    C09 = "09", "Septiembre"
    C10 = "10", "Octubre"
    C11 = "11", "Noviembre"
    C12 = "12", "Diciembre"
    C13 = "13", "Enero-Febrero"
    C14 = "14", "Marzo-Abril"
    C15 = "15", "Mayo-Junio"
    C16 = "16", "Julio-Agosto"
    C17 = "17", "Septiembre-Octubre"
    C18 = "18", "Noviembre-Diciembre"


class Moneda(models.TextChoices):
    """Monedas de uso frecuente (subconjunto; para agregar otra, sumarla a MONEDAS en herramientas/generar_sat.py y regenerar). c_Moneda, versión 1, revisión 1."""

    MXN = "MXN", "Peso Mexicano"
    USD = "USD", "Dólar americano"
    EUR = "EUR", "Euro"
    XXX = "XXX", "Los códigos asignados para las transacciones en que intervenga ninguna moneda"


# Decimales que admite cada moneda en los importes del CFDI (columna «Decimales»).
MONEDA_DECIMALES = {"MXN": 2, "USD": 2, "EUR": 2, "XXX": 0}


class ClaveUnidad(models.TextChoices):
    """Unidades de uso común (subconjunto; para agregar otra, sumarla a UNIDADES en herramientas/generar_sat.py y regenerar). La etiqueta es la columna «Nombre». c_ClaveUnidad, versión 1, revisión 0."""

    H87 = "H87", "Pieza"
    E48 = "E48", "Unidad de servicio"
    ACT = "ACT", "Actividad"
    XUN = "XUN", "Unidad"
    SET = "SET", "Conjunto"
    PR = "PR", "Par"
    XKI = "XKI", "Kit (Conjunto de piezas)"
    XBX = "XBX", "Caja"
    XPK = "XPK", "Paquete"
    E51 = "E51", "Trabajo"
    E54 = "E54", "Viaje"
    GRM = "GRM", "Gramo"
    KGM = "KGM", "Kilogramo"
    TNE = "TNE", "Tonelada (tonelada métrica)"
    MLT = "MLT", "Mililitro"
    LTR = "LTR", "Litro"
    MTQ = "MTQ", "Metro cúbico"
    CMT = "CMT", "Centímetro"
    MTR = "MTR", "Metro"
    MTK = "MTK", "Metro cuadrado"
    HUR = "HUR", "Hora"
    DAY = "DAY", "Día"
    WEE = "WEE", "Semana"
    MON = "MON", "Mes"
    ANN = "ANN", "Año"


class MotivoCancelacion(models.TextChoices):
    """Motivo de cancelación. No viene en el catCFDI: claves del esquema de cancelación y descripciones de la página del proceso de cancelación del SAT (ver cabecera). c_MotivoCancelacion."""

    C01 = "01", "Comprobantes emitidos con errores con relación."
    C02 = "02", "Comprobantes emitidos con errores sin relación."
    C03 = "03", "No se llevó a cabo la operación."
    C04 = "04", "Operación nominativa relacionada en una factura global."


# c_ClaveProdServ completo (~52 mil claves) no vive en código: ver djangom.sat.fuente.claves_prod_serv.
CLAVE_PROD_SERV_GENERICA = "01010101"
CLAVE_PROD_SERV_GENERICA_DESCRIPCION = "No existe en el catálogo"
