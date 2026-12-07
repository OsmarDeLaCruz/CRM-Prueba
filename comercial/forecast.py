"""Forecast directivo: pipeline abierto por categoría, en pesos.

Reglas (corrigen al original): las categorías van en español; «Omitido» se muestra aparte y no suma al pipeline ni al
ponderado; ponderado = monto en MXN × probabilidad / 100 (djangom.embudo.models.ponderado); una oportunidad sin tipo
de cambio no se convierte a 0: queda en `sin_tipo_cambio` para avisar.

Umbral (`motivo_de_entrada`): con cotización ligada, se evalúa la venta de sus partidas POR MARCA, en pesos; la
oportunidad entra si alguna marca llega a su umbral (`nucleo.UmbralMarca`) o, si la marca no tiene uno propio, al
general (`Parametros.umbral_forecast`). Sin cotización (o sin partidas), su monto estimado contra el general. Lo que
cuenta en el pipeline sigue siendo el monto de la oportunidad; el umbral solo decide si entra y se muestra por qué.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from djangom.embudo.models import ponderado
from djangom.formato import dinero

from nucleo.models import Parametros, UmbralMarca, clave_marca
from nucleo.montos import a_mxn, tipo_cambio_de

from .models import CategoriaForecast

CERO = Decimal("0")


def monto_mxn(oportunidad) -> Decimal | None:
    return a_mxn(oportunidad.monto, oportunidad.moneda, tipo_cambio_de(oportunidad.moneda))


def ponderado_mxn(oportunidad) -> Decimal | None:
    monto = monto_mxn(oportunidad)
    return None if monto is None else ponderado(monto, oportunidad.probabilidad_efectiva)


@dataclass(frozen=True)
class Motivo:
    """Por qué entró una oportunidad: la marca (None si se evaluó el monto estimado), su monto y el umbral aplicado."""

    marca: str | None
    monto: Decimal
    umbral: Decimal
    propio: bool = False

    @property
    def texto(self) -> str:
        cifra = f"{dinero(self.monto, 'MXN')} desde {dinero(self.umbral, 'MXN')}"
        if self.marca is None:
            return f"Monto estimado {cifra} (umbral general)"
        return f"{self.marca}: {cifra} ({'umbral de la marca' if self.propio else 'umbral general'})"


def motivo_de_entrada(monto_mxn: Decimal | None, marcas_mxn: dict[str, Decimal | None] | None,
                      umbral_general: Decimal, umbrales_marca: dict[str, Decimal]) -> Motivo | None:
    """El motivo si entra al forecast; None si no. `marcas_mxn`: venta por marca de la cotización ligada, en pesos
    (None si falta el tipo de cambio: esa marca no se puede evaluar). `umbrales_marca` va con `clave_marca`.
    Se reporta la marca de mayor monto que pasa, para que el motivo sea el más claro."""
    if marcas_mxn:
        for marca, monto in sorted(marcas_mxn.items(), key=lambda kv: -(kv[1] if kv[1] is not None else -1)):
            if monto is None:
                continue
            propio = umbrales_marca.get(clave_marca(marca))
            umbral = umbral_general if propio is None else propio
            if monto >= umbral:
                return Motivo(marca, monto, umbral, propio is not None)
        return None
    if monto_mxn is not None and monto_mxn >= umbral_general:
        return Motivo(None, monto_mxn, umbral_general)
    return None


def marcas_mxn(cotizaciones: dict, importes: dict) -> dict[int, dict[str, Decimal | None]]:
    """{pk de oportunidad: {marca: venta en pesos}} a partir de comercial.crm.ligadas e importes."""
    salida = {}
    for pk, cot in cotizaciones.items():
        imp = importes.get(cot.pk)
        if imp and imp.marcas:
            tc = tipo_cambio_de(imp.moneda)
            salida[pk] = {m.marca: a_mxn(m.venta, imp.moneda, tc) for m in imp.marcas}
    return salida


@dataclass
class Categoria:
    clave: str
    etiqueta: str
    total: Decimal = CERO
    ponderado: Decimal = CERO
    oportunidades: int = 0


@dataclass
class Resumen:
    categorias: list[Categoria]
    pipeline: Decimal = CERO
    ponderado: Decimal = CERO
    oportunidades: int = 0
    sin_tipo_cambio: list = field(default_factory=list)
    entran: list = field(default_factory=list)


def resumen(oportunidades, umbral: Decimal | None = None, *, marcas: dict | None = None,
            umbrales_marca: dict[str, Decimal] | None = None) -> Resumen:
    """Las oportunidades abiertas que pasan el umbral, por categoría. Omitido se cuenta en su tarjeta, no en el total.
    `marcas` sale de `marcas_mxn`; sin él, cada oportunidad se evalúa por su monto estimado. Las que entran quedan en
    `entran` con `monto_en_mxn`, `ponderado_en_mxn`, `categoria` y `motivo_forecast`."""
    umbral = Parametros.actuales().umbral_forecast if umbral is None else umbral
    umbrales_marca = UmbralMarca.vigentes() if umbrales_marca is None else umbrales_marca
    marcas = marcas or {}
    categorias = {c.value: Categoria(c.value, c.label) for c in CategoriaForecast}
    salida = Resumen(list(categorias.values()))
    for o in oportunidades:
        if not o.etapa.abierta:
            continue
        monto = monto_mxn(o)
        if monto is None:
            salida.sin_tipo_cambio.append(o)
            continue
        motivo = motivo_de_entrada(monto, marcas.get(o.pk), umbral, umbrales_marca)
        if motivo is None:
            continue
        ficha = getattr(o, "ficha", None)
        clave = ficha.categoria_forecast if ficha else CategoriaForecast.POTENCIAL
        peso = ponderado(monto, o.probabilidad_efectiva)
        o.monto_en_mxn, o.ponderado_en_mxn, o.categoria, o.motivo_forecast = monto, peso, clave, motivo
        salida.entran.append(o)
        cat = categorias[clave]
        cat.total += monto
        cat.ponderado += peso
        cat.oportunidades += 1
        if clave != CategoriaForecast.OMITIDO:
            salida.pipeline += monto
            salida.ponderado += peso
            salida.oportunidades += 1
    return salida
