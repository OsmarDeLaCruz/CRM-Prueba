"""Lectura de un CFDI 4.0 recibido (el XML que nos timbró un proveedor), sin dependencias.

    from djangom.compras.cfdi_recibido import leer
    cfdi = leer(contenido)          # bytes o un archivo; CfdiInvalido (ValidationError) si no sirve
    cfdi.uuid, cfdi.emisor_rfc, cfdi.total, cfdi.traslados, cfdi.retenciones, cfdi.conceptos

Solo lee y revisa la forma: que sea un Comprobante 4.0 de ingreso, timbrado, con los atributos que pide el Anexo 20 y
montos que son números. No valida el sello ni consulta al SAT si está vigente: eso es del PAC o de una consulta aparte.
Lo que no cuadra sin ser imposible (el total contra subtotal e impuestos, que puede romper un complemento de impuestos
locales) va en `avisos`, no en error.

Protección contra XML malicioso:
- tamaño máximo (DJANGOM["COMPRAS_XML_MAX_KB"], 1024 KB), revisado antes de leer de más;
- solo UTF-8, que es lo que el Anexo 20 pide: así la revisión del texto no se brinca con otra codificación. Un byte
  NUL se rechaza, porque UTF-16 o UTF-32 sin BOM pasan por UTF-8 válido y el parser sí los lee como lo que son;
- sin DOCTYPE ni declaraciones de entidad: un CFDI no los lleva, y con ellos llegan las entidades externas (XXE) y la
  expansión exponencial («billion laughs»). Se rechaza antes de que el parser lo vea;
- se parsea con `defusedxml` (dependencia dura de djangom), que prohíbe DTD y entidades por su cuenta.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from defusedxml import ElementTree as seguro
from django.core.exceptions import ValidationError

from djangom.conf import ajuste
from djangom.documentos.servicios import TOPE
from djangom.formato import decimal_de
from djangom.sat import normalizar_rfc

CFDI = "http://www.sat.gob.mx/cfd/4"
TFD = "http://www.sat.gob.mx/TimbreFiscalDigital"
NS = {"cfdi": CFDI, "tfd": TFD}
UUID = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}")
PROHIBIDO = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.I)
CERO = Decimal("0")
CENTAVO = Decimal("0.01")
NOMBRES_IMPUESTO = {"001": "ISR", "002": "IVA", "003": "IEPS"}
# Lo que cabe en FacturaProveedor.tipo_cambio (max_digits=14, decimal_places=6); el Anexo 20 tampoco pasa de 6 decimales.
TOPE_TIPO_CAMBIO = Decimal("99999999.999999")


class CfdiInvalido(ValidationError):
    """El archivo no es un CFDI 4.0 que se pueda registrar; el mensaje dice por qué y es para quien lo subió."""


@dataclass(frozen=True)
class Impuesto:
    impuesto: str  # clave del SAT: 001 ISR, 002 IVA, 003 IEPS
    importe: Decimal
    base: Decimal | None = None
    tipo_factor: str = ""
    tasa: Decimal | None = None

    @property
    def nombre(self) -> str:
        return NOMBRES_IMPUESTO.get(self.impuesto, self.impuesto)


@dataclass(frozen=True)
class Concepto:
    clave_prod_serv: str
    no_identificacion: str
    cantidad: Decimal
    clave_unidad: str
    unidad: str
    descripcion: str
    valor_unitario: Decimal
    importe: Decimal
    descuento: Decimal
    objeto_imp: str


@dataclass
class CfdiRecibido:
    version: str
    uuid: str
    fecha: date
    fecha_timbrado: str
    serie: str
    folio: str
    tipo: str
    moneda: str
    tipo_cambio: Decimal
    metodo_pago: str
    forma_pago: str
    emisor_rfc: str
    emisor_nombre: str
    emisor_regimen: str
    receptor_rfc: str
    receptor_nombre: str
    uso_cfdi: str
    subtotal: Decimal
    descuento: Decimal
    total: Decimal
    total_traslados: Decimal
    total_retenciones: Decimal
    traslados: list[Impuesto] = field(default_factory=list)
    retenciones: list[Impuesto] = field(default_factory=list)
    conceptos: list[Concepto] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def resumen(self) -> dict:
        """Lo que se guarda en FacturaProveedor.cfdi (JSON: los Decimal como texto)."""

        def imp(i: Impuesto) -> dict:
            return {"impuesto": i.impuesto, "nombre": i.nombre, "importe": str(i.importe),
                    "base": None if i.base is None else str(i.base), "tipo_factor": i.tipo_factor,
                    "tasa": None if i.tasa is None else str(i.tasa)}  # fmt: skip

        return {
            "version": self.version, "uuid": self.uuid, "fecha_timbrado": self.fecha_timbrado, "tipo": self.tipo,
            "emisor": {"rfc": self.emisor_rfc, "nombre": self.emisor_nombre, "regimen": self.emisor_regimen},
            "receptor": {"rfc": self.receptor_rfc, "nombre": self.receptor_nombre, "uso_cfdi": self.uso_cfdi},
            "traslados": [imp(i) for i in self.traslados], "retenciones": [imp(i) for i in self.retenciones],
            "conceptos": [
                {"clave_prod_serv": c.clave_prod_serv, "no_identificacion": c.no_identificacion,
                 "cantidad": str(c.cantidad), "clave_unidad": c.clave_unidad, "unidad": c.unidad,
                 "descripcion": c.descripcion, "valor_unitario": str(c.valor_unitario), "importe": str(c.importe),
                 "descuento": str(c.descuento), "objeto_imp": c.objeto_imp}
                for c in self.conceptos
            ],
        }  # fmt: skip


def maximo_bytes() -> int:
    return int(ajuste("COMPRAS_XML_MAX_KB", 1024)) * 1024


def _bytes(contenido) -> bytes:
    """Los bytes del XML, sin leer más del máximo (un archivo enorme no se carga entero para rechazarlo)."""
    tope = maximo_bytes()
    if isinstance(contenido, bytes | bytearray):
        datos = bytes(contenido)
    elif isinstance(contenido, str):
        datos = contenido.encode("utf-8")
    else:
        if getattr(contenido, "size", None) and contenido.size > tope:
            raise CfdiInvalido(f"El XML pesa más de {tope // 1024} KB: un CFDI no es tan grande.")
        if hasattr(contenido, "seek"):
            contenido.seek(0)
        datos = contenido.read(tope + 1)
        if hasattr(contenido, "seek"):
            contenido.seek(0)
    if len(datos) > tope:
        raise CfdiInvalido(f"El XML pesa más de {tope // 1024} KB: un CFDI no es tan grande.")
    if not datos.strip():
        raise CfdiInvalido("El archivo está vacío.")
    return datos


def _parsear(datos: bytes):
    if b"\x00" in datos:
        raise CfdiInvalido("El XML no está en UTF-8, como lo pide el SAT.")
    try:
        texto = datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CfdiInvalido("El XML no está en UTF-8, como lo pide el SAT.") from None
    if PROHIBIDO.search(texto):
        raise CfdiInvalido("El XML trae una declaración DOCTYPE o ENTITY: un CFDI no la lleva y no se acepta.")
    declaracion = re.match(r"\s*<\?xml[^>]*encoding\s*=\s*['\"]([^'\"]+)", texto)
    if declaracion and declaracion.group(1).lower().replace("_", "-") not in ("utf-8", "utf8"):
        raise CfdiInvalido("El XML no está en UTF-8, como lo pide el SAT.")
    try:
        return seguro.fromstring(datos, forbid_dtd=True)
    except ElementTree.ParseError as error:
        raise CfdiInvalido(f"El archivo no es un XML bien formado ({error}).") from None
    except ValueError as error:  # las excepciones de defusedxml (DTDForbidden, EntitiesForbidden…) heredan de aquí
        raise CfdiInvalido(f"El XML trae construcciones que no se aceptan ({type(error).__name__}).") from None


def _decimal(valor: str | None, nombre: str, *, requerido: bool = True) -> Decimal:
    if valor in (None, ""):
        if requerido:
            raise CfdiInvalido(f"Al CFDI le falta {nombre}.")
        return CERO
    try:
        numero = Decimal(valor.strip())
    except InvalidOperation:
        raise CfdiInvalido(f"{nombre} del CFDI no es un número: «{valor[:40]}».") from None
    if not numero.is_finite() or numero < 0:
        raise CfdiInvalido(f"{nombre} del CFDI no es un número válido: «{valor[:40]}».")
    if numero > TOPE:  # ni cabe en la base ni se puede redondear sin InvalidOperation («1E+40»)
        raise CfdiInvalido(f"{nombre} del CFDI es demasiado grande: «{valor[:40]}».")
    return numero


def _tipo_cambio(valor: str | None, moneda: str) -> Decimal:
    """1 en MXN y XXX; en otra moneda el Anexo 20 lo exige, y un 1 supuesto convertiría dólares a pesos uno a uno."""
    if moneda in ("MXN", "XXX"):
        return Decimal("1")
    tipo_cambio = _decimal(valor, "el tipo de cambio", requerido=False)
    if tipo_cambio <= 0:
        raise CfdiInvalido(f"El CFDI en {moneda[:3]} no trae el tipo de cambio a pesos (TipoCambio).")
    try:
        return decimal_de(tipo_cambio, 6, "El tipo de cambio del CFDI", maximo=TOPE_TIPO_CAMBIO)
    except ValidationError as error:
        raise CfdiInvalido(error.messages) from None


def _texto(nodo, atributo: str, nombre: str = "", *, requerido: bool = False) -> str:
    valor = (nodo.get(atributo) or "").strip() if nodo is not None else ""
    if requerido and not valor:
        raise CfdiInvalido(f"Al CFDI le falta {nombre or atributo}.")
    return valor


def _fecha(valor: str) -> date:
    try:
        return datetime.fromisoformat(valor).date()
    except ValueError:
        raise CfdiInvalido(f"La fecha del CFDI no se entiende: «{valor[:30]}».") from None


def _impuestos(nodo, ruta: str, con_base: bool) -> list[Impuesto]:
    lista = []
    for i in nodo.findall(ruta, NS) if nodo is not None else []:
        tasa = i.get("TasaOCuota")
        lista.append(Impuesto(
            impuesto=_texto(i, "Impuesto", "la clave del impuesto", requerido=True),
            importe=_decimal(i.get("Importe"), "el importe del impuesto", requerido=i.get("TipoFactor") != "Exento"),
            base=_decimal(i.get("Base"), "la base del impuesto") if con_base else None,
            tipo_factor=_texto(i, "TipoFactor"),
            tasa=_decimal(tasa, "la tasa del impuesto") if tasa else None,
        ))  # fmt: skip
    return lista


def _conceptos(raiz) -> list[Concepto]:
    nodos = raiz.findall("cfdi:Conceptos/cfdi:Concepto", NS)
    if not nodos:
        raise CfdiInvalido("El CFDI no trae conceptos.")
    return [
        Concepto(
            clave_prod_serv=_texto(c, "ClaveProdServ"), no_identificacion=_texto(c, "NoIdentificacion"),
            cantidad=_decimal(c.get("Cantidad"), "la cantidad de un concepto"),
            clave_unidad=_texto(c, "ClaveUnidad"), unidad=_texto(c, "Unidad"),
            descripcion=_texto(c, "Descripcion", "la descripción de un concepto", requerido=True),
            valor_unitario=_decimal(c.get("ValorUnitario"), "el valor unitario de un concepto"),
            importe=_decimal(c.get("Importe"), "el importe de un concepto"),
            descuento=_decimal(c.get("Descuento"), "el descuento de un concepto", requerido=False),
            objeto_imp=_texto(c, "ObjetoImp"),
        )
        for c in nodos
    ]  # fmt: skip


def leer(contenido) -> CfdiRecibido:
    """El CFDI leído de `contenido` (bytes, texto o un archivo subido). CfdiInvalido con el motivo si no sirve."""
    raiz = _parsear(_bytes(contenido))
    if raiz.tag != f"{{{CFDI}}}Comprobante":
        if raiz.tag.endswith("}Comprobante") or raiz.tag == "Comprobante":
            raise CfdiInvalido("Es un comprobante de otra versión: solo se leen CFDI 4.0.")
        raise CfdiInvalido("El archivo no es un CFDI: su raíz no es cfdi:Comprobante.")
    if raiz.get("Version") != "4.0":
        raise CfdiInvalido(f"Es un CFDI versión «{raiz.get('Version', '')[:5]}»: solo se leen CFDI 4.0.")
    tipo = _texto(raiz, "TipoDeComprobante", "el tipo de comprobante", requerido=True)
    if tipo != "I":
        raise CfdiInvalido(f"Es un CFDI de tipo «{tipo[:2]}»: solo se registran facturas de ingreso (I).")
    timbre = raiz.find("cfdi:Complemento/tfd:TimbreFiscalDigital", NS)
    if timbre is None:
        raise CfdiInvalido("El CFDI no está timbrado: le falta el TimbreFiscalDigital.")
    uuid = _texto(timbre, "UUID", "el UUID del timbre", requerido=True).upper()
    if not UUID.fullmatch(uuid):
        raise CfdiInvalido(f"El UUID del timbre no tiene la forma de un folio fiscal: «{uuid[:40]}».")
    emisor = raiz.find("cfdi:Emisor", NS)
    receptor = raiz.find("cfdi:Receptor", NS)
    if emisor is None or receptor is None:
        raise CfdiInvalido("Al CFDI le falta el emisor o el receptor.")
    impuestos = raiz.find("cfdi:Impuestos", NS)
    moneda = _texto(raiz, "Moneda", "la moneda", requerido=True)
    cfdi = CfdiRecibido(
        version="4.0", uuid=uuid, fecha=_fecha(_texto(raiz, "Fecha", "la fecha", requerido=True)),
        fecha_timbrado=_texto(timbre, "FechaTimbrado"), serie=_texto(raiz, "Serie"), folio=_texto(raiz, "Folio"),
        tipo=tipo, moneda=moneda,
        tipo_cambio=_tipo_cambio(raiz.get("TipoCambio"), moneda),
        metodo_pago=_texto(raiz, "MetodoPago"), forma_pago=_texto(raiz, "FormaPago"),
        emisor_rfc=normalizar_rfc(_texto(emisor, "Rfc", "el RFC del emisor", requerido=True)),
        emisor_nombre=_texto(emisor, "Nombre"), emisor_regimen=_texto(emisor, "RegimenFiscal"),
        receptor_rfc=normalizar_rfc(_texto(receptor, "Rfc", "el RFC del receptor", requerido=True)),
        receptor_nombre=_texto(receptor, "Nombre"), uso_cfdi=_texto(receptor, "UsoCFDI"),
        subtotal=_decimal(raiz.get("SubTotal"), "el subtotal"),
        descuento=_decimal(raiz.get("Descuento"), "el descuento", requerido=False),
        total=_decimal(raiz.get("Total"), "el total"),
        total_traslados=_decimal(
            impuestos.get("TotalImpuestosTrasladados") if impuestos is not None else None, "", requerido=False
        ),
        total_retenciones=_decimal(
            impuestos.get("TotalImpuestosRetenidos") if impuestos is not None else None, "", requerido=False
        ),
        traslados=_impuestos(impuestos, "cfdi:Traslados/cfdi:Traslado", con_base=True),
        retenciones=_impuestos(impuestos, "cfdi:Retenciones/cfdi:Retencion", con_base=False),
        conceptos=_conceptos(raiz),
    )  # fmt: skip
    esperado = cfdi.subtotal - cfdi.descuento + cfdi.total_traslados - cfdi.total_retenciones
    if abs(esperado - cfdi.total) > CENTAVO:
        cfdi.avisos.append(
            f"El total del CFDI (${cfdi.total:,.2f}) no es subtotal menos descuento más impuestos (${esperado:,.2f}): "
            "puede traer impuestos locales."
        )
    return cfdi
