"""Órdenes de trabajo: listado, alta, detalle, edición de cabecera y PDF.

Permisos de «ordenes_trabajo» (nucleo.roles): ver para leer; «crear» abre y captura la OT nueva (Ventas incluida,
decisión de producto); «editar» corrige la cabecera, los equipos y el material. Las acciones POST viven en
vistas_ot_acciones y la vista de taller en vistas_ot_taller. Escrituras solo por operacion.servicios.
"""

from decimal import Decimal
from urllib.parse import urlencode

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from djangom import formato, permisos
from djangom.adjuntos.models import Adjunto
from djangom.auditoria import historial
from djangom.documentos.pdf import css as css_pdf
from djangom.documentos.pdf import emisor
from djangom.exportar import DependenciaFaltante, disposicion
from djangom.exportar.pdf import html_a_pdf
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, responder

from almacen import servicios as almacen
from comercial.models import Cotizacion
from finanzas.comun import solo_propias
from nucleo.alcance import ots_visibles, remisiona_ot
from nucleo.empresa import de_mis_empresas, empresa_por_defecto, filtrar_por_empresa
from nucleo.roles import bandera, puede_accion

from . import fichas, servicios
from .chips import FiltrosOT
from .forms_ot import (
    FILAS_MEDIDAS,
    CabeceraForm,
    EquipoForm,
    EquiposFormSet,
    FotoForm,
    MaterialForm,
    MotivoForm,
    NotaForm,
    operativos,
)
from .models import (
    OT_ABIERTAS,
    TIPOS_POR_PIEZA,
    EstadoFaltante,
    EstadoMaterial,
    EstadoOT,
    OrdenTrabajo,
    TipoFaltante,
    TipoOT,
)

MODULO = "ordenes_trabajo"
EO = EstadoOT
TONO_ESTADO = {EO.ABIERTA: "activo", EO.EN_PROCESO: "aviso", EO.ESPERANDO_MATERIAL: "aviso", EO.TERMINADA: "bien",
               EO.ENTREGADA: "bien", EO.CERRADA: "bien", EO.CANCELADA: "neutro"}  # fmt: skip
TONO_SEMAFORO = {"sin_material": "neutro", "verde": "bien", "ambar": "aviso", "rojo": "error"}
TONO_MATERIAL = {EstadoMaterial.PENDIENTE: "error", EstadoMaterial.APARTADO: "bien", EstadoMaterial.SURTIDO: "bien",
                 EstadoMaterial.REQUIERE_COMPRA: "aviso", EstadoMaterial.CANCELADO: "neutro"}  # fmt: skip
FILTRO_ESTADO = {"abiertas": "Abiertas (sin terminar)", **dict(EO.choices)}
CAMPOS_TALLER = (("bomba", "Bomba"), ("motor", "Motor"), ("sello", "Sello"), ("cople", "Cople"),
                 ("recorte", "Recorte"), ("base", "Base"), ("guarda", "Guarda"), ("color_pintura", "Pintura"),
                 ("adicionales", "Adicionales"), ("solera_calzas", "Solera o calzas"))  # fmt: skip
CAMPOS_BUSQUEDA = ["folio", "cliente__nombre", "oc_cliente", "referencia", "descripcion"]
# Lo que busca quien no ve clientes (Taller, Almacén): nada que delate al cliente final.
CAMPOS_BUSQUEDA_SIN_CLIENTE = ["folio", "referencia", "descripcion"]


def ve_cliente(usuario) -> bool:
    """El nombre del cliente y su orden de compra en la OT: solo quien ve el catálogo de clientes. Los demás ven la
    referencia de la orden (o su folio) y al vendedor."""
    return permisos.puede(usuario, "clientes.ver")
FILAS_FALTANTE = range(4)  # líneas del diálogo «Falta material»; las vacías no se guardan


def url_o_vacio(nombre: str, *args, consulta: str = "") -> str:
    """La URL de otra pantalla, o "" si aún no existe en este árbol (la hace otra área)."""
    try:
        return reverse(nombre, args=args) + (f"?{consulta}" if consulta else "")
    except NoReverseMatch:
        return ""


def url_detalle(ot) -> str:
    return reverse("operacion:ot_detalle", args=[ot.pk])


