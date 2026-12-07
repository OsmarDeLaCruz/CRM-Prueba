"""El tablero de indicadores del embudo: cifras del periodo, embudo de hoy, pronóstico por mes, conversión, tiempo
en cada etapa y motivos de pérdida, con las gráficas SVG de djangom.graficas.

Periodo con djangom.periodo (por defecto el año en curso: un periodo de calendario, nunca una ventana que se mueve).
Lo que es foto de hoy (el embudo por etapa) no depende del periodo y lo dice en su título. Los montos son de una
moneda (`?moneda=`, la primera de EMBUDO_MONEDAS por defecto).
"""

from functools import partial

from django.shortcuts import render
from django.utils import timezone

from djangom import permisos
from djangom.formato import dinero, dinero_compacto
from djangom.graficas import LIENZOS_ANCHOS, LIENZOS_MEDIOS, Fila, adaptable, barras, columnas, embudo
from djangom.periodo import barra_periodo, periodo_de
from djangom.permisos import requiere

from . import indicadores
from .consultas import monedas_del_embudo, por_responsable, responsable_pedido
from .models import Oportunidad
from .tablero import responsables_visibles


def grafica_pronostico(p: indicadores.Pronostico, periodo) -> str:
    """Columnas del pronóstico por mes con escala modular (djangom.graficas.escala_eje); el mes de hoy y los que el
    periodo corta van como parciales."""
    hoy = periodo.referencia
    datos, parciales = [], {}
    for i, m in enumerate(p.meses):
        datos.append((m.etiqueta, m.total))
        if (m.anio, m.mes) == (hoy.year, hoy.month):
            parciales[i] = "el mes en curso: lo ganado hasta hoy y lo ponderado de lo que sigue abierto"
    formato = partial(dinero_compacto, moneda=p.moneda)
    return adaptable(
        "anchos",
        [
            (a, columnas(datos, formato, titulo="Pronóstico por mes de cierre", ancho=a, parciales=parciales))
            for a in LIENZOS_ANCHOS
        ],
    )


def grafica_embudo(conv: indicadores.Conversion) -> str:
    pasos = [("Creadas", conv.creadas), *[(p.titulo, p.cantidad) for p in conv.pasos]]
    return adaptable(
        "anchos",
        [(a, embudo(pasos, titulo="Conversión de las creadas en el periodo", ancho=a)) for a in LIENZOS_ANCHOS],
    )


def grafica_por_etapa(hoy: indicadores.EmbudoHoy) -> str:
    filas = [
        Fila(f.etapa.nombre, float(f.monto), f"{dinero(f.monto, hoy.moneda, centavos=False)} · {f.cantidad}")
        for f in hoy.filas
    ]
    columna = max((f.texto for f in filas), key=len, default="")
    return adaptable(
        "medios",
        [(a, barras(filas, titulo="Abiertas por etapa hoy", ancho=a, columna=columna)) for a in LIENZOS_MEDIOS],
    )


def grafica_motivos(motivos: list[indicadores.FilaMotivo]) -> str:
    filas = [Fila(m.motivo, m.cantidad, f"{m.cantidad}") for m in motivos]
    return adaptable("medios", [(a, barras(filas, titulo="Motivos de pérdida", ancho=a)) for a in LIENZOS_MEDIOS])


@requiere("embudo.ver")
def tablero_indicadores(request):
    hoy = timezone.localdate()
    periodo = periodo_de(request.GET, hoy, defecto="este_anio")
    monedas = monedas_del_embudo()
    moneda = request.GET.get("moneda") if request.GET.get("moneda") in monedas else monedas[0]
    responsable = responsable_pedido(request.GET)
    qs = por_responsable(permisos.visibles(request.user, Oportunidad), request.user, responsable)
    pron = indicadores.pronostico(qs, periodo, moneda, hoy)
    foto = indicadores.embudo_hoy(qs, moneda)
    conv = indicadores.conversion(qs, periodo)
    motivos = indicadores.motivos_perdida(qs, periodo, moneda)
    contexto = {
        "periodo": periodo,
        "barra": barra_periodo(periodo, request.GET),
        "moneda": moneda,
        "monedas": monedas if len(monedas) > 1 else [],
        "responsable": responsable,
        "responsables": responsables_visibles(request),
        "pronostico": pron,
        "foto": foto,
        "conversion": conv,
        "tiempos": indicadores.tiempos_por_etapa(qs, periodo),
        "cierres": indicadores.cierres(qs, periodo, moneda),
        "motivos": motivos,
        "g_pronostico": grafica_pronostico(pron, periodo),
        "g_etapas": grafica_por_etapa(foto) if foto.cantidad else "",
        "g_conversion": grafica_embudo(conv) if conv.creadas else "",
        "g_motivos": grafica_motivos(motivos) if motivos else "",
        "puede_editar": permisos.puede(request.user, "embudo.editar"),
        "seccion": "indicadores",
    }
    return render(request, "djangom/embudo/indicadores.html", contexto)
