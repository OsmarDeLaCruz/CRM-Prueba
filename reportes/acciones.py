"""Acciones de lectura para el asistente de análisis (Reportes › Asistente): ventas, forecast, existencias y cotizaciones.

Todas son de efecto «lee» y reusan lo que ya calculan las pantallas: los 12 reportes de `reportes.catalogo`, el forecast
de `comercial.forecast`, las existencias de almacén y la vigencia de las cotizaciones. Cada una pide el permiso de su
pantalla y aplica el mismo alcance: «solo lo propio» de ventas fija el vendedor, el forecast respeta sus banderas.

La empresa activa no existe fuera de una sesión de navegador: aquí la razón social llega como parámetro opcional
(`razon_social`, nombre corto o id); sin ella, todas. Los periodos son los de `PeriodoIn` (mes, rango, año, atajo de
calendario), nunca «últimos N días».
"""

from collections import defaultdict
from datetime import date, timedelta
from typing import Literal

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone
from djangom import periodo as dm_periodo
from djangom import permisos
from djangom.acciones import Efecto, NoEncontrado, PaginaIn, PeriodoIn, SinPermiso, accion, paginar
from pydantic import Field

from finanzas.comun import solo_propias
from nucleo.models import RazonSocial

from . import consultas_ventas as ve
from .base import CERO, Filtros, Pesos, nombre
from .catalogo import POR_CLAVE, REPORTES, visible

CLAVES = tuple(r.clave for r in REPORTES)
RAZON = Field(None, description="Nombre corto de la razón social (COEBSA, CDM Pumps, IFB) o su id. Vacío: todas.")


def razon_social(valor: str | None):
    """La razón social activa que nombra `valor` (nombre corto sin distinguir mayúsculas, o id), o None si viene vacío."""
    if not valor or not str(valor).strip():
        return None
    valor = str(valor).strip()
    activas = RazonSocial.objects.activas()
    # isascii: «²».isdigit() es True e int() falla; el largo evita un entero fuera de rango en la base.
    es_id = valor.isascii() and valor.isdigit() and len(valor) <= 9
    criterio = Q(nombre_corto__iexact=valor) | (Q(pk=int(valor)) if es_id else Q())
    razon = activas.filter(criterio).first()
    if razon is None:
        nombres = ", ".join(activas.values_list("nombre_corto", flat=True))
        raise NoEncontrado(f"No hay una razón social activa «{valor}». Las que hay: {nombres}.")
    return razon


def _periodo(datos: PeriodoIn, defecto: str):
    return dm_periodo.periodo_de(datos.parametros(), timezone.localdate(), defecto=defecto)


def _periodo_json(periodo) -> dict:
    return {"desde": periodo.desde, "hasta": periodo.hasta, "etiqueta": periodo.etiqueta}


def _filtros(usuario, periodo, razon, vendedor_id: int | None) -> tuple[Filtros, bool]:
    """Los filtros como los arma la pantalla de reportes; con «solo lo propio», el vendedor es la persona."""
    f = Filtros(periodo.desde, periodo.hasta, razon=razon)
    propias = solo_propias(usuario, "reportes")
    if propias:
        f.vendedor = usuario
    elif vendedor_id is not None:
        f.vendedor = get_user_model().objects.filter(pk=vendedor_id).first()
        if f.vendedor is None:
            raise NoEncontrado(f"No hay un vendedor con id {vendedor_id}.")
    return f, propias


class ConsultaIn(PeriodoIn, PaginaIn):
    reporte: Literal[CLAVES] = Field(description=" · ".join(f"{r.clave}: {r.descripcion}" for r in REPORTES))
    razon_social: str | None = RAZON
    vendedor_id: int | None = Field(None, description="Id del vendedor. Con «solo lo propio» se ignora: es la persona.")
    agrupar: Literal["producto", "linea", "marca"] = Field("producto", description="Solo para ventas-producto.")
    clave: str = Field("", max_length=60, description="Clave del producto: solo para kardex.")
    corte: date | None = Field(None, description="Fecha de corte: solo para existencias. Vacío: fin del mes pasado.")


