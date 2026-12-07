"""Acciones POST de la orden de trabajo: estado, terminar, cancelar, equipos, material, bitácora, fotos y acta.

Cada una pregunta lo mismo que `vistas_ot.acciones_de` (el botón que no se ve tampoco se puede forzar) y escribe solo
por operacion.servicios; un ValidationError vuelve como aviso con `responder`.
"""

from functools import wraps

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST, require_safe
from djangom import permisos
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.descarga import servir
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, responder

from nucleo.roles import puede_accion

from . import servicios, servicios_faltantes
from .forms_ot import EquipoForm, FotoForm, MaterialForm, MotivoForm, NotaForm, series_de
from .models import EquipoOT, EstadoOT, FaltanteOT, MaterialOT
from .vistas_ot import MODULO, acciones_de, fotos_de, obtener, url_detalle, url_o_vacio

EO = EstadoOT
DESTINOS = {EO.EN_PROCESO: ("iniciar", "reanudar"), EO.ESPERANDO_MATERIAL: ("esperar",), EO.ENTREGADA: ("entregar",),
            EO.CERRADA: ("cerrar",)}  # fmt: skip


def mensaje_de(error: ValidationError) -> str:
    return " ".join(error.messages)


def accion(nombre: str):
    """POST con «ordenes_trabajo.ver» y la acción `nombre` permitida sobre la OT; si no, 403."""

    def decorador(vista):
        @require_POST
        @requiere(f"{MODULO}.ver")
        @wraps(vista)
        def envuelta(request, pk, *args, **kwargs):
            ot = obtener(pk, request.user)
            if not acciones_de(request.user, ot).get(nombre):
                return permisos.sin_permiso(request, "Esta acción no está disponible para ti o para esta orden.",
                                            modulo=MODULO)  # fmt: skip
            try:
                return vista(request, ot, *args, **kwargs)
            except ValidationError as error:
                return responder(request, url_detalle(ot), mensaje_de(error), ok=False)

        return envuelta

    return decorador


@require_POST
@requiere(f"{MODULO}.ver")
def estado(request, pk):
    ot = obtener(pk, request.user)
    destino = request.POST.get("destino", "")
    permitidas = acciones_de(request.user, ot)
    if destino not in DESTINOS or not any(permitidas.get(a) for a in DESTINOS[destino]):
        return permisos.sin_permiso(request, "Ese cambio de estado no está disponible.", modulo=MODULO)
    try:
        ot = servicios.cambiar_estado_ot(ot, request.user, destino, request.POST.get("nota", "")[:500])
    except ValidationError as error:
        return responder(request, url_detalle(ot), mensaje_de(error), ok=False)
    return responder(request, url_detalle(ot), f"La orden {ot.folio} quedó {ot.get_estado_display().lower()}.")


@accion("terminar")
def terminar(request, ot):
    salidas = servicios.terminar_ot(ot, request.user, series_de(request.POST, ot.equipos.all()))
    texto = f"Orden terminada. {salidas} {'salida' if salidas == 1 else 'salidas'} de inventario."
    return responder(request, url_detalle(ot), f"{texto} Ya puedes generar el acta de cada equipo.")


@accion("cancelar")
def cancelar(request, ot):
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_detalle(ot), errores_de(form), ok=False)
    servicios.cancelar_ot(ot, request.user, form.cleaned_data["motivo"])
    return responder(request, url_detalle(ot), f"Se canceló la orden {ot.folio}.")


def _renglon(ot) -> str:
    return "la pieza" if ot.por_pieza else "el equipo"


def _equipo(ot, equipo_pk) -> EquipoOT:
    return get_object_or_404(EquipoOT, pk=equipo_pk, orden_trabajo=ot)


@accion("editar")
def equipo_guardar(request, ot, equipo_pk=None):
    equipo = _equipo(ot, equipo_pk) if equipo_pk else None
    form = EquipoForm(request.POST, instance=equipo, prefix=f"eq{equipo_pk or 'nuevo'}", por_pieza=ot.por_pieza)
    if not form.is_valid():
        return responder(request, url_detalle(ot), errores_de(form), ok=False, ancla="equipos")
    equipo = servicios.guardar_equipo(ot, request.user, form.cleaned_data, equipo=equipo)
    return responder(request, url_detalle(ot), f"Se guardó {_renglon(ot)} {equipo.orden}.", ancla=f"equipo-{equipo.pk}")


@accion("editar")
def equipo_duplicar(request, ot, equipo_pk):
    copia = servicios.duplicar_equipo(_equipo(ot, equipo_pk), request.user)
    return responder(request, url_detalle(ot), f"Se duplicó como {_renglon(ot)} {copia.orden}.", ancla=f"equipo-{copia.pk}")


@accion("editar")
def equipo_quitar(request, ot, equipo_pk):
    servicios.quitar_equipo(_equipo(ot, equipo_pk), request.user)
    return responder(request, url_detalle(ot), f"Se quitó {_renglon(ot)}.", ancla="equipos")


