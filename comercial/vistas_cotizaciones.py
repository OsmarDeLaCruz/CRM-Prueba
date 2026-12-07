"""Cotizaciones: listado (filtros, exportar), detalle y PDF.

Leer pide «cotizaciones.ver»; Ventas solo ve las suyas (vendedor de la venta) y lo ajeno responde 404. Los montos
vienen guardados de djangom.ventas (djangom.impuestos); aquí no se suma nada. El editor vive en
vistas_cotizaciones_editor y las acciones de estado, conversión, versión y copia en vistas_cotizaciones_acciones.
"""

from datetime import date
from urllib.parse import urlencode

from django import forms
from django.contrib.auth import get_user_model
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe
from djangom import formato, permisos
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from djangom.documentos.forms import nombre_de_usuario
from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import css, desglose, emisor
from djangom.exportar import Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, html_a_pdf, respuesta_excel
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ventas import servicios as ventas
from djangom.web.vistas import id_entero, paginar, responder

from nucleo.empresa import de_mis_empresas, filtrar_por_empresa
from nucleo.models import Familia, RazonSocial
from nucleo.montos import equivalente_mxn
from nucleo.roles import puede_accion, solo_lo_propio

from . import duplicadas, ficha_tecnica, servicios
from .forms_cotizaciones import EstadoForm
from .models import MONEDAS, POR_CONVERTIR, Cotizacion, EstadoCotizacion, sin_autoguardadas_ajenas

E = EstadoCotizacion
POR_PAGINA = 25
CAMPOS_BUSQUEDA = ["folio", "venta__cliente__nombre", "venta__cliente__nombre_comercial", "venta__cliente__rfc",
                   "venta__partidas__codigo", "venta__partidas__descripcion"]  # fmt: skip
TONOS = {E.BORRADOR: "neutro", E.ENVIADA: "activo", E.EN_SEGUIMIENTO: "activo", E.ACEPTADA: "bien",
         E.PERDIDA: "error", E.RECHAZADA: "error", E.VENCIDA: "aviso", E.CANCELADA: "neutro",
         E.REEMPLAZADA: "neutro"}  # fmt: skip
# Los que se cambian con un clic desde el listado; los demás piden motivo o diálogo (detalle).
# Las que aún cambian de estado desde el listado; aceptada, perdida y demás se manejan en el detalle.
ABIERTAS = (E.BORRADOR, E.ENVIADA, E.EN_SEGUIMIENTO, E.VENCIDA)
RAPIDOS = (E.ENVIADA, E.BORRADOR, E.EN_SEGUIMIENTO, E.VENCIDA)
TEXTO_ACCION = {E.ENVIADA: "Marcar como enviada", E.BORRADOR: "Regresar a borrador",
                E.EN_SEGUIMIENTO: "Pasar a seguimiento", E.VENCIDA: "Marcar como vencida",
                E.PERDIDA: "Marcar como perdida", E.RECHAZADA: "Marcar como rechazada",
                E.CANCELADA: "Cancelar cotización"}  # fmt: skip


def url_o_vacio(nombre: str, *args) -> str:
    """La URL de otra área si ya existe en este proyecto; vacío si no (su pantalla aún no está)."""
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


def solo_propias(usuario) -> bool:
    if usuario.is_superuser:
        return False
    rol = permisos.rol_de(usuario)
    return rol is not None and any(solo_lo_propio(r.clave, "cotizaciones") for r in rol.partes)


def visibles(usuario):
    """Las cotizaciones que `usuario` puede ver: las de sus empresas y, de las que el autoguardado dejó sin «Guardar
    cotización», solo las suyas (para los demás todavía no existen)."""
    qs = de_mis_empresas(
        Cotizacion.objects.select_related("venta", "venta__cliente", "venta__vendedor", "razon_social"), usuario)
    qs = sin_autoguardadas_ajenas(qs, usuario)
    return qs.filter(venta__vendedor=usuario) if solo_propias(usuario) else qs


def obtener(request, pk) -> Cotizacion:
    cot = visibles(request.user).filter(pk=pk).first()
    if cot is None:
        raise Http404("No existe esa cotización.")
    return cot


def puede_cotizar(usuario) -> bool:
    return puede_accion(usuario, "cotizaciones", "crear")


def url_detalle(cot) -> str:
    return reverse("comercial:cotizacion_detalle", args=[cot.pk])