@accion("reportes.consultar", permiso="reportes.ver", efecto=Efecto.LEE, entrada=ConsultaIn)
def consultar(usuario, datos):
    """Corre uno de los reportes de la pantalla Reportes con sus filtros y devuelve columnas, filas y totales.
    Montos en pesos (MXN); «subtotal» e «importe» van sin IVA. Sin periodo: el año en curso."""
    rep = POR_CLAVE[datos.reporte]
    if not visible(usuario, rep):
        motivo = f"pide además el permiso {rep.permiso}." if rep.permiso else "no está disponible para tu rol."
        raise SinPermiso(f"El reporte «{rep.titulo}» {motivo}")
    periodo = _periodo(datos, "este_anio")
    f, propias = _filtros(usuario, periodo, razon_social(datos.razon_social), datos.vendedor_id)
    f.agrupar, f.clave = datos.agrupar, datos.clave.strip()
    hoy = timezone.localdate()
    f.corte = datos.corte or hoy.replace(day=1) - timedelta(days=1)
    resultado = rep.consulta(f)
    filas, pagina = paginar([{k: v for k, v in fila.items() if not k.startswith("_")} for fila in resultado.filas],
                            datos)  # fmt: skip
    return {
        "reporte": rep.clave, "titulo": rep.titulo,
        "periodo": _periodo_json(periodo) if "periodo" in rep.filtros else None,
        "corte": f.corte if "corte" in rep.filtros else None,
        "razon_social": f.razon.nombre_corto if f.razon else "Todas",
        "vendedor": nombre(f.vendedor) if f.vendedor is not None else "Todos",
        "solo_lo_propio": propias,
        "columnas": [{"clave": c.clave, "titulo": c.titulo, "tipo": c.tipo} for c in resultado.columnas],
        "filas": filas, "totales": resultado.totales, "avisos": resultado.avisos, **pagina,
    }  # fmt: skip


class ResumenVentasIn(PeriodoIn):
    razon_social: str | None = RAZON
    vendedor_id: int | None = Field(None, description="Id del vendedor. Con «solo lo propio» se ignora: es la persona.")


def _sumar(lista) -> dict:
    return {"operaciones": len(lista), "subtotal": sum((v.subtotal for v in lista), CERO),
            "total": sum((v.total for v in lista), CERO)}  # fmt: skip


@accion("reportes.resumen_ventas", permiso="reportes.ver", efecto=Efecto.LEE, entrada=ResumenVentasIn)
def resumen_ventas(usuario, datos):
    """Ventas del periodo (cotizaciones aceptadas y remisiones facturadas sin cotización, como el reporte «Ventas»):
    total y desglose por razón social, por vendedor y por marca. «subtotal» va en pesos sin IVA; «total», con IVA.
    Sin periodo: el mes en curso."""
    periodo = _periodo(datos, "este_mes")
    f, propias = _filtros(usuario, periodo, razon_social(datos.razon_social), datos.vendedor_id)
    pesos = Pesos()
    lista = ve._ventas(f, pesos)
    por_empresa, por_vendedor = defaultdict(list), defaultdict(list)
    for v in lista:
        documento = v.cotizacion or v.remision
        por_empresa[documento.razon_social.nombre_corto].append(v)
        por_vendedor[nombre(v.vendedor)].append(v)
    f.agrupar = "marca"
    marcas = ve.ventas_producto(f)

    def orden(grupos):
        filas = [{"nombre": k, **_sumar(vs)} for k, vs in grupos.items()]
        return sorted(filas, key=lambda r: -r["subtotal"])

    return {
        "periodo": _periodo_json(periodo),
        "razon_social": f.razon.nombre_corto if f.razon else "Todas",
        "vendedor": nombre(f.vendedor) if f.vendedor is not None else "Todos",
        "solo_lo_propio": propias,
        "total": _sumar(lista),
        "por_razon_social": orden(por_empresa),
        "por_vendedor": orden(por_vendedor),
        "por_marca": [{"marca": r["grupo"], "importe_sin_iva": r["importe"], "cantidad": r["cantidad"]}
                      for r in marcas.filas],
        "avisos": pesos.avisos() + [a for a in marcas.avisos if a not in pesos.avisos()],
    }  # fmt: skip


class ForecastIn(PaginaIn):
    razon_social: str | None = RAZON
    limite: int = Field(20, ge=1, le=200, description="Oportunidades por página, de mayor a menor monto.")


