"""Forecast directivo: pipeline abierto que pasa el umbral (general o de su marca), por categoría, vendedor, marca y mes de cierre.

Entra quien ve el CRM y tiene «ver_forecast». Con «forecast_completo» ve el pipeline de todos los vendedores; sin
ella, solo las oportunidades de las que es responsable (las dos banderas se ajustan por cuenta en Configuración). Las cifras salen de comercial.forecast; las gráficas, de djangom.graficas (barras, eje modular).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from djangom import permisos
from djangom.embudo.models import TipoEtapa
from djangom.formato import dinero
from djangom.graficas import LIENZOS_ANCHOS, Fila, adaptable, barras, columnas
from djangom.permisos import requiere

from nucleo.models import Parametros, UmbralMarca, clave_marca
from nucleo.roles import bandera

from . import crm, forecast
from .models import DESCRIPCION_FORECAST, CategoriaForecast
from .vistas_crm import TONO_CATEGORIA

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
TOPE_MARCAS = 12


def compacto(valor) -> str:
    """Eje de pesos: «250 mil», «1.5 millones»."""
    valor = float(valor or 0)
    if abs(valor) >= 1_000_000:
        n = valor / 1_000_000
        return f"{n:,.1f}".rstrip("0").rstrip(".") + (" millón" if n == 1 else " millones")
    if abs(valor) >= 1000:
        return f"{valor / 1000:,.0f} mil"
    return f"{valor:,.0f}"


def _mes(d: date) -> date:
    return d.replace(day=1)


def _meses_entre(desde: date, hasta: date) -> list[date]:
    salida, actual = [], desde
    while actual <= hasta:
        salida.append(actual)
        actual = date(actual.year + actual.month // 12, actual.month % 12 + 1, 1)
    return salida


def _barras(totales: dict, titulo: str, urls: dict | None = None):
    filas = sorted(totales.items(), key=lambda kv: -kv[1])
    datos = [Fila(e, float(v), dinero(v, "MXN", centavos=False), url=(urls or {}).get(e, "")) for e, v in filas]
    return adaptable("anchos", [(a, barras(datos, titulo=titulo, ancho=a)) for a in LIENZOS_ANCHOS]) if datos else ""


def desglose(en_pipeline, cotizaciones, importes) -> tuple[dict, dict]:
    """({vendedor: monto MXN}, {marca: monto MXN}) del pipeline. Una oportunidad con varias marcas se reparte parejo
    entre ellas para no contarla dos veces. Lo usan la pantalla y la acción `reportes.forecast` del asistente."""
    por_vendedor = defaultdict(Decimal)
    for o in en_pipeline:
        nombre = (o.responsable.get_full_name() or o.responsable.get_username()) if o.responsable else "Sin vendedor"
        por_vendedor[nombre] += o.monto_en_mxn
    por_marca = defaultdict(Decimal)
    for o in en_pipeline:
        cot = cotizaciones.get(o.pk)
        marcas = [m.marca for m in importes[cot.pk].marcas] if cot else []
        marcas = marcas or [crm.SIN_MARCA]
        for m in marcas:
            por_marca[m] += o.monto_en_mxn / len(marcas)
    return dict(por_vendedor), dict(por_marca)


@requiere("crm.ver")
def forecast_directivo(request):
    if not bandera(request.user, "ver_forecast"):
        return permisos.sin_permiso(request, modulo="crm")
    completo = bandera(request.user, "forecast_completo")
    umbral = Parametros.actuales().umbral_forecast
    hoy = timezone.localdate()
    base = crm.base(request, completo=completo)
    if not completo:
        base = base.filter(responsable=request.user)
    oportunidades = list(base.filter(etapa__tipo=TipoEtapa.ABIERTA))
    cotizaciones = crm.ligadas(oportunidades)
    importes = crm.importes(cotizaciones.values())
    umbrales_marca = UmbralMarca.objects.all()
    resumen = forecast.resumen(oportunidades, umbral, marcas=forecast.marcas_mxn(cotizaciones, importes),
                               umbrales_marca={clave_marca(u.marca): u.umbral for u in umbrales_marca})
    for c in resumen.categorias:
        c.descripcion = DESCRIPCION_FORECAST.get(c.clave, "")
        c.tono = TONO_CATEGORIA.get(c.clave, "neutro")
        c.texto_oportunidades = crm.plural(c.oportunidades, "oportunidad", "oportunidades")

    cuentan = sorted(resumen.entran, key=lambda o: -o.monto_en_mxn)
    en_pipeline = [o for o in cuentan if o.categoria != CategoriaForecast.OMITIDO]

    por_vendedor, por_marca = desglose(en_pipeline, cotizaciones, importes)
    marcas_orden = sorted(por_marca.items(), key=lambda kv: -kv[1])
    if len(marcas_orden) > TOPE_MARCAS:
        resto = sum((v for _, v in marcas_orden[TOPE_MARCAS - 1:]), Decimal("0"))
        marcas_orden = [*marcas_orden[: TOPE_MARCAS - 1], ("Otras marcas", resto)]
    url_crm = reverse("comercial:crm")
    urls_marca = {m: f"{url_crm}?marca={m}" for m, _ in marcas_orden if m not in (crm.SIN_MARCA, "Otras marcas")}

    por_mes = defaultdict(Decimal)
    sin_fecha = 0
    for o in en_pipeline:
        if o.cierre_estimado:
            por_mes[_mes(o.cierre_estimado)] += o.monto_en_mxn
        else:
            sin_fecha += 1
    grafica_mes = ""
    if por_mes:
        meses = _meses_entre(min([*por_mes, _mes(hoy)]), max([*por_mes, _mes(hoy)]))
        datos = [(f"{MESES[m.month - 1]} {m.year % 100:02d}", float(por_mes.get(m, 0))) for m in meses]
        grafica_mes = adaptable("anchos", [
            (a, columnas(datos, formato=compacto, titulo="Pipeline por mes de cierre estimado", ancho=a))
            for a in LIENZOS_ANCHOS
        ])  # fmt: skip

    return render(request, "comercial/crm/forecast.html", {
        "umbral": umbral,
        "umbrales_marca": umbrales_marca,
        "resumen": resumen,
        "texto_total": crm.plural(resumen.oportunidades, "oportunidad", "oportunidades"),
        "oportunidades": cuentan,
        "grafica_vendedor": _barras(por_vendedor, "Pipeline por vendedor"),
        "grafica_marca": _barras(dict(marcas_orden), "Pipeline por marca o línea", urls_marca),
        "grafica_mes": grafica_mes,
        "sin_fecha": crm.plural(sin_fecha, "oportunidad sin cierre estimado", "oportunidades sin cierre estimado")
        if sin_fecha else "",
        "completo": completo,
        "tonos": TONO_CATEGORIA,
    })
