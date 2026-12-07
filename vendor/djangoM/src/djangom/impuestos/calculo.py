"""Cálculo de impuestos de una partida y de un documento: única fuente de verdad para ventas, compras y CFDI.

Reglas de redondeo (Anexo 20 del CFDI 4.0 y su «Guía de llenado de los comprobantes fiscales digitales por
Internet», SAT, rubros Concepto, Traslado, Retención e Impuestos del comprobante):

- Importe y descuento de la partida, a los decimales de la moneda (c_Moneda: MXN y USD, 2). ROUND_HALF_UP.
- Tasas (TasaOCuota) con 6 decimales: 0.160000, 0.106667, 0.012500.
- Importe de cada impuesto de la partida:
  - redondeo="partida": a los decimales de la moneda en cada partida; el documento suma esos importes tal cual.
    Así el total del documento es la suma exacta de los totales de las partidas (lo que espera quien lee un ticket).
  - redondeo="documento": con 6 decimales en cada partida (la guía admite hasta 6 en el concepto) y se redondea a los
    decimales de la moneda una sola vez, al agrupar en el comprobante. Evita que los centavos se acumulen.
- En el comprobante, cada grupo (traslados por impuesto + tipo de factor + tasa; retenciones por impuesto) lleva la
  suma de sus partidas redondeada a los decimales de la moneda, y
  Total = SubTotal − Descuento + TotalImpuestosTrasladados − TotalImpuestosRetenidos.

IEPS antes de IVA: el IEPS trasladado forma parte del valor sobre el que se calcula el IVA (LIVA art. 12 y 18:
el valor incluye los impuestos que se trasladen, salvo el propio IVA), así que la base del IVA es base + IEPS.
Solo se soporta IEPS por tasa; la cuota por litro o por cigarro queda fuera.

Exento no es tasa 0: el exento se informa con su base y sin tasa ni importe; tasa 0 lleva importe 0.00.
Objeto de impuesto 01 («no objeto») no lleva traslados ni retenciones aunque el producto tenga IVA configurado.
Los objetos 03 a 08 aún no se soportan y se rechazan.

Retenciones: la de IVA se calcula sobre la base del IVA y no puede exceder el IVA trasladado; la de ISR, sobre la base
de la partida (sin IEPS). Las tasas de retención e IEPS van como fracción, igual que TasaOCuota del CFDI
(10 % = 0.10, 2/3 del IVA = 0.106667); la de IVA va como etiqueta: "16", "8", "0" o "exento".

Precio con impuestos incluidos (desglose inverso): ver `_desglosar`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation

from djangom.sat.catalogos import MONEDA_DECIMALES, Impuesto, ObjetoImp, TipoFactor

ISR = Impuesto.C001.value
IVA = Impuesto.C002.value
IEPS = Impuesto.C003.value
TASA = TipoFactor.TASA.value
EXENTO = TipoFactor.EXENTO.value
NO_OBJETO = ObjetoImp.C01.value
OBJETO = ObjetoImp.C02.value

TASAS_IVA = {"16": Decimal("0.160000"), "8": Decimal("0.080000"), "0": Decimal("0.000000")}
IVA_EXENTO = "exento"
REDONDEOS = ("partida", "documento")
DECIMALES_TASA = 6
# Tope de c_TasaOCuota para IEPS (tabacos labrados, 160 %). Sirve también para cachar un 8 escrito por 0.08.
IEPS_MAXIMA = Decimal("1.6")
# Tope de cantidad, precio y descuento. Con él, cantidad × precio × impuestos cabe con sus centavos en los 28 dígitos
# de Decimal; sin él, «1e30» hacía que quantize lanzara InvalidOperation (un 500) en vez de un error del dato.
MAXIMO = Decimal("1e12")
CERO = Decimal("0")


class ErrorImpuestos(ValueError):
    """Dato fiscal o de partida que no se puede calcular. El mensaje va en español, listo para el usuario."""


def a_decimal(valor, nombre: str) -> Decimal:
    """Convierte int, str o Decimal. Rechaza float: 0.1 en binario ya no es 0.1 y el centavo se pierde."""
    if isinstance(valor, bool) or isinstance(valor, float):
        raise ErrorImpuestos(f"{nombre}: usa Decimal o texto, nunca float.")
    if isinstance(valor, Decimal):
        numero = valor
    elif isinstance(valor, int | str):
        try:
            numero = Decimal(str(valor).strip())
        except InvalidOperation:
            raise ErrorImpuestos(f"{nombre}: «{valor}» no es un número.") from None
    else:
        raise ErrorImpuestos(f"{nombre}: se esperaba un número y llegó {type(valor).__name__}.")
    if not numero.is_finite():
        raise ErrorImpuestos(f"{nombre}: «{valor}» no es un número finito.")
    if abs(numero) >= MAXIMO:
        raise ErrorImpuestos(f"{nombre}: «{valor}» es demasiado grande (el tope es {MAXIMO:,.0f}).")
    return numero


def redondear(valor: Decimal, decimales: int) -> Decimal:
    try:
        return valor.quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ErrorImpuestos(f"La cifra {valor} es demasiado grande para redondearla.") from None


def decimales_de(moneda: str) -> int:
    try:
        return MONEDA_DECIMALES[moneda]
    except KeyError:
        raise ErrorImpuestos(f"Moneda «{moneda}» sin decimales conocidos en c_Moneda.") from None


def _decimales_validos(numero: Decimal, decimales: int, nombre: str) -> Decimal:
    if numero != redondear(numero, decimales):
        raise ErrorImpuestos(f"{nombre} admite hasta {decimales} decimales; llegó {numero}.")
    return numero


def _tasa(valor, nombre: str, maxima: Decimal) -> Decimal | None:
    if valor is None or valor == "":
        return None
    tasa = a_decimal(valor, f"Tasa de {nombre}")
    if tasa < 0:
        raise ErrorImpuestos(f"La tasa de {nombre} no puede ser negativa; llegó {tasa}.")
    if tasa > maxima:
        raise ErrorImpuestos(
            f"La tasa de {nombre} ({tasa}) es mayor que {maxima}: el impuesto superaría lo permitido. "
            "Escríbela como fracción (10 % = 0.10)."
        )
    return _decimales_validos(tasa, DECIMALES_TASA, f"La tasa de {nombre}")


@dataclass(frozen=True)
class ConfiguracionFiscal:
    """La configuración fiscal que `djangom.catalogo` guarda en cada producto, normalizada y validada al crearse."""

    objeto_impuesto: str = OBJETO
    iva: str = "16"
    ieps_tasa: Decimal | None = None
    retiene_iva: Decimal | None = None
    retiene_isr: Decimal | None = None

    @classmethod
    def desde_dict(cls, datos: Mapping) -> ConfiguracionFiscal:
        llaves = ("objeto_impuesto", "iva", "ieps_tasa", "retiene_iva", "retiene_isr")
        return cls(**{llave: datos[llave] for llave in llaves if llave in datos})

    def __post_init__(self):
        objeto = str(self.objeto_impuesto).strip()
        if objeto == NO_OBJETO:
            for campo, valor in (
                ("iva", IVA_EXENTO),
                ("ieps_tasa", None),
                ("retiene_iva", None),
                ("retiene_isr", None),
            ):
                object.__setattr__(self, campo, valor)
        elif objeto != OBJETO:
            if objeto in ObjetoImp.values:
                raise ErrorImpuestos(
                    f"Objeto de impuesto «{objeto}» aún no soportado; solo 01 (no objeto) y 02 (sí objeto)."
                )
            raise ErrorImpuestos(f"Objeto de impuesto «{objeto}» inválido (c_ObjetoImp).")
        else:
            iva = str(self.iva).strip().lower()
            if iva not in TASAS_IVA and iva != IVA_EXENTO:
                raise ErrorImpuestos(f"Tasa de IVA inválida: «{self.iva}». Usa 16, 8, 0 o exento.")
            object.__setattr__(self, "iva", iva)
            object.__setattr__(self, "ieps_tasa", _tasa(self.ieps_tasa, "IEPS", IEPS_MAXIMA))
            # Una retención en 0 es «no retiene»: el CFDI no admite una retención sin importe.
            object.__setattr__(self, "retiene_iva", _tasa(self.retiene_iva, "retención de IVA", Decimal(1)) or None)
            object.__setattr__(self, "retiene_isr", _tasa(self.retiene_isr, "retención de ISR", Decimal(1)) or None)
        object.__setattr__(self, "objeto_impuesto", objeto)


@dataclass(frozen=True)
class Partida:
    """Entrada: una línea del documento. `fiscal` acepta el dict del producto o una ConfiguracionFiscal.

    `descuento` es monto; `descuento_porcentaje` es porcentaje (10 = 10 %). Solo uno de los dos.
    Con `precio_incluye_impuestos`, el precio y el descuento en monto ya traen IVA e IEPS (no restan retenciones).
    """

    cantidad: Decimal
    precio_unitario: Decimal
    fiscal: ConfiguracionFiscal | Mapping
    descuento: Decimal = CERO
    descuento_porcentaje: Decimal | None = None
    precio_incluye_impuestos: bool = False

    def __post_init__(self):
        cantidad = a_decimal(self.cantidad, "Cantidad")
        if cantidad < 0:
            raise ErrorImpuestos(f"La cantidad no puede ser negativa; llegó {cantidad}.")
        if cantidad == 0:
            raise ErrorImpuestos("La cantidad debe ser mayor que cero.")
        precio = a_decimal(self.precio_unitario, "Precio unitario")
        if precio < 0:
            raise ErrorImpuestos(f"El precio unitario no puede ser negativo; llegó {precio}.")
        descuento = a_decimal(self.descuento, "Descuento")
        if descuento < 0:
            raise ErrorImpuestos(f"El descuento no puede ser negativo; llegó {descuento}.")
        porcentaje = None
        if self.descuento_porcentaje is not None:
            porcentaje = a_decimal(self.descuento_porcentaje, "Porcentaje de descuento")
            if descuento:
                raise ErrorImpuestos("Indica el descuento en monto o en porcentaje, no los dos.")
            if not 0 <= porcentaje <= 100:
                raise ErrorImpuestos(f"El porcentaje de descuento debe estar entre 0 y 100; llegó {porcentaje}.")
        fiscal = self.fiscal
        if isinstance(fiscal, Mapping):
            fiscal = ConfiguracionFiscal.desde_dict(fiscal)
        elif not isinstance(fiscal, ConfiguracionFiscal):
            raise ErrorImpuestos("La configuración fiscal debe ser un dict o una ConfiguracionFiscal.")
        object.__setattr__(self, "cantidad", _decimales_validos(cantidad, 6, "La cantidad"))
        object.__setattr__(self, "precio_unitario", _decimales_validos(precio, 6, "El precio unitario"))
        object.__setattr__(self, "descuento", descuento)
        object.__setattr__(self, "descuento_porcentaje", porcentaje)
        object.__setattr__(self, "fiscal", fiscal)
        object.__setattr__(self, "precio_incluye_impuestos", bool(self.precio_incluye_impuestos))


@dataclass(frozen=True)
class LineaImpuesto:
    """Un traslado o una retención. En exento, `tasa` e `importe` son None."""

    impuesto: str
    tipo_factor: str
    tasa: Decimal | None
    base: Decimal
    importe: Decimal | None


@dataclass(frozen=True)
class PartidaCalculada:
    """`valor_unitario` es siempre sin impuestos (en el desglose, el que sale del precio con impuestos).

    `ajuste_desglose` es el centavo que el desglose sumó (o restó) al importe del IVA para que el total cuadre; 0 si no.
    """

    partida: Partida
    valor_unitario: Decimal
    importe: Decimal
    descuento: Decimal
    base: Decimal
    traslados: tuple[LineaImpuesto, ...]
    retenciones: tuple[LineaImpuesto, ...]
    total: Decimal
    ajuste_desglose: Decimal = CERO


@dataclass(frozen=True)
class RetencionAgrupada:
    """El CFDI 4.0 agrupa las retenciones del comprobante solo por impuesto, sin base ni tasa."""

    impuesto: str
    importe: Decimal


@dataclass(frozen=True)
class DocumentoCalculado:
    partidas: tuple[PartidaCalculada, ...]
    moneda: str
    redondeo: str
    subtotal: Decimal
    descuento: Decimal
    traslados: tuple[LineaImpuesto, ...]
    retenciones: tuple[RetencionAgrupada, ...]
    total_traslados: Decimal
    total_retenciones: Decimal
    total: Decimal


def _orden(linea: LineaImpuesto):
    # Orden estable e independiente del lenguaje, para que otra implementación de los casos dorados lo reproduzca.
    return (linea.impuesto, linea.tipo_factor, linea.tasa if linea.tasa is not None else Decimal(-1))


def _traslados(base: Decimal, fiscal: ConfiguracionFiscal, decimales: int) -> tuple[LineaImpuesto, ...]:
    if fiscal.objeto_impuesto == NO_OBJETO:
        return ()
    lineas = []
    base_iva = base
    if fiscal.ieps_tasa is not None:
        ieps = redondear(base * fiscal.ieps_tasa, decimales)
        lineas.append(LineaImpuesto(IEPS, TASA, fiscal.ieps_tasa, base, ieps))
        base_iva = base + ieps
    if fiscal.iva == IVA_EXENTO:
        lineas.append(LineaImpuesto(IVA, EXENTO, None, base_iva, None))
    else:
        tasa = TASAS_IVA[fiscal.iva]
        lineas.append(LineaImpuesto(IVA, TASA, tasa, base_iva, redondear(base_iva * tasa, decimales)))
    return tuple(sorted(lineas, key=_orden))


def _linea(lineas: Iterable[LineaImpuesto], impuesto: str) -> LineaImpuesto | None:
    return next((linea for linea in lineas if linea.impuesto == impuesto), None)


def _retenciones(base: Decimal, traslados, fiscal: ConfiguracionFiscal, decimales: int) -> tuple[LineaImpuesto, ...]:
    lineas = []
    if fiscal.retiene_iva is not None:
        iva = _linea(traslados, IVA)
        if iva is None or not iva.importe:
            raise ErrorImpuestos("No se puede retener IVA si la partida no traslada IVA (exenta o a tasa 0).")
        retenido = redondear(iva.base * fiscal.retiene_iva, decimales)
        if retenido > iva.importe:
            raise ErrorImpuestos(f"La retención de IVA ({retenido}) es mayor que el IVA trasladado ({iva.importe}).")
        lineas.append(LineaImpuesto(IVA, TASA, fiscal.retiene_iva, iva.base, retenido))
    if fiscal.retiene_isr is not None:
        lineas.append(
            LineaImpuesto(ISR, TASA, fiscal.retiene_isr, base, redondear(base * fiscal.retiene_isr, decimales))
        )
    return tuple(sorted(lineas, key=_orden))


def _suma(lineas: Iterable[LineaImpuesto]) -> Decimal:
    return sum((linea.importe for linea in lineas if linea.importe is not None), CERO)


def _descuento(partida: Partida, importe: Decimal, decimales: int) -> Decimal:
    if partida.descuento_porcentaje is not None:
        descuento = redondear(importe * partida.descuento_porcentaje / 100, decimales)
    else:
        descuento = _decimales_validos(partida.descuento, decimales, "El descuento")
    if descuento > importe:
        raise ErrorImpuestos(f"El descuento ({descuento}) es mayor que el importe ({importe}).")
    return descuento


def _armar(partida, valor_unitario, importe, descuento, base, traslados, retenciones, ajuste=CERO) -> PartidaCalculada:
    total = base + _suma(traslados) - _suma(retenciones)
    return PartidaCalculada(partida, valor_unitario, importe, descuento, base, traslados, retenciones, total, ajuste)


def calcular_partida(partida: Partida, *, redondeo: str = "partida", moneda: str = "MXN") -> PartidaCalculada:
    """Importe, descuento, base, traslados, retenciones y total de una partida."""
    if redondeo not in REDONDEOS:
        raise ErrorImpuestos(f"Redondeo «{redondeo}» inválido; usa «partida» o «documento».")
    decimales = decimales_de(moneda)
    decimales_impuesto = decimales if redondeo == "partida" else DECIMALES_TASA
    if partida.precio_incluye_impuestos:
        return _desglosar(partida, decimales, decimales_impuesto)
    importe = redondear(partida.cantidad * partida.precio_unitario, decimales)
    descuento = _descuento(partida, importe, decimales)
    base = importe - descuento
    traslados = _traslados(base, partida.fiscal, decimales_impuesto)
    retenciones = _retenciones(base, traslados, partida.fiscal, decimales_impuesto)
    return _armar(partida, partida.precio_unitario, importe, descuento, base, traslados, retenciones)


def _limites(base: Decimal, tasa: Decimal, decimales: int) -> tuple[Decimal, Decimal]:
    """Límites del Anexo 20 para el importe de un traslado: (Base ∓ media unidad) × tasa, truncado y hacia arriba."""
    media = Decimal(1).scaleb(-decimales) / 2
    unidad = Decimal(1).scaleb(-decimales)
    inferior = ((base - media) * tasa).quantize(unidad, rounding=ROUND_DOWN)
    superior = ((base + media) * tasa).quantize(unidad, rounding=ROUND_CEILING)
    return inferior, superior


def _dentro(linea: LineaImpuesto, decimales: int) -> bool:
    inferior, superior = _limites(linea.base, linea.tasa, decimales)
    return inferior <= linea.importe <= superior


def _ajustar(traslados, ajuste: Decimal, decimales: int):
    """Reparte la diferencia entre el IVA y el IEPS, centavo por centavo; None si los límites no lo admiten.

    Se prueba primero todo al IVA, luego todo al IEPS y después mitades. Tocar el IEPS mueve la base del IVA
    (IEPS antes de IVA), así que se recorre y todo traslado con tasa se vuelve a revisar contra sus límites.
    """
    if not ajuste:
        return traslados
    unidad = Decimal(1).scaleb(-decimales)
    centavos = int(ajuste / unidad)
    paso = 1 if centavos > 0 else -1
    repartos = [centavos, 0] + list(range(centavos - paso, 0, -paso))
    iva, ieps = _linea(traslados, IVA), _linea(traslados, IEPS)
    for al_iva in dict.fromkeys(repartos):
        al_ieps = (centavos - al_iva) * unidad
        al_iva = al_iva * unidad
        if (al_iva and (iva is None or not iva.tasa)) or (al_ieps and (ieps is None or not ieps.tasa)):
            continue
        nuevas = []
        for linea in traslados:
            if linea.impuesto == IEPS:
                linea = LineaImpuesto(IEPS, linea.tipo_factor, linea.tasa, linea.base, linea.importe + al_ieps)
            elif linea.impuesto == IVA:
                importe = None if linea.importe is None else linea.importe + al_iva
                linea = LineaImpuesto(IVA, linea.tipo_factor, linea.tasa, linea.base + al_ieps, importe)
            nuevas.append(linea)
        if all(linea.tasa is None or _dentro(linea, decimales) for linea in nuevas):
            return tuple(nuevas)
    return None


def _factor(fiscal: ConfiguracionFiscal) -> Decimal:
    ieps = fiscal.ieps_tasa or CERO
    iva = TASAS_IVA.get(fiscal.iva, CERO) if fiscal.objeto_impuesto == OBJETO else CERO
    return (1 + ieps) * (1 + iva)


def _candidatas(objetivo: Decimal, fiscal: ConfiguracionFiscal, decimales: int):
    """Bases cercanas a objetivo / factor, de la que mejor cuadra a la peor; en empate, la menor.

    El total con impuestos crece de a 1 a 4 centavos por centavo de base, así que ±5 centavos alrededor del centro
    siempre contienen la base más cercana.
    """
    unidad = Decimal(1).scaleb(-decimales)
    centro = redondear(objetivo / _factor(fiscal), decimales)
    opciones = []
    for paso in range(-5, 6):
        base = centro + paso * unidad
        if base < 0:
            continue
        diferencia = objetivo - base - _suma(_traslados(base, fiscal, decimales))
        opciones.append((abs(diferencia), base, diferencia))
    return [(base, diferencia) for _, base, diferencia in sorted(opciones)]


def _valor_unitario(importe: Decimal, cantidad: Decimal, decimales: int) -> Decimal:
    exacto = redondear(importe / cantidad, DECIMALES_TASA)
    unidad = Decimal(1).scaleb(-DECIMALES_TASA)
    for paso in (0, 1, -1, 2, -2):
        valor = exacto + paso * unidad
        if redondear(cantidad * valor, decimales) == importe:
            return valor
    raise ErrorImpuestos(
        f"No hay valor unitario de 6 decimales que, por {cantidad}, dé {importe}; reduce la cantidad o no desgloses."
    )


def _desglosar(partida: Partida, decimales: int, decimales_impuesto: int) -> PartidaCalculada:
    """Desglose inverso: del precio con impuestos al valor unitario, importe y base sin impuestos.

    Objetivo: el total trasladado de la partida (antes de retenciones) es redondear(cantidad × precio) − descuento,
    al centavo. Se busca la base de 2 decimales cuyo cálculo hacia adelante más se acerca. Con IVA al 16 %, una de
    cada ~7 cifras no es alcanzable (subir la base un centavo sube el total 1 o 2); entonces queda a 1 centavo y ese
    centavo se suma o resta al importe del IVA (o del IEPS si no hay IVA con tasa), siempre dentro de los límites que
    el Anexo 20 tolera para el importe de un traslado. En empate se toma la base menor y el centavo va al IVA.
    Con IEPS alto (160 %, tabacos) la diferencia llega a 2 centavos y se reparte uno al IVA y otro al IEPS.
    Si ninguna base cercana admite el ajuste dentro de los límites, se prueba la siguiente más cercana.

    Con descuento, el importe sale de desglosar el precio bruto y el descuento es importe − base: así el descuento
    sin impuestos cuadra con el que vio el cliente con impuestos.

    La garantía al centavo es con redondeo por partida. Con redondeo por documento se usa la misma base, pero los
    impuestos van a 6 decimales y no se ajustan: el total de la partida puede diferir del precio en fracciones.
    """
    fiscal = partida.fiscal
    bruto = redondear(partida.cantidad * partida.precio_unitario, decimales)
    neto = bruto - _descuento(partida, bruto, decimales)
    importe = _candidatas(bruto, fiscal, decimales)[0][0] if neto != bruto else None
    candidatas = _candidatas(neto, fiscal, decimales)
    if decimales_impuesto != decimales:
        candidatas = [(candidatas[0][0], CERO)]
    for base, diferencia in candidatas:
        traslados = _ajustar(_traslados(base, fiscal, decimales_impuesto), diferencia, decimales)
        if traslados is None:
            continue
        ajuste = diferencia
        # Monótono: el bruto desglosa a un importe ≥ base. El max solo cubre un descuento de menos de un centavo
        # sin impuestos que se pierde al desglosar.
        importe_final = base if importe is None else max(importe, base)
        retenciones = _retenciones(base, traslados, fiscal, decimales_impuesto)
        valor_unitario = _valor_unitario(importe_final, partida.cantidad, decimales)
        return _armar(
            partida, valor_unitario, importe_final, importe_final - base, base, traslados, retenciones, ajuste
        )
    raise ErrorImpuestos(f"No se encontró una base sin impuestos que cuadre al centavo con {neto}.")


def calcular(partidas: Iterable[Partida], *, redondeo: str = "partida", moneda: str = "MXN") -> DocumentoCalculado:
    """Calcula cada partida y agrupa como el comprobante CFDI 4.0 (ver el docstring del módulo para el redondeo)."""
    calculadas = []
    for numero, partida in enumerate(partidas, start=1):
        try:
            calculadas.append(calcular_partida(partida, redondeo=redondeo, moneda=moneda))
        except ErrorImpuestos as error:
            raise ErrorImpuestos(f"Partida {numero}: {error}") from None
    if not calculadas:
        raise ErrorImpuestos("El documento no tiene partidas.")
    decimales = decimales_de(moneda)

    grupos: dict[tuple, list] = {}
    retenidos: dict[str, Decimal] = {}
    for calculada in calculadas:
        for linea in calculada.traslados:
            grupo = grupos.setdefault((linea.impuesto, linea.tipo_factor, linea.tasa), [CERO, None])
            grupo[0] += linea.base
            if linea.importe is not None:
                grupo[1] = (grupo[1] or CERO) + linea.importe
        for linea in calculada.retenciones:
            retenidos[linea.impuesto] = retenidos.get(linea.impuesto, CERO) + linea.importe

    traslados = tuple(
        sorted(
            (
                LineaImpuesto(
                    impuesto,
                    tipo_factor,
                    tasa,
                    redondear(base, decimales),
                    None if importe is None else redondear(importe, decimales),
                )
                for (impuesto, tipo_factor, tasa), (base, importe) in grupos.items()
            ),
            key=_orden,
        )
    )
    retenciones = tuple(
        RetencionAgrupada(impuesto, redondear(importe, decimales)) for impuesto, importe in sorted(retenidos.items())
    )
    subtotal = sum((c.importe for c in calculadas), CERO)
    descuento = sum((c.descuento for c in calculadas), CERO)
    total_traslados = _suma(traslados)
    total_retenciones = sum((r.importe for r in retenciones), CERO)
    return DocumentoCalculado(
        partidas=tuple(calculadas),
        moneda=moneda,
        redondeo=redondeo,
        subtotal=subtotal,
        descuento=descuento,
        traslados=traslados,
        retenciones=retenciones,
        total_traslados=redondear(total_traslados, decimales),
        total_retenciones=redondear(total_retenciones, decimales),
        total=redondear(subtotal - descuento + total_traslados - total_retenciones, decimales),
    )