@accion("reportes.forecast", permiso="crm.ver", efecto=Efecto.LEE, entrada=ForecastIn)
def forecast(usuario, datos):
    """Forecast directivo: el pipeline abierto que pasa el umbral, en pesos, por categoría, vendedor, marca y mes de
    cierre, con las oportunidades que entran. «Omitido» se cuenta aparte y no suma al pipeline. Sin «forecast completo»
    solo cuenta las oportunidades de las que la persona es responsable."""
    from djangom.embudo.models import Oportunidad, TipoEtapa

    from comercial import crm
    from comercial import forecast as fc
    from comercial.models import CategoriaForecast
    from comercial.vistas_forecast import desglose
    from nucleo.models import Parametros, UmbralMarca, clave_marca
    from nucleo.roles import bandera

    if not bandera(usuario, "ver_forecast"):
        raise SinPermiso("Tu cuenta no ve el forecast.")
    completo = bandera(usuario, "forecast_completo")
    qs = Oportunidad.objects.all() if completo else permisos.visibles(usuario, Oportunidad.objects.all())
    if not completo:
        qs = qs.filter(responsable=usuario)
    razon = razon_social(datos.razon_social)
    if razon is not None:
        qs = qs.filter(ficha__razon_social=razon)
    oportunidades = list(qs.filter(etapa__tipo=TipoEtapa.ABIERTA).select_related("contacto", "etapa", "responsable",
                                                                                  "ficha"))  # fmt: skip
    cotizaciones = crm.ligadas(oportunidades)
    importes = crm.importes(cotizaciones.values())
    umbral = Parametros.actuales().umbral_forecast
    resumen = fc.resumen(oportunidades, umbral, marcas=fc.marcas_mxn(cotizaciones, importes),
                         umbrales_marca={clave_marca(u.marca): u.umbral for u in UmbralMarca.objects.all()})  # fmt: skip
    cuentan = sorted(resumen.entran, key=lambda o: -o.monto_en_mxn)
    en_pipeline = [o for o in cuentan if o.categoria != CategoriaForecast.OMITIDO]
    por_vendedor, por_marca = desglose(en_pipeline, cotizaciones, importes)
    por_mes, sin_fecha = defaultdict(lambda: CERO), 0
    for o in en_pipeline:
        if o.cierre_estimado:
            por_mes[o.cierre_estimado.strftime("%Y-%m")] += o.monto_en_mxn
        else:
            sin_fecha += 1
    filas, pagina = paginar(cuentan, datos)
    return {
        "razon_social": razon.nombre_corto if razon else "Todas",
        "completo": completo, "umbral_general": umbral,
        "pipeline": resumen.pipeline, "ponderado": resumen.ponderado, "oportunidades_en_pipeline": resumen.oportunidades,
        "categorias": [{"categoria": c.etiqueta, "total": c.total, "ponderado": c.ponderado,
                        "oportunidades": c.oportunidades} for c in resumen.categorias],
        "por_vendedor": dict(sorted(por_vendedor.items(), key=lambda kv: -kv[1])),
        "por_marca": dict(sorted(por_marca.items(), key=lambda kv: -kv[1])),
        "por_mes_de_cierre": dict(sorted(por_mes.items())), "sin_cierre_estimado": sin_fecha,
        "sin_tipo_de_cambio": len(resumen.sin_tipo_cambio),
        "oportunidades": [{
            "id": o.pk, "titulo": o.titulo, "cliente": o.contacto.nombre, "vendedor": nombre(o.responsable),
            "etapa": o.etapa.nombre, "categoria": CategoriaForecast(o.categoria).label, "monto_mxn": o.monto_en_mxn,
            "ponderado_mxn": o.ponderado_en_mxn, "cierre_estimado": o.cierre_estimado, "motivo": o.motivo_forecast.texto,
        } for o in filas],
        **pagina,
    }  # fmt: skip


class ExistenciasIn(PaginaIn):
    razon_social: str | None = RAZON
    q: str = Field("", max_length=80, description="Busca por clave o nombre del producto.")
    solo_bajo_minimo: bool = Field(False, description="Solo los productos con existencia por debajo de su mínimo.")


def _almacenes(razon) -> list[tuple]:
    """(razón, almacén) de las razones activas que ya tienen almacén. Una lectura no da de alta almacenes."""
    razones = [razon] if razon is not None else list(RazonSocial.objects.activas().select_related("almacen"))
    return [(r, r.almacen) for r in razones if r.almacen_id]