def vigencia(cot, hoy: date | None = None) -> dict:
    """{"texto", "tono"}: «Vencida» o «Vence en N días» si quedan 3 o menos y sigue viva; si no, la fecha."""
    fin = cot.venta.vigencia
    if fin is None:
        return {"texto": "", "tono": "", "fecha": None}
    dias = (fin - (hoy or timezone.localdate())).days
    if cot.estado in (E.BORRADOR, E.ENVIADA, E.EN_SEGUIMIENTO, E.VENCIDA):
        if dias < 0:
            return {"texto": "Vencida", "tono": "error", "fecha": fin}
        if dias <= 3:
            texto = "Vence hoy" if dias == 0 else ("Vence mañana" if dias == 1 else f"Vence en {dias} días")
            return {"texto": texto, "tono": "aviso", "fecha": fin}
    return {"texto": "", "tono": "", "fecha": fin}


def _consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def filtrar(request, g=None):
    """(queryset, filtros, periodo, aviso, propias) de la consulta `g` (request.GET si no se da) con el alcance del
    usuario: la usan el listado, el exportar y el contador de las vistas guardadas."""
    g = request.GET if g is None else g
    propias = solo_propias(request.user)
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in E.values else "",
        "vendedor": None if propias else id_entero(g.get("vendedor") or ""),
        "razon": id_entero(g.get("razon") or ""),
        "moneda": g.get("moneda") if g.get("moneda") in dict(MONEDAS) else "",
        "cliente": id_entero(g.get("cliente") or ""),
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = filtrar_por_empresa(visibles(request.user), request)
    if f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["vendedor"]:
        qs = qs.filter(venta__vendedor_id=f["vendedor"])
    if f["razon"]:
        qs = qs.filter(razon_social_id=f["razon"])
    if f["moneda"]:
        qs = qs.filter(venta__moneda=f["moneda"])
    if f["cliente"]:
        qs = qs.filter(venta__cliente_id=f["cliente"])
    if periodo is not None:
        qs = qs.filter(venta__fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA).distinct()
    return qs.order_by("-venta__fecha", "-pk"), f, periodo, aviso, propias


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


def _vendedores():
    return [(str(u.pk), u.get_full_name() or u.get_username())
            for u in get_user_model().objects.filter(pk__in=Cotizacion.objects.values("venta__vendedor"))]  # fmt: skip


def _razones():
    return [(str(r.pk), r.nombre_corto) for r in RazonSocial.objects.all()]