def puede(usuario, accion: str) -> bool:
    return puede_accion(usuario, MODULO, accion)


def decorar(ot, hoy=None):
    """Lo que pintan listado, detalle y taller: tonos, semáforo y retraso del compromiso."""
    hoy = hoy or timezone.localdate()
    ot.tono = TONO_ESTADO.get(ot.estado, "neutro")
    ot.sem_clave, ot.sem_texto = ot.semaforo()
    ot.sem_tono = TONO_SEMAFORO[ot.sem_clave]
    ot.abierta = ot.estado in OT_ABIERTAS
    ot.atrasada = bool(ot.fecha_compromiso and ot.fecha_compromiso < hoy and ot.estado in OT_ABIERTAS)
    ot.para_hoy = bool(ot.fecha_compromiso and ot.fecha_compromiso <= hoy and ot.estado in OT_ABIERTAS)
    return ot


CAMPOS_PIEZA_FICHA = (("pieza", "Pieza o trabajo"), ("material", "Material"), ("plano_medidas", "Plano o medidas"))


def ficha(equipo, por_pieza: bool = False):
    """Datos que pintan detalle y taller: los de la pieza en una OT por pieza; los del equipo y sus medidas si no."""
    if por_pieza:
        equipo.datos = [(t, getattr(equipo, c)) for c, t in CAMPOS_PIEZA_FICHA if getattr(equipo, c)]
        equipo.medidas = []
        return equipo
    equipo.datos = [(t, getattr(equipo, c)) for c, t in CAMPOS_TALLER if getattr(equipo, c)]
    filas = []
    for titulo, prefijo, ultimo in FILAS_MEDIDAS:
        valores = [getattr(equipo, f"{prefijo}_{m}") for m in ("largo", "ancho", "alto", ultimo)]
        valores = [formato.cantidad(v) if isinstance(v, Decimal) else (v or "") for v in valores]
        if any(valores):
            filas.append((titulo, valores))
    equipo.medidas = filas
    return equipo


def consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def filtrar(request, g=None):
    """(consulta, filtros, periodo, aviso) de la lista; `g` es la consulta (request.GET o la de una vista guardada)."""
    g = request.GET if g is None else g
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in FILTRO_ESTADO else "",
        "tipo": g.get("tipo") if g.get("tipo") in TipoOT.values else "",
        "asignado": g.get("asignado") if g.get("asignado") in ("sin", "yo") else id_entero(g.get("asignado") or ""),
        "cliente": id_entero(g.get("cliente") or "") if ve_cliente(request.user) else None,
        "faltante": "1" if g.get("faltante") == "1" else "",
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = ots_visibles(request.user, filtrar_por_empresa(OrdenTrabajo.objects.all(), request))
    qs = qs.select_related("cliente", "razon_social", "asignado_a", "vendedor").prefetch_related("materiales")
    if f["estado"] == "abiertas":
        qs = qs.filter(estado__in=OT_ABIERTAS)
    elif f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["tipo"]:
        qs = qs.filter(tipo=f["tipo"])
    if f["asignado"] == "sin":
        qs = qs.filter(asignado_a__isnull=True)
    elif f["asignado"] == "yo":
        qs = qs.filter(asignado_a_id=request.user.pk)
    elif f["asignado"]:
        qs = qs.filter(asignado_a_id=f["asignado"])
    if f["cliente"]:
        qs = qs.filter(cliente_id=f["cliente"])
    if f["faltante"]:
        qs = qs.filter(faltantes__estado=EstadoFaltante.PENDIENTE).distinct()
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA if ve_cliente(request.user) else CAMPOS_BUSQUEDA_SIN_CLIENTE)
    return qs.order_by("-fecha", "-folio"), f, periodo, aviso