@accion("material")
def material_agregar(request, ot):
    form = MaterialForm(request.POST, ot=ot)
    if not form.is_valid():
        return responder(request, url_detalle(ot), errores_de(form), ok=False, ancla="material")
    d = form.cleaned_data
    servicios.agregar_material(ot, request.user, cantidad=d["cantidad"], producto=d["producto"],
                               descripcion=d["descripcion"] or "", equipo=d["equipo"],
                               solicitado_almacen=d["solicitado_almacen"])  # fmt: skip
    return responder(request, url_detalle(ot), "Se agregó el material.", ancla="material")


def _material(ot, material_pk) -> MaterialOT:
    return get_object_or_404(MaterialOT, pk=material_pk, orden_trabajo=ot)


@accion("material")
def material_apartar(request, ot, material_pk):
    servicios.apartar_material(_material(ot, material_pk), request.user)
    return responder(request, url_detalle(ot), "Se apartó el material.", ancla="material")


@accion("surtir")
def material_surtir(request, ot, material_pk):
    servicios.surtir_material(_material(ot, material_pk), request.user)
    return responder(request, url_detalle(ot), "Se surtió el material.", ancla="material")


@accion("material")
def material_cancelar(request, ot, material_pk):
    servicios.cancelar_material(_material(ot, material_pk), request.user, request.POST.get("motivo", "")[:300])
    return responder(request, url_detalle(ot), "Se quitó el material y se liberó su apartado.", ancla="material")


def _tras_pedir_compra(request, ot, solicitud):
    """A la ficha de la solicitud solo quien puede abrirla: Taller pide compras sin ver el módulo y vuelve a la OT."""
    ficha = puede_accion(request.user, "ordenes_compra", "ver") and url_o_vacio("compras:solicitud_detalle", solicitud.pk)
    return responder(request, ficha or url_detalle(ot), f"Se pidió la compra con la solicitud {solicitud.folio}.")


@accion("comprar")
def solicitar_compra(request, ot):
    material_pk = request.POST.get("material")
    materiales = [_material(ot, material_pk)] if material_pk else None
    return _tras_pedir_compra(request, ot, servicios.solicitar_compra_ot(ot, request.user, materiales))


@accion("bitacora")
def nota(request, ot):
    form = NotaForm(request.POST)
    if not form.is_valid():
        return responder(request, url_detalle(ot), errores_de(form), ok=False, ancla="bitacora")
    servicios.nota_ot(ot, request.user, form.cleaned_data["texto"])
    return responder(request, url_detalle(ot), "Se anotó en la bitácora.", ancla="bitacora")


@accion("bitacora")
def foto(request, ot):
    form = FotoForm(request.POST, request.FILES)
    if not form.is_valid():
        return responder(request, url_detalle(ot), errores_de(form), ok=False, ancla="bitacora")
    descripcion = form.cleaned_data["descripcion"] or "Avance del taller"
    try:
        adjuntos.subir(ot, form.cleaned_data["foto"], request.user, descripcion=descripcion)
    except ValidationError as error:
        return responder(request, url_detalle(ot), mensaje_de(error), ok=False, ancla="bitacora")
    servicios.nota_ot(ot, request.user, f"Foto: {descripcion}")
    return responder(request, url_detalle(ot), "Se subió la foto.", ancla="bitacora")


@require_safe
@requiere(f"{MODULO}.ver")
def foto_ver(request, pk, adjunto_pk):
    """La foto de la bitácora: quien ve la OT ve sus fotos (las URL de djangom.adjuntos no están montadas)."""
    ot = obtener(pk, request.user)
    adjunto = fotos_de(ot).filter(pk=adjunto_pk).first()
    if adjunto is None:
        raise Http404("Foto no encontrada")
    return servir(adjunto)


@accion("acta")
def acta(request, ot, equipo_pk):
    acta = servicios.acta_desde_ot(ot, _equipo(ot, equipo_pk), request.user)
    destino = url_o_vacio("operacion:equipo_detalle", acta.pk) or url_detalle(ot)
    return responder(request, destino, f"Se generó el acta {acta.folio}.")



@accion("faltante")
def faltante(request, ot):
    """El diálogo «Falta material»: qué falta (tipo, texto, cantidad opcional), y la OT queda esperando material."""
    p = request.POST
    partidas = servicios_faltantes.partidas_de(p.getlist("tipo"), p.getlist("descripcion"), p.getlist("cantidad"))
    servicios_faltantes.reportar_faltante(ot, request.user, partidas, p.get("nota", ""))
    ancla = None if request.POST.get("next") else "faltantes"  # el taller vuelve a su tablero, sin ancla
    return responder(request, url_detalle(ot), "Se avisó al vendedor y a compras de lo que falta.", ancla=ancla)


def _faltante(ot, faltante_pk) -> FaltanteOT:
    return get_object_or_404(FaltanteOT, pk=faltante_pk, orden_trabajo=ot)


@accion("comprar_faltante")
def faltante_comprar(request, ot, faltante_pk):
    return _tras_pedir_compra(request, ot, servicios_faltantes.comprar_faltante(_faltante(ot, faltante_pk), request.user))


@accion("atender_faltante")
def faltante_atender(request, ot, faltante_pk):
    servicios_faltantes.atender_faltante(_faltante(ot, faltante_pk), request.user, request.POST.get("resolucion", "")[:300])
    return responder(request, url_detalle(ot), "El faltante quedó atendido.", ancla="faltantes")