class FiltrosCotizaciones(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    q = forms.CharField(label="Buscar", required=False)
    estado = forms.ChoiceField(label="Estado", choices=E.choices, required=False)
    vendedor = forms.ChoiceField(label="Vendedor", choices=_vendedores, required=False)
    razon = forms.ChoiceField(label="Razón social", choices=_razones, required=False)
    moneda = forms.ChoiceField(label="Moneda", choices=MONEDAS, required=False)
    cliente = forms.ModelChoiceField(label="Cliente", queryset=Contacto.objects.all(), required=False)

    def __init__(self, datos, *, propias: bool):
        super().__init__(datos)
        if propias:
            del self.fields["vendedor"]


@require_safe
@requiere("cotizaciones.ver")
def listado(request):
    qs, filtros, periodo, aviso, propias = filtrar(request)
    pagina = paginar(request, qs, POR_PAGINA)
    hoy = timezone.localdate()
    filas = []
    for cot in pagina.object_list:
        rapidos = [(d, TEXTO_ACCION[d]) for d in RAPIDOS if cot.puede_pasar_a(d)]
        filas.append({"cot": cot, "tono": TONOS.get(cot.estado, "neutro"), "vigencia": vigencia(cot, hoy),
                      "rapidos": rapidos, "abierta": cot.estado in ABIERTAS,
                      "mxn": equivalente_mxn(cot.venta.total, cot.venta.moneda)})  # fmt: skip
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    vendedores = get_user_model().objects.filter(pk__in=Cotizacion.objects.values("venta__vendedor"))
    contexto = {
        "pagina": pagina, "filas": filas, "filtros": filtros, "periodo": periodo, "aviso_periodo": aviso,
        "estados": E.choices, "monedas": MONEDAS, "razones": RazonSocial.objects.activas(),
        "vendedores": [] if propias else vendedores.order_by("first_name", "username"),
        "sin_periodo": sin_periodo,
        "duplicadas_por_revisar": duplicadas.pendientes(request.user).count() if duplicadas.puede_revisar(request.user) else None,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _consulta_sin(request, {"pagina"}),
        "hay_filtros": any(v for k, v in filtros.items()) or periodo is not None,
        "con_etiquetas": any(f["cot"].etiquetas for f in filas),
        "puede_cotizar": puede_cotizar(request.user),
        "aqui": request.get_full_path(),
        "form_filtros": FiltrosCotizaciones(request.GET, propias=propias),
    }  # fmt: skip
    return render(request, "comercial/cotizaciones/listado.html", contexto)


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("cotizaciones.ver")
def exportar(request):
    """Excel de la consulta; por POST, solo las elegidas («ids») dentro de esa misma consulta y alcance."""
    qs, filtros, periodo, _, _ = filtrar(request)
    if request.method == "POST":
        qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
    columnas = [
        Columna("folio", "Folio"), Columna("version", "Versión", "entero"), Columna("fecha", "Fecha", "fecha"),
        Columna("cliente", "Cliente", ancho=32), Columna("vendedor", "Vendedor", ancho=20),
        Columna("razon", "Razón social"), Columna("moneda", "Moneda"), Columna("subtotal", "Subtotal", "dinero"),
        Columna("tasa_iva", "Tasa IVA"), Columna("iva", "IVA", "dinero"), Columna("total", "Total", "dinero"),
        Columna("estado", "Estado"),
        Columna("vence", "Vence", "fecha"), Columna("etiquetas", "Etiquetas"),
    ]  # fmt: skip
    filas = [
        {
            "folio": c.folio, "version": c.version, "fecha": c.venta.fecha, "cliente": c.venta.cliente.nombre,
            "vendedor": nombre_de_usuario(c.venta.vendedor) if c.venta.vendedor else "",
            "razon": c.razon_social.nombre_corto, "moneda": c.venta.moneda, "subtotal": c.venta.subtotal - c.venta.descuento,
            "tasa_iva": f"{c.tasa_iva.normalize():f} %" if c.aplica_iva else "Sin IVA",
            "iva": c.venta.traslados, "total": c.venta.total, "estado": c.get_estado_display(),
            "vence": c.venta.vigencia, "etiquetas": ", ".join(c.etiquetas),
        }
        for c in qs[:5000]
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", dict(E.choices).get(filtros["estado"], "")),
                ("Moneda", filtros["moneda"])]  # fmt: skip
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Cotizaciones", columnas, filas, periodo=periodo), "Cotizaciones", metadatos=metadatos)


def partidas_de(cot) -> list:
    partidas = list(cot.venta.partidas.select_related("producto", "coebsa", "producto__ficha")
                    .prefetch_related("componentes__producto"))  # fmt: skip
    for p in partidas:
        p.ext = getattr(p, "coebsa", None)
        p.piezas = list(p.componentes.all())
    return partidas


def documentos_derivados(cot) -> list[dict]:
    """Remisiones, OT, apartados y solicitudes de compra que nacieron de la cotización, con su enlace si existe."""
    lista = []
    for r in cot.remisiones.all():
        lista.append({"tipo": "Remisión", "folio": r.folio, "estado": r.get_estado_display(),
                      "url": url_o_vacio("operacion:remision_detalle", r.pk)})  # fmt: skip
    for ot in cot.ordenes_trabajo.all():
        lista.append({"tipo": "Orden de trabajo", "folio": ot.folio, "estado": ot.get_estado_display(),
                      "url": url_o_vacio("operacion:ot_detalle", ot.pk)})  # fmt: skip
    for s in cot.solicitudes_compra.all():
        lista.append({"tipo": "Solicitud de compra", "folio": s.folio, "estado": s.get_estado_display(),
                      "url": url_o_vacio("compras:solicitud_detalle", s.pk)})  # fmt: skip
    for a in cot.apartados.select_related("producto"):
        lista.append({"tipo": "Apartado", "folio": f"{a.producto.codigo} × {a.cantidad.normalize():f}",
                      "estado": a.get_estado_display(), "url": url_o_vacio("almacen:producto_kardex", a.producto_id)})  # fmt: skip
    return lista


def acciones_de(cot, usuario) -> dict:
    cotiza = puede_cotizar(usuario)
    destinos = [(d, TEXTO_ACCION[d]) for d in TEXTO_ACCION if cotiza and cot.puede_pasar_a(d)]
    return {
        "editar": cotiza and cot.editable and puede_accion(usuario, "cotizaciones", "editar"),
        "destinos": destinos,
        "convertir": cotiza and cot.estado in POR_CONVERTIR and not cot.convertida_en,
        "version": cotiza and cot.puede_pasar_a(E.REEMPLAZADA),
        "duplicar": cotiza,
        "remision": cot.estado == E.ACEPTADA and puede_accion(usuario, "remisiones", "crear"),
    }


@never_cache
@require_safe
@requiere("cotizaciones.ver")
def detalle(request, pk):
    from almacen import servicios as almacen

    cot = obtener(request, pk)
    venta = cot.venta
    partidas = partidas_de(cot)
    acciones = acciones_de(cot, request.user)
    ver_costos = puede_accion(request.user, "costos", "ver")
    costo = margen = None
    if ver_costos:
        from nucleo.montos import margen as margen_de

        costo = servicios.costo_estimado(cot)
        margen = margen_de(venta.subtotal - venta.descuento, costo) if costo is not None else None
    familias = Familia.nombres()
    for p in partidas:
        fotos = fotos_de(p)
        p.foto_url = fotos[0].url if fotos else ""
        p.familia = familias.get(p.ext.familia, p.ext.familia) if p.ext and p.ext.familia else ""
    if acciones["convertir"]:
        for p in partidas:
            p.sugerida = servicios.accion_sugerida(p, cot.razon_social)
            p.disponible = almacen.disponible(p.producto, cot.razon_social) if p.producto_id else None
    contexto = {
        "cot": cot, "venta": venta, "partidas": partidas, "tono": TONOS.get(cot.estado, "neutro"),
        "vigencia": vigencia(cot),
        "desglose": desglose(ventas.calculo(partidas, venta.moneda)),
        "con_letra": importe_con_letra(venta.total, venta.moneda),
        "derivados": documentos_derivados(cot), "acciones": acciones,
        "a_cancelar": servicios.derivados(cot) if acciones["version"] else None,
        "oportunidad": cot.oportunidad if puede_accion(request.user, "crm", "ver") else None,
        "registros": list(historial(cot)[:100]), "ver_costos": ver_costos, "costo": costo, "margen": margen,
        "form_estado": EstadoForm(), "motivos": EstadoForm.base_fields["motivo_lista"].queryset,
        "sin_logo": not cot.razon_social.logo,
        "puede_pedir_levantamiento": puede_accion(request.user, "levantamientos", "crear"),
        "url_levantamiento": url_o_vacio("comercial:levantamiento_detalle", cot.levantamiento_id) if cot.levantamiento_id else "",
        "url_cliente": url_o_vacio("catalogos:cliente_detalle", venta.cliente_id),
        "url_remision": url_o_vacio("operacion:remision_nueva") if acciones["remision"] else "",
        "siguiente_version": Cotizacion.objects.filter(padre=cot).only("pk", "folio").first(),
        "alerta_duplicada": _alerta_duplicada(request, cot),
        # Interno: con permiso de costos se ve cuánto falta; la cotización no se detiene por esto.
        "bajo_costo": servicios.partidas_bajo_costo(cot) if ver_costos else [],
        "sin_precio": [n for n, p in enumerate(partidas, start=1) if not p.precio_unitario],
    }  # fmt: skip
    contexto.update(_ficha(request, cot, contexto))
    if acciones["convertir"]:
        from .forms_cotizaciones import ConvertirForm

        contexto["form_convertir"] = ConvertirForm(partidas=partidas, initial={"oc_cliente": cot.oc_cliente})
    return render(request, "comercial/cotizaciones/detalle.html", contexto)


def _alerta_duplicada(request, cot):
    """La alerta por revisar de esta cotización, solo para quien revisa (Dirección y Administración)."""
    if not duplicadas.puede_revisar(request.user):
        return None
    alerta = duplicadas.pendientes(request.user).filter(cotizacion=cot).select_related("parecida").first()
    return duplicadas.marcar_visibles([alerta], request.user)[0] if alerta else None


def siguiente_accion(cot, acciones: dict) -> str:
    """La acción que avanza la cotización, la única con el botón primario: enviarla, convertirla o remisionarla."""
    if acciones["convertir"]:
        return "convertir"
    if cot.estado == E.BORRADOR and any(d == E.ENVIADA for d, _ in acciones["destinos"]):
        return "enviar"
    if acciones["remision"]:
        return "remision"
    return ""


def _ficha(request, cot, contexto) -> dict:
    """Cabecera, etapas, línea de tiempo y relacionados (djangom.ui.registro) con lo que el detalle ya trajo, más dos
    consultas de relacionados: las otras cotizaciones del cliente (mismo alcance que el listado) y la oportunidad."""
    from djangom.ui.registro import Cabecera, Relacionado, eventos_de_historial

    from . import crm, fichas

    venta = cot.venta
    registros = contexto["registros"]
    acciones = contexto["acciones"]
    subtitulo = [cot.razon_social.nombre_corto]
    if cot.version > 1:
        subtitulo.append(f"Versión {cot.version}")
    if cot.atencion_a:
        subtitulo.append(f"Atención a {cot.atencion_a}")
    cab = Cabecera(
        titulo=f"Cotización {cot.folio}", subtitulo=" · ".join(subtitulo), estado=cot.get_estado_display(),
        estado_tono=fichas.tono(contexto["tono"]), icono=fichas.svg("file"),
        claves=fichas.claves_cotizacion(cot, contexto["vigencia"], contexto["url_cliente"]),
        etapas=fichas.etapas_de_cotizacion(cot),
    )  # fmt: skip
    eventos = eventos_de_historial(registros, {k: fichas.tono(v) for k, v in TONOS.items()})
    eventos += fichas.eventos_de_pasos(cot, registros)
    relacionados = []
    if contexto["derivados"]:
        filas = [(d["folio"], d["url"] or None, "neutro", d["estado"], d["tipo"]) for d in contexto["derivados"]]
        relacionados.append(Relacionado("Documentos derivados", filas, icono=fichas.svg("documento"), limite=8))
    if cot.levantamiento_id:
        lev = cot.levantamiento
        relacionados.append(Relacionado("Levantamiento", [(lev.folio, contexto["url_levantamiento"] or None, "neutro",
                                                           lev.get_estado_display(), lev.aplicacion or None)],
                                        icono=fichas.svg("visita")))  # fmt: skip
    if permisos.puede(request.user, "crm.ver"):
        oportunidades = list(crm.base(request).filter(documento_tipo=crm.tipo_venta(), documento_id=str(venta.pk))[:5])
        if oportunidades:
            filas = [(o.titulo, url_o_vacio("comercial:oportunidad_detalle", o.pk) or None, "neutro", o.etapa.nombre,
                      None) for o in oportunidades]  # fmt: skip
            relacionados.append(Relacionado("Oportunidad", filas, icono=fichas.svg("embudo")))
    otras = filtrar_por_empresa(visibles(request.user), request).filter(venta__cliente_id=venta.cliente_id)
    otras = otras.exclude(pk=cot.pk).order_by("-venta__fecha", "-pk")
    cuenta = otras.count()
    filas = [(c.folio, url_detalle(c), fichas.tono(TONOS.get(c.estado)), c.get_estado_display(),
              f"{formato.fecha_corta(c.venta.fecha)} · {formato.dinero(c.venta.total, c.venta.moneda)}")
             for c in otras[:5]]  # fmt: skip
    ver_todas = f"{reverse('comercial:cotizaciones')}?cliente={venta.cliente_id}" if cuenta > 5 else None
    relacionados.append(Relacionado(f"Otras cotizaciones de {venta.cliente.nombre_comercial or venta.cliente.nombre}",
                                    filas, icono=fichas.svg("file"), cuenta=cuenta, ver_todas=ver_todas,
                                    vacio="Es la única cotización de este cliente."))  # fmt: skip
    siguiente = siguiente_accion(cot, acciones)
    otros_destinos = [(d, t) for d, t in acciones["destinos"] if not (siguiente == "enviar" and d == E.ENVIADA)]
    return {"cab": cab, "miga": cot.folio, "eventos": eventos, "relacionados": relacionados, "siguiente": siguiente,
            "otros_destinos": otros_destinos}  # fmt: skip


def fotos_de(partida) -> list:
    """Las imágenes que pueden representar a la partida, de la más a la menos propia: la que se le subió y la foto del
    producto. Sin vacías."""
    ficha = getattr(partida.producto, "ficha", None) if partida.producto_id else None
    return [i for i in (getattr(partida.ext, "imagen", None), getattr(ficha, "imagen", None)) if i]


def _foto(partida) -> str:
    """La foto de la partida (la suya o la del producto) como data:, para que el PDF no pida nada
    por URL."""
    import base64
    import mimetypes

    for imagen in fotos_de(partida):
        if imagen:
            try:
                with imagen.open("rb") as archivo:
                    datos = base64.b64encode(archivo.read()).decode("ascii")
            except OSError:
                continue
            return f"data:{mimetypes.guess_type(imagen.name)[0] or 'image/png'};base64,{datos}"
    return ""


def _persona(nombre: str = "", correo: str = "", telefono: str = "") -> dict:
    return {"nombre": nombre or "", "correo": correo or "", "telefono": telefono or ""}


def _de_usuario(usuario) -> dict:
    ficha = getattr(usuario, "ficha_coebsa", None) if usuario is not None else None
    if usuario is None:
        return {}
    return _persona(usuario.get_full_name() or usuario.get_username(), usuario.email, getattr(ficha, "telefono", ""))


def datos_de_encabezado(cot) -> dict:
    """Lo de la primera hoja del PDF: a quién se factura y se entrega, número de cliente, quién la solicitó, el gerente de la empresa
    y el vendedor (como las cotizaciones de Bocoflusa que el cliente pidió de modelo)."""
    venta = cot.venta
    cliente = venta.cliente
    direcciones = list(cliente.direcciones.all())
    fiscal = next((d for d in direcciones if d.tipo == "fiscal"), None)
    entrega = venta.direccion_entrega or next((d for d in direcciones if d.tipo == "entrega"), None)
    ficha_cliente = getattr(cliente, "ficha_cliente", None)
    persona = cot.persona
    vendedor = venta.vendedor
    return {
        "direccion_fiscal": fiscal.texto if fiscal else "",
        "direccion_entrega": venta.entrega_en or (entrega.texto if entrega else ""),
        "numero_cliente": getattr(ficha_cliente, "codigo", "") or "",
        # Sin persona de contacto elegida, el correo y el teléfono son los del cliente, con lo que tenga hoy en su
        # ficha (un dato agregado después al editar al cliente tiene que salir al imprimir y en las copias).
        "solicitante": _persona(persona.nombre if persona else cot.atencion_a,
                                persona.correo if persona else cliente.correo,
                                persona.telefono if persona else cliente.telefono),
        "vendedor_datos": _de_usuario(vendedor),
        "gerente": _de_usuario(cot.razon_social.gerente),
    }  # fmt: skip


def html_pdf(cot, *, fotos: bool = False, borrador: bool | None = None) -> str:
    """El HTML del PDF. `borrador` True lo marca con la marca de agua «Borrador»; False, sin marca aunque la cotización
    siga en borrador; None (por omisión), con marca solo si la cotización está en borrador."""
    from django.template.loader import render_to_string

    venta = cot.venta
    partidas = partidas_de(cot)
    for p in partidas:
        p.foto = _foto(p) if fotos else ""
    cliente = venta.cliente
    contexto = {
        "cot": cot, "venta": venta, "partidas": partidas, "fotos": fotos, "cliente": cliente,
        **datos_de_encabezado(cot),
        "fichas": ficha_tecnica.fichas(cot, partidas, _foto),
        "desglose": desglose(ventas.calculo(partidas, venta.moneda)),
        "con_letra": importe_con_letra(venta.total, venta.moneda),
        "emisor": emisor(documento=venta), "css": css(), "razon": cot.razon_social,
        "borrador": cot.estado == E.BORRADOR if borrador is None else borrador,
        "vendedor": venta.vendedor,
    }  # fmt: skip
    return render_to_string("comercial/cotizaciones/pdf.html", contexto)


def nombre_pdf(cot, borrador: bool = False) -> str:
    cliente = "".join(ch for ch in cot.venta.cliente.nombre[:40] if ch not in '/\\:*?"<>|').strip()
    return f"{cot.folio} - {cliente}{' (borrador)' if borrador else ''}.pdf"


@require_safe
@requiere("cotizaciones.ver")
def pdf(request, pk):
    """El PDF en el navegador; ?descargar=1 lo baja, ?fotos=1 agrega las fotos de las partidas, ?html=1 da el HTML.
    ?version=borrador lo marca con la marca de agua y ?version=final lo da sin ella, sin marcar la cotización como
    enviada; sin `version`, lleva marca solo si la cotización sigue en borrador."""
    cot = obtener(request, pk)
    fotos = bool(request.GET.get("fotos"))
    version = request.GET.get("version")
    borrador = {"borrador": True, "final": False}.get(version)
    if request.GET.get("html"):
        return HttpResponse(html_pdf(cot, fotos=fotos, borrador=borrador))
    try:
        contenido = html_a_pdf(html_pdf(cot, fotos=fotos, borrador=borrador))
    except DependenciaFaltante as error:
        return responder(request, url_detalle(cot), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(nombre_pdf(cot, borrador is True),
                                                   adjunto=bool(request.GET.get("descargar")))
    return respuesta

