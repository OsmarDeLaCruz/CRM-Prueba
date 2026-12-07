"""Pantallas de referencia de gastos (docs/dominio.md, «Interfaz»): funcionales, con los componentes `dm-`. Un CRM hace las
suyas sobre `acciones` y `consultas`. Todo lo que escribe va por `acciones.ejecutar`.

Permisos del módulo «gastos»: ver (los suyos, reporte, exportar), editar (capturar y mover los suyos) y administrar (ver
todos, aprobar, rechazar, reembolsar y las categorías). Lo ajeno responde 404.
"""

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.adjuntos.descarga import servir
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.exportar import Metadatos, respuesta_excel
from djangom.periodo import CLAVES_PERIODO
from djangom.permisos import requiere
from djangom.sat import FormaPago
from djangom.web.vistas import paginar, responder

from . import consultas
from .formularios import CategoriaForm, GastoForm
from .models import TRANSICIONES, CategoriaGasto, Estado, FormaPagoGasto, Gasto

HISTORIAL_MAX = 100


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def _form_pagina(request, form, titulo: str, volver: str, **extra):
    status = 422 if form.is_bound and form.errors else 200
    return render(request, "djangom/gastos/form.html", {"form": form, "titulo": titulo, "volver": volver, **extra},
                  status=status)  # fmt: skip


def _guardar(request, form, nombre: str, datos, mensaje: str, destino, titulo: str, volver: str):
    """Valida `form` y corre la acción con `datos()`: al salir, a `destino(valor)`; si no, la página con sus errores."""
    if form.is_valid():
        try:
            valor = acciones.ejecutar(nombre, request.user, datos()).valor
        except acciones.NoEncontrado:
            raise Http404 from None
        except acciones.SinPermiso as error:
            return responder(request, volver, error.mensaje, ok=False)
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            return responder(request, destino(valor), mensaje)
    return _form_pagina(request, form, titulo, volver)


def _boton(request, pk: int, nombre: str, datos: dict, mensaje: str):
    """Un botón del detalle: una regla de negocio vuelve como aviso."""
    destino = reverse("djangom_gastos:detalle", args=[pk])
    try:
        acciones.ejecutar(nombre, request.user, {"id": pk, **datos})
    except acciones.NoEncontrado:
        raise Http404 from None
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False)
    return responder(request, destino, mensaje)


def _filtros_del_contexto(request, filtros: dict, periodo) -> dict:
    return {
        "filtros": filtros, "periodo": periodo, "estados": Estado.choices, "formas_pago": FormaPagoGasto.choices,
        "categorias": consultas.categorias_de(request.user, activas=False), "personas": consultas.personas(request.user),
    }  # fmt: skip


@requiere("gastos.ver")
def lista(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("GASTOS_POR_PAGINA", 50))
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "djangom/gastos/lista.html", {
        **_filtros_del_contexto(request, filtros, periodo),
        "gastos": pagina.object_list, "pagina": pagina, "consulta": _consulta_sin(request, {"pagina"}),
        "sin_periodo": sin_periodo, "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "puede_editar": permisos.puede(request.user, "gastos.editar"),
        "puede_administrar": permisos.puede(request.user, "gastos.administrar"),
    })  # fmt: skip