@accion("reportes.existencias", permiso="inventario.ver", efecto=Efecto.LEE, entrada=ExistenciasIn)
def existencias(usuario, datos):
    """Existencias por razón social (cada una tiene su almacén): físico, apartado, disponible y mínimo de cada
    producto, y cuántos están bajo mínimo. Con `solo_bajo_minimo`, solo esos. Cantidades, no costos."""
    from djangom.inventario.vistas import completar

    from almacen import servicios
    from almacen.vistas_inventario import existencias as consulta

    razon = razon_social(datos.razon_social)
    almacenes = _almacenes(razon)
    bajo = {r.nombre_corto: servicios.bajo_minimo(a) for r, a in almacenes}
    resumen = [{"razon_social": nombre_corto, "bajo_minimo": qs.count()} for nombre_corto, qs in bajo.items()]
    if datos.solo_bajo_minimo:
        q = datos.q.strip()
        filtro = (Q(codigo__icontains=q) | Q(nombre__icontains=q)) if q else Q()
        filas = [{"razon_social": nombre_corto, "clave": p.codigo, "producto": p.nombre, "existencia": p.existencia,
                  "minimo": p.minimo, "faltan": p.minimo - p.existencia}
                 for nombre_corto, qs in bajo.items() for p in qs.filter(filtro).order_by("codigo")]  # fmt: skip
        pagina_filas, pagina = paginar(filas, datos)
        return {"por_razon_social": resumen, "productos": pagina_filas, **pagina}
    if razon is not None and not almacenes:
        return {"por_razon_social": resumen, "productos": [], **paginar([], datos)[1]}
    # Con una razón social, las cifras son las de su almacén; con todas, la suma y el físico de cada una.
    almacen = almacenes[0][1] if razon is not None else None
    qs = consulta({"q": datos.q.strip()}, almacen, empresas=almacenes).order_by("codigo")
    pagina_filas, pagina = paginar(qs, datos)
    productos = []
    for p in pagina_filas:
        completar(p)
        productos.append({
            "clave": p.codigo, "producto": p.nombre, "existencia": p.existencia, "apartado": p.apartado,
            "disponible": p.disponible, "minimo": p.minimo, "bajo_minimo": p.bajo_minimo,
            "por_razon_social": {r.nombre_corto: getattr(p, f"fisico_{r.pk}") for r, _ in almacenes},
        })  # fmt: skip
    return {"por_razon_social": resumen, "productos": productos, **pagina}


class PorVencerIn(PeriodoIn, PaginaIn):
    razon_social: str | None = RAZON


@accion("reportes.cotizaciones_por_vencer", permiso="cotizaciones.ver", efecto=Efecto.LEE, entrada=PorVencerIn)
def cotizaciones_por_vencer(usuario, datos):
    """Cotizaciones abiertas (enviadas o en seguimiento) cuya vigencia termina en el periodo, de la que vence antes a
    la que vence después. Sin periodo: el mes en curso. Con «solo lo propio», solo las de la persona. Un
    `dias_para_vencer` negativo es una cotización ya vencida que nadie ha cerrado."""
    from comercial.models import EstadoCotizacion as E
    from comercial.vistas_cotizaciones import visibles

    periodo = _periodo(datos, "este_mes")
    qs = visibles(usuario).filter(estado__in=[E.ENVIADA, E.EN_SEGUIMIENTO],
                                  venta__vigencia__range=(periodo.desde, periodo.hasta))  # fmt: skip
    razon = razon_social(datos.razon_social)
    if razon is not None:
        qs = qs.filter(razon_social=razon)
    filas, pagina = paginar(qs.order_by("venta__vigencia", "pk"), datos)
    hoy = timezone.localdate()
    return {
        "periodo": _periodo_json(periodo), "razon_social": razon.nombre_corto if razon else "Todas",
        "cotizaciones": [{
            "id": c.pk, "folio": c.folio, "cliente": c.venta.cliente.nombre, "vendedor": nombre(c.venta.vendedor),
            "razon_social": c.razon_social.nombre_corto, "estado": c.get_estado_display(),
            "subtotal_sin_iva": c.venta.subtotal - c.venta.descuento, "total": c.venta.total, "moneda": c.venta.moneda,
            "vence": c.venta.vigencia, "dias_para_vencer": (c.venta.vigencia - hoy).days,
        } for c in filas],
        **pagina,
    }  # fmt: skip

