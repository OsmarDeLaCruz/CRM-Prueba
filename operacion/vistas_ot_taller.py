"""Vista de taller: tablero por estado de las OT sin terminar, para la tableta del taller. Sin precios.

Lo urgente y lo que vence hoy o ya venció va primero en cada columna. `?tipo=` deja solo un tipo de OT (p. ej. la carga
de fabricación o maquinado). Empezar, terminar, «Falta material», reanudar y
la foto de avance usan las mismas acciones POST que el detalle (vistas_ot_acciones), con `next` de vuelta aquí.
"""

from datetime import date

from django.shortcuts import render
from django.utils import timezone
from djangom.permisos import requiere

from nucleo.alcance import ots_visibles
from nucleo.empresa import filtrar_por_empresa

from .models import EstadoOT, OrdenTrabajo, Prioridad, TipoFaltante, TipoOT
from .vistas_ot import FILAS_FALTANTE, MODULO, acciones_de, decorar, ficha, puede, ve_cliente

EO = EstadoOT
COLUMNAS = ((EO.ABIERTA, "Por empezar"), (EO.EN_PROCESO, "En proceso"), (EO.ESPERANDO_MATERIAL, "Esperando material"))
def _orden(ot):
    return (ot.prioridad != Prioridad.URGENTE, ot.fecha_compromiso or date.max, ot.fecha, ot.folio)


@requiere(f"{MODULO}.ver")
def taller(request):
    hoy = timezone.localdate()
    tipo = request.GET.get("tipo") if request.GET.get("tipo") in TipoOT.values else ""
    qs = ots_visibles(request.user, filtrar_por_empresa(OrdenTrabajo.objects.filter(estado__in=[c for c, _ in COLUMNAS]), request))
    if tipo:
        qs = qs.filter(tipo=tipo)
    ordenes = sorted(qs.select_related("cliente", "asignado_a").prefetch_related("equipos", "materiales"), key=_orden)
    for ot in ordenes:
        decorar(ot, hoy)
        ot.acciones = acciones_de(request.user, ot)
        ot.fichas = [ficha(e, ot.por_pieza) for e in ot.equipos.all()]
    columnas = [(clave, titulo, [o for o in ordenes if o.estado == clave]) for clave, titulo in COLUMNAS]
    return render(request, "operacion/ot/taller.html", {
        "columnas": columnas, "vacias": [titulo for _, titulo, lista in columnas if not lista], "para_hoy": sum(o.para_hoy for o in ordenes), "hoy": hoy,
        "puede_crear": puede(request.user, "crear"), "tipos_faltante": TipoFaltante.choices,
        "filas_faltante": FILAS_FALTANTE, "ve_cliente": ve_cliente(request.user), "tipo": tipo, "tipos": TipoOT.choices,
    })