@requiere("gastos.ver")
def exportar(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    elegidos = [("Periodo", periodo.etiqueta if periodo else ""), ("Estado", filtros["estado"])]
    metadatos = Metadatos(por=consultas.nombre_de(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(consultas.tabla_gastos(qs, periodo), "Gastos", metadatos=metadatos)


def _agrupar(request) -> str:
    return request.GET.get("agrupar") if request.GET.get("agrupar") in consultas.AGRUPAR else "categoria"


@requiere("gastos.ver")
def reporte(request):
    qs, filtros, periodo = consultas.del_reporte(request.user, request.GET)
    agrupar = _agrupar(request)
    filas = consultas.por(qs, agrupar)
    return render(request, "djangom/gastos/reporte.html", {
        **_filtros_del_contexto(request, filtros, periodo),
        "filas": filas, "agrupar": agrupar, "titulo_grupo": consultas.TITULOS[agrupar],
        "suma": sum((f["total"] for f in filas), consultas.CERO), "cuantos": sum(f["cuantos"] for f in filas),
        "consulta": _consulta_sin(request, {"pagina"}),
    })  # fmt: skip


@requiere("gastos.ver")
def reporte_exportar(request):
    qs, _, periodo = consultas.del_reporte(request.user, request.GET)
    agrupar = _agrupar(request)
    metadatos = Metadatos(por=consultas.nombre_de(request.user), filtros=[("Periodo", periodo.etiqueta)])
    tabla = consultas.tabla_reporte(consultas.por(qs, agrupar), agrupar, periodo)
    return respuesta_excel(tabla, f"Gastos por {consultas.TITULOS[agrupar].lower()}", metadatos=metadatos)


@requiere("gastos.ver")
def detalle(request, pk):
    gasto = permisos.obtener(request.user, consultas.visibles(request.user), pk=pk)
    usuario = request.user
    puede_editar = permisos.puede(usuario, "gastos.editar")
    administra = permisos.puede(usuario, "gastos.administrar")
    caja = permisos.puede(usuario, "pagos.administrar")
    suyo = usuario.pk in (gasto.hecho_por_id, gasto.creado_por_id)
    salidas = TRANSICIONES[Estado(gasto.estado)]
    return render(request, "djangom/gastos/detalle.html", {
        "g": gasto, "comprobantes": consultas.comprobantes_de(gasto), "registros": historial(gasto)[:HISTORIAL_MAX],
        "formas_sat": FormaPago.choices,
        "puede_cambiar": puede_editar and suyo and gasto.editable,
        "puede_enviar": puede_editar and suyo and Estado.ENVIADO in salidas,
        "puede_corregir": puede_editar and suyo and Estado.BORRADOR in salidas,
        "puede_revisar": administra and not suyo and Estado.APROBADO in salidas,
        "puede_reembolsar": administra and caja and Estado.REEMBOLSADO in salidas and gasto.forma_pago == FormaPagoGasto.EMPLEADO,
        "puede_revertir_reembolso": administra and caja and gasto.pago_id is not None,
        "puede_cancelar": puede_editar and Estado.CANCELADO in salidas,
    })  # fmt: skip


@requiere("gastos.editar")
def nuevo(request):
    titulo, volver = "Nuevo gasto", reverse("djangom_gastos:lista")
    if request.method != "POST":
        return _form_pagina(request, GastoForm(usuario=request.user), titulo, volver)
    form = GastoForm(request.POST, request.FILES, usuario=request.user)
    return _guardar(request, form, "gastos.crear", lambda: form.datos(), "Se dio de alta el gasto.",
                    lambda g: g.get_absolute_url(), titulo, volver)  # fmt: skip


@requiere("gastos.editar")
def editar(request, pk):
    gasto = permisos.obtener(request.user, Gasto, pk=pk)
    titulo, volver = f"Editar {gasto.folio}", gasto.get_absolute_url()
    if request.method != "POST":
        inicial = {
            "categoria": gasto.categoria_id, "concepto": gasto.concepto, "proveedor": gasto.proveedor_id,
            "fecha": gasto.fecha, "moneda": gasto.moneda, "tipo_cambio": gasto.tipo_cambio, "importe": gasto.importe,
            "incluye_impuestos": gasto.incluye_impuestos, "forma_pago": gasto.forma_pago, "uuid": gasto.uuid,
            "notas": gasto.notas,
        }  # fmt: skip
        return _form_pagina(request, GastoForm(usuario=request.user, gasto=gasto, initial=inicial), titulo, volver)
    form = GastoForm(request.POST, request.FILES, usuario=request.user, gasto=gasto)
    return _guardar(request, form, "gastos.editar", lambda: {"id": pk, **form.datos()}, "Se guardó el gasto.",
                    lambda g: g.get_absolute_url(), titulo, volver)  # fmt: skip


@require_POST
@requiere("gastos.editar")
def enviar(request, pk):
    return _boton(request, pk, "gastos.enviar", {}, "Se envió a aprobación.")


@require_POST
@requiere("gastos.administrar")
def aprobar(request, pk):
    return _boton(request, pk, "gastos.aprobar", {"nota": request.POST.get("nota", "")}, "Se aprobó el gasto.")


@require_POST
@requiere("gastos.administrar")
def rechazar(request, pk):
    return _boton(request, pk, "gastos.rechazar", {"motivo": request.POST.get("motivo", "")}, "Se rechazó el gasto.")


@require_POST
@requiere("gastos.editar")
def corregir(request, pk):
    return _boton(request, pk, "gastos.corregir", {}, "Volvió a borrador.")


@require_POST
@requiere("gastos.administrar")
def reembolsar(request, pk):
    datos = {"referencia": request.POST.get("referencia", ""), "forma_pago": request.POST.get("forma_pago", "")}
    if request.POST.get("fecha"):
        datos["fecha"] = request.POST["fecha"]
    return _boton(request, pk, "gastos.reembolsar", datos, "Se registró el reembolso.")


@require_POST
@requiere("gastos.administrar")
def revertir_reembolso(request, pk):
    datos = {"motivo": request.POST.get("motivo", "")}
    return _boton(request, pk, "gastos.revertir_reembolso", datos, "Se revirtió el reembolso.")


@require_POST
@requiere("gastos.editar")
def cancelar(request, pk):
    return _boton(request, pk, "gastos.cancelar", {"motivo": request.POST.get("motivo", "")}, "Se canceló el gasto.")


@require_POST
@requiere("gastos.editar")
def comprobante_subir(request, pk):
    archivo = request.FILES.get("archivo")
    if archivo is None:
        permisos.obtener(request.user, Gasto, pk=pk)
        return responder(request, reverse("djangom_gastos:detalle", args=[pk]), "Elige un archivo.", ok=False)
    datos = {"archivo": {"nombre": archivo.name, "archivo": archivo}, "descripcion": request.POST.get("descripcion", "")}
    return _boton(request, pk, "gastos.comprobante_adjuntar", datos, "Se agregó el comprobante.")


@require_POST
@requiere("gastos.editar")
def comprobante_quitar(request, pk, adjunto):
    return _boton(request, pk, "gastos.comprobante_quitar", {"comprobante": adjunto}, "Se quitó el comprobante.")


@requiere("gastos.ver")
def comprobante(request, pk, adjunto):
    """El archivo, si el usuario ve el gasto: el alcance es el del gasto, sin pedir el módulo de adjuntos."""
    gasto = permisos.obtener(request.user, Gasto, pk=pk)
    encontrado = consultas.comprobantes_de(gasto).filter(pk=adjunto).first()
    if encontrado is None:
        raise Http404("Comprobante no encontrado")
    return servir(encontrado)


@requiere("gastos.administrar")
def categorias(request):
    return render(request, "djangom/gastos/categorias.html", {
        "categorias": consultas.categorias_de(request.user, activas=False),
    })  # fmt: skip


@requiere("gastos.administrar")
def categoria_nueva(request):
    titulo, volver = "Nueva categoría", reverse("djangom_gastos:categorias")
    if request.method != "POST":
        return _form_pagina(request, CategoriaForm(), titulo, volver)
    form = CategoriaForm(request.POST)
    return _guardar(request, form, "gastos.categoria_crear", lambda: form.datos(), "Se dio de alta la categoría.",
                    lambda c: volver, titulo, volver)  # fmt: skip


@requiere("gastos.administrar")
def categoria_editar(request, pk):
    categoria = permisos.obtener(request.user, CategoriaGasto, pk=pk)
    titulo, volver = f"Editar {categoria.nombre}", reverse("djangom_gastos:categorias")
    if request.method != "POST":
        inicial = {c: getattr(categoria, c) for c in ("nombre", "tope", "exige_comprobante", "activo", "orden")}
        return _form_pagina(request, CategoriaForm(initial=inicial), titulo, volver)
    form = CategoriaForm(request.POST)
    return _guardar(request, form, "gastos.categoria_editar", lambda: {"id": pk, **form.datos()},
                    "Se guardó la categoría.", lambda c: volver, titulo, volver)  # fmt: skip