@requiere(f"{MODULO}.ver")
def listado(request):
    # El taller entra por su tablero; el listado sigue a un clic («?lista=1»).
    if bandera(request.user, "ejecutar_ot") and not puede(request.user, "crear") and not request.GET:
        return redirect("operacion:ot_taller")
    qs, filtros, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, 50)
    hoy = timezone.localdate()
    for ot in pagina.object_list:
        decorar(ot, hoy)
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "operacion/ot/listado.html", {
        "pagina": pagina, "ordenes": pagina.object_list, "filtros": filtros, "estados": FILTRO_ESTADO,
        "tipos": TipoOT.choices, "asignables": operativos(), "periodo": periodo, "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}),
        "hay_filtros": any(filtros.values()) or periodo is not None,
        "puede_crear": puede(request.user, "crear"), "form_chips": FiltrosOT(request.GET),
        "ve_cliente": ve_cliente(request.user),
    })  # fmt: skip


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: el mismo alcance que el listado (empresa activa y filtros)."""
    return filtrar(request, consulta)[0].count()


def _equipos_data(post, agregar: bool):
    datos = post.copy()
    if agregar:
        total = id_entero(datos.get("equipos-TOTAL_FORMS") or "") or 1
        datos["equipos-TOTAL_FORMS"] = str(min(total + 1, 30))
    return datos


@requiere(f"{MODULO}.ver")
def nueva(request):
    if not puede(request.user, "crear"):
        return permisos.sin_permiso(request, modulo=MODULO)
    cotizacion = None
    cot_pk = id_entero(request.GET.get("cotizacion") or request.POST.get("cotizacion") or "")
    if cot_pk:
        cotizacion = Cotizacion.objects.select_related("venta").filter(pk=cot_pk).first()
    inicial = {"razon_social": empresa_por_defecto(request), "fecha": timezone.localdate()}
    if cotizacion is not None:
        inicial["razon_social"] = cotizacion.razon_social
        inicial["cliente"] = getattr(cotizacion.venta, "cliente_id", None)
    elif id_entero(request.GET.get("cliente") or ""):
        inicial["cliente"] = id_entero(request.GET["cliente"])
    if request.method == "POST":
        agregar = "agregar_equipo" in request.POST
        form = CabeceraForm(request.POST, initial=inicial)
        equipos = EquiposFormSet(_equipos_data(request.POST, agregar), prefix="equipos")
        if not agregar and form.is_valid() and equipos.is_valid():
            datos = form.datos()
            if cotizacion is not None:
                datos["cotizacion"] = cotizacion
            lista = [e.cleaned_data for e in equipos if e.cleaned_data and not e.cleaned_data.get("DELETE")]
            try:
                ot = servicios.crear_ot(request.user, razon_social=form.cleaned_data["razon_social"], datos=datos,
                                        equipos=lista or None)  # fmt: skip
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return responder(request, url_detalle(ot), f"Se creó la orden {ot.folio}.")
    else:
        form = CabeceraForm(initial=inicial)
        equipos = EquiposFormSet(prefix="equipos")
    return render(request, "operacion/ot/nueva.html", {
        "form": form, "equipos": equipos, "cotizacion": cotizacion, "url_cotizacion": _url_cot(request.user, cotizacion),
        "por_pieza": form["tipo"].value() in TIPOS_POR_PIEZA, "tipos_por_pieza": " ".join(t.value for t in TIPOS_POR_PIEZA),
    })


def _url_cot(usuario, cotizacion) -> str:
    """Sin enlace si esa cotización le daría «No tienes permiso» o, a Ventas con una OT ajena, «No la encontramos»."""
    if cotizacion is None or not puede_accion(usuario, "cotizaciones", "ver"):
        return ""
    if solo_propias(usuario, "cotizaciones") and cotizacion.venta.vendedor_id != usuario.pk:
        return ""
    return url_o_vacio("comercial:cotizacion_detalle", cotizacion.pk)


def obtener(pk, usuario) -> OrdenTrabajo:
    """La orden por su id, solo si es de una empresa de la cuenta (con «Todas» no filtra) y, para Ventas, suya."""
    qs = OrdenTrabajo.objects.select_related("cliente", "razon_social", "asignado_a", "vendedor", "cotizacion",
                                             "cancelada_por", "cerrada_por")  # fmt: skip
    return get_object_or_404(ots_visibles(usuario, de_mis_empresas(qs, usuario)), pk=pk)


def acciones_de(usuario, ot) -> dict:
    """Qué botones van según estado y permiso. Las vistas POST vuelven a preguntar lo mismo."""
    editar = puede(usuario, "editar")
    ejecutar = editar and bandera(usuario, "ejecutar_ot")
    cerrar = editar and bandera(usuario, "cerrar_ot")
    hecha = ot.estado in (EO.TERMINADA, EO.ENTREGADA, EO.CERRADA)
    return {
        "editar": editar and not ot.bloqueada,
        "iniciar": ejecutar and ot.puede_pasar_a(EO.EN_PROCESO) and ot.estado == EO.ABIERTA,
        "reanudar": ejecutar and ot.estado == EO.ESPERANDO_MATERIAL,
        "esperar": ejecutar and ot.estado in (EO.ABIERTA, EO.EN_PROCESO),
        # «Falta material» abre el diálogo de qué falta; sigue disponible esperando material, para sumar faltantes.
        "faltante": ejecutar and ot.estado in OT_ABIERTAS,
        # Compras (sin editar la OT) convierte el faltante en solicitud; el vendedor de la OT lo puede dar por atendido.
        "comprar_faltante": not ot.bloqueada and bandera(usuario, "solicitar_compra")
        and (editar or puede_accion(usuario, "ordenes_compra", "editar")),
        "atender_faltante": not ot.bloqueada and (editar or bandera(usuario, "autorizar_compra")
                                                  or (ot.vendedor_id is not None and ot.vendedor_id == usuario.pk)),
        "terminar": cerrar and ot.puede_pasar_a(EO.TERMINADA),
        "entregar": cerrar and ot.puede_pasar_a(EO.ENTREGADA),
        "cerrar": cerrar and ot.puede_pasar_a(EO.CERRADA),
        "cancelar": editar and bandera(usuario, "es_admin") and ot.puede_pasar_a(EO.CANCELADA),
        "bitacora": (editar or bandera(usuario, "ejecutar_ot")) and ot.estado != EO.CANCELADA,
        "material": editar and not ot.bloqueada,
        "surtir": puede_accion(usuario, "inventario", "editar") and not ot.bloqueada,
        "comprar": editar and bandera(usuario, "solicitar_compra") and not ot.bloqueada,
        "acta": hecha and not ot.por_pieza and puede_accion(usuario, "equipos", "crear"),
        "remisionar": ot.estado in (EO.TERMINADA, EO.ENTREGADA) and puede_accion(usuario, "remisiones", "crear")
        and remisiona_ot(usuario, ot),
    }


def fotos_de(ot):
    ct = ContentType.objects.get_for_model(OrdenTrabajo)
    return (Adjunto.objects.filter(content_type=ct, object_id=str(ot.pk), archivado=False)
            .select_related("subido_por").order_by("-pk"))


@requiere(f"{MODULO}.ver")
def detalle(request, pk):
    ot = decorar(obtener(pk, request.user))
    acciones = acciones_de(request.user, ot)
    equipos = [ficha(e, ot.por_pieza) for e in ot.equipos.prefetch_related("actas")]
    ve_actas = puede_accion(request.user, "equipos", "ver")
    for e in equipos:
        e.form = EquipoForm(instance=e, prefix=f"eq{e.pk}", por_pieza=ot.por_pieza) if acciones["editar"] else None
    materiales = list(ot.materiales.select_related("producto", "equipo").prefetch_related("partidas_solicitud"))
    for m in materiales:
        m.tono = TONO_MATERIAL.get(m.estado, "neutro")
        m.disponible = almacen.disponible(m.producto, ot.razon_social) if m.producto_id else None
        m.alcanza = m.disponible is not None and m.disponible >= m.cantidad
        m.con_solicitud = bool(m.partidas_solicitud.all())
    remision = url_o_vacio("operacion:remision_nueva", consulta=f"ot={ot.pk}") if acciones["remisionar"] else ""
    fotos = list(fotos_de(ot))
    url_cliente = url_o_vacio("catalogos:cliente_detalle", ot.cliente_id) if puede_accion(request.user, "clientes", "ver") else ""
    url_cot = _url_cot(request.user, ot.cotizacion)
    ficha_registro = fichas.ficha_ot(
        request.user, ot, registros=historial(ot)[:100], fotos=fotos, url_cliente=url_cliente, url_cotizacion=url_cot,
        ve_cliente=ve_cliente(request.user),
        url_foto=lambda f: reverse("operacion:ot_foto_ver", args=[ot.pk, f.pk]),
    )  # fmt: skip
    return render(request, "operacion/ot/detalle.html", {
        "ot": ot, "equipos": equipos, "materiales": materiales, "acciones": acciones, "ve_actas": ve_actas,
        # Quien ve clientes tiene los dos PDF; a quien no (Taller), el único ya sale sin cliente.
        "pdf_taller": ve_cliente(request.user), "ve_cliente": ve_cliente(request.user),
        "form_material": MaterialForm(ot=ot), "form_equipo": EquipoForm(prefix="eqnuevo", por_pieza=ot.por_pieza), "form_nota": NotaForm(), "form_foto": FotoForm(),
        "form_cancelar": MotivoForm(), "fotos": fotos, "url_cotizacion": url_cot, "url_cliente": url_cliente,
        "url_remision": remision, "miga": ot.folio, "siguiente": siguiente_ot(acciones, remision), **ficha_registro,
        "faltante": any(m.estado == EstadoMaterial.PENDIENTE and not m.con_solicitud for m in materiales),
        "faltantes": ot.faltantes.select_related("reportado_por", "atendido_por", "solicitud").prefetch_related("partidas"),
        "tipos_faltante": TipoFaltante.choices, "filas_faltante": FILAS_FALTANTE,
    })  # fmt: skip


def siguiente_ot(acciones: dict, url_remision: str) -> str:
    """La acción siguiente de la OT, la única que va como primaria: empezar, seguir, terminar, entregar, remisionar o
    cerrar, en ese orden; "" si al usuario no le toca ninguna."""
    orden = ("iniciar", "reanudar", "terminar", "entregar", "remisionar", "cerrar")
    return fichas.siguiente_unica({**acciones, "remisionar": bool(url_remision)}, orden)


@requiere(f"{MODULO}.ver")
def editar(request, pk):
    ot = obtener(pk, request.user)
    if not acciones_de(request.user, ot)["editar"]:
        return permisos.sin_permiso(request, modulo=MODULO)
    form = CabeceraForm(request.POST or None, instance=ot, nueva=False)
    if request.method == "POST" and form.is_valid():
        datos = {c: form.cleaned_data[c] for c in form.fields}
        try:
            servicios.editar_ot(OrdenTrabajo.objects.get(pk=ot.pk), request.user, datos)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return responder(request, url_detalle(ot), f"Se guardó la orden {ot.folio}.")
    return render(request, "operacion/ot/editar.html", {"form": form, "ot": ot})


def pdf_sin_cliente(request) -> bool:
    return bool(request.GET.get("taller")) or not permisos.puede(request.user, "clientes.ver")


@requiere(f"{MODULO}.ver")
def pdf(request, pk):
    """El PDF en el navegador (?descargar=1 lo baja; ?html=1 da el HTML, para revisarlo sin WeasyPrint).

    La hoja que va al taller no lleva al cliente ni su orden de compra (pedido de COEBSA, 2026-11-06): con ?taller=1
    sale sin ellos para quien sea, y a quien no ve el catálogo de clientes (Taller) siempre le sale así."""
    ot = obtener(pk, request.user)
    contexto = {
        "sin_cliente": pdf_sin_cliente(request),
        "ot": decorar(ot), "equipos": list(ot.equipos.all()), "emisor": emisor(documento=ot), "css": css_pdf(),
        "materiales": ot.materiales.exclude(estado=EstadoMaterial.CANCELADO).select_related("producto", "equipo"),
    }  # fmt: skip
    html = render(request, "operacion/ot/pdf.html", contexto).content.decode()
    if request.GET.get("html"):
        return HttpResponse(html)
    try:
        contenido = html_a_pdf(html)
    except DependenciaFaltante as error:
        return responder(request, url_detalle(ot), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    nombre = f"{ot.folio} taller.pdf" if contexto["sin_cliente"] else f"{ot.folio}.pdf"
    respuesta["Content-Disposition"] = disposicion(nombre, adjunto=bool(request.GET.get("descargar")))
    return respuesta
