"""Clientes: listado con filtros y exportar, alta rápida y completa, edición y detalle en pestañas.

El cliente es un `djangom_contactos.Contacto` (es_cliente) con su `comercial.FichaCliente`; el vendedor es
`Contacto.responsable`. El catálogo es de las tres razones sociales (no se filtra por empresa activa); los documentos
de sus pestañas sí. Ventas ve todos los clientes pero edita solo los suyos o los sin vendedor (comun), y en
Cotizaciones solo ve las suyas (cotizaciones «P»).
"""

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.contactos import servicios as contactos
from djangom.contactos.forms import ContactoForm, nombre_de_usuario
from djangom.contactos.models import Contacto, Etiqueta
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.formato import dinero, fecha_corta
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ui.pestanas import elegir
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from comercial.models import FichaCliente
from nucleo.empresa import filtrar_por_empresa
from nucleo.roles import puede_accion, solo_lo_propio, usuarios_que_venden

from . import fichas, servicios
from .comun import (
    POR_PAGINA,
    ciudades,
    con_ciudad,
    consulta_sin_pagina,
    errores_a_form,
    exigir,
    filtro_ciudad,
    puede_editar_cliente,
    sin_exportar_por_post,
    solo_elegidas,
    url_o_vacio,
)
from .forms import (
    ClienteRapidoForm,
    FichaClienteForm,
    exigir_correo_y_telefono,
    faltan_datos_de_contacto,
)
from .vistas_contactos import contexto_direcciones, contexto_personas, url_detalle

ESTADOS = {"activos": "Activos", "inactivos": "Inactivos", "todos": "Todos"}
CAMPOS_BUSQUEDA = ["nombre", "nombre_comercial", "razon_social", "rfc", "ficha_cliente__codigo"]
LIMITE_RELACIONADOS = 50


def filtrar(request, g=None):
    """(queryset, filtros) de la consulta `g` (request.GET si no se da): listado, exportar y contador de vistas."""
    g = request.GET if g is None else g
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "vendedor": g.get("vendedor") if g.get("vendedor") in ("yo", "sin") else id_entero(g.get("vendedor") or ""),
        "etiqueta": id_entero(g.get("etiqueta") or ""),
        "estado": g.get("estado") if g.get("estado") in ESTADOS else "activos",
        "clave": g.get("clave") == "1",
        "ciudad": filtro_ciudad(g),
    }
    qs = con_ciudad(Contacto.objects.filter(es_cliente=True).select_related("responsable", "ficha_cliente"))
    qs = qs.prefetch_related("etiquetas")
    if f["ciudad"]:
        qs = qs.filter(ciudad__iexact=f["ciudad"])
    if f["estado"] != "todos":
        qs = qs.filter(activo=f["estado"] == "activos")
    if f["vendedor"] == "yo":
        qs = qs.filter(responsable=request.user)
    elif f["vendedor"] == "sin":
        qs = qs.filter(responsable__isnull=True)
    elif f["vendedor"]:
        qs = qs.filter(responsable=f["vendedor"])
    if f["etiqueta"]:
        qs = qs.filter(etiquetas=f["etiqueta"])
    if f["clave"]:
        qs = qs.filter(ficha_cliente__es_cuenta_clave=True)
    if f["q"]:
        qs = qs.filter(pk__in=buscar(Contacto.objects.all(), f["q"], CAMPOS_BUSQUEDA).values("pk"))
    return qs.order_by("nombre", "pk"), f


def _vendedores():
    ids = Contacto.objects.filter(es_cliente=True).exclude(responsable=None).values("responsable")
    return get_user_model().objects.filter(pk__in=ids).order_by("first_name", "last_name", "username")


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


def _opciones_vendedor():
    return [("yo", "Mis clientes"), ("sin", "Sin vendedor"),
            *((str(u.pk), u.get_full_name() or u.get_username()) for u in _vendedores())]  # fmt: skip


class FiltrosClientes(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    q = forms.CharField(label="Buscar", required=False)
    ciudad = forms.CharField(label="Ciudad", required=False)
    vendedor = forms.ChoiceField(label="Vendedor", choices=_opciones_vendedor, required=False)
    etiqueta = forms.ModelChoiceField(label="Etiqueta", queryset=Etiqueta.objects.all(), required=False)
    estado = forms.ChoiceField(label="Estatus", choices=list(ESTADOS.items()), required=False)
    clave = forms.BooleanField(label="Solo cuentas clave", required=False)


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("clientes.ver")
def listado(request):
    if (negado := sin_exportar_por_post(request)) is not None:
        return negado
    qs, filtros = filtrar(request)
    if request.GET.get("exportar") == "1":
        return _exportar(request, solo_elegidas(request, qs), filtros)
    pagina = paginar(request, qs, POR_PAGINA)
    for c in pagina.object_list:
        # La misma alerta del alta rápida desde la cotización: sin RFC, código postal o régimen no se puede facturar.
        c.faltan = [] if c.rfc_generico else servicios.faltantes_fiscales(c)
    puede_crear = puede_accion(request.user, "clientes", "crear")
    ve_cotizaciones = permisos.puede(request.user, "cotizaciones.ver")
    if ve_cotizaciones:
        _con_ultima_cotizacion(request, pagina.object_list)
    return render(request, "catalogos/clientes/listado.html", {
        "pagina": pagina, "clientes": pagina.object_list, "filtros": filtros, "estados": ESTADOS,
        "consulta": consulta_sin_pagina(request), "vendedores": _vendedores(), "etiquetas": Etiqueta.objects.all(),
        "ciudades": ciudades(Contacto.objects.filter(es_cliente=True)), "ve_cotizaciones": ve_cotizaciones,
        "hay_filtros": bool(filtros["q"] or filtros["vendedor"] or filtros["etiqueta"] or filtros["clave"]
                            or filtros["ciudad"] or filtros["estado"] != "activos"),
        "puede_crear": puede_crear, "form_rapido": ClienteRapidoForm(initial={"vendedor": request.user.pk})
        if puede_crear else None, "form_filtros": FiltrosClientes(request.GET),
    })  # fmt: skip


def _con_ultima_cotizacion(request, clientes) -> None:
    """Deja en cada cliente de la página `ultima` (su cotización más reciente o None) y `ultima_url`, con el mismo
    alcance que la pestaña Cotizaciones de su ficha: la empresa activa y, con «solo lo propio», las del vendedor."""
    from django.db.models import OuterRef, Subquery

    from comercial.models import Cotizacion

    # Lo que el autoguardado dejó sin «Guardar cotización» todavía no cuenta como cotización del cliente.
    visibles = filtrar_por_empresa(Cotizacion.objects.filter(autoguardada_por__isnull=True), request)
    if _solo_propias(request.user, "cotizaciones"):
        visibles = visibles.filter(venta__vendedor=request.user)
    reciente = visibles.filter(venta__cliente=OuterRef("pk")).order_by("-venta__fecha", "-pk").values("pk")[:1]
    por_cliente = dict(Contacto.objects.filter(pk__in=[c.pk for c in clientes])
                       .annotate(ultima_id=Subquery(reciente)).values_list("pk", "ultima_id"))  # fmt: skip
    cotizaciones = Cotizacion.objects.select_related("venta").in_bulk([i for i in por_cliente.values() if i])
    for c in clientes:
        c.ultima = cotizaciones.get(por_cliente.get(c.pk))
        c.ultima_url = url_o_vacio("comercial:cotizacion_detalle", c.ultima.pk) if c.ultima else ""


def _exportar(request, qs, filtros):
    columnas = [
        Columna("codigo", "Código"), Columna("nombre", "Razón social", ancho=36),
        Columna("nombre_comercial", "Nombre comercial", ancho=28), Columna("rfc", "RFC"),
        Columna("ciudad", "Ciudad", ancho=20), Columna("telefono", "Teléfono"), Columna("correo", "Correo", ancho=28), Columna("vendedor", "Vendedor"),
        Columna("condiciones", "Condiciones de pago"), Columna("dias", "Días de crédito", "entero"),
        Columna("limite", "Límite de crédito", "dinero"), Columna("moneda", "Moneda"),
        Columna("etiquetas", "Etiquetas", ancho=24), Columna("clave", "Cuenta clave"), Columna("activo", "Activo"),
    ]  # fmt: skip
    filas = []
    for c in qs[:5000]:
        ficha = getattr(c, "ficha_cliente", None)
        filas.append({
            "codigo": ficha.codigo if ficha else "", "nombre": c.nombre, "nombre_comercial": c.nombre_comercial,
            "rfc": c.rfc, "ciudad": c.ciudad, "telefono": c.telefono_legible, "correo": c.correo,
            "vendedor": nombre_de_usuario(c.responsable) if c.responsable else "",
            "condiciones": ficha.condiciones_pago if ficha else "", "dias": ficha.dias_credito if ficha else 0,
            "limite": ficha.limite_credito if ficha else None, "moneda": ficha.moneda if ficha else "MXN",
            "etiquetas": ", ".join(e.nombre for e in c.etiquetas.all()),
            "clave": "Sí" if ficha and ficha.es_cuenta_clave else "No", "activo": "Sí" if c.activo else "No",
        })  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Ciudad", filtros["ciudad"]), ("Estatus", ESTADOS[filtros["estado"]])]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Clientes", columnas, filas), "Clientes", metadatos=metadatos)


@require_POST
@requiere("clientes.editar")
def rapida(request):
    exigir(puede_accion(request.user, "clientes", "crear"))
    form = ClienteRapidoForm(request.POST)
    defecto = reverse("catalogos:clientes")
    if form.is_valid():
        datos = {**form.datos_contacto(), "responsable": form.cleaned_data["vendedor"]}
        try:
            cliente = servicios.crear_cliente(request.user, datos, {}, form.lista_etiquetas(), form.datos_persona(),
                                              fiscal_incompleto=True)
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            url = url_detalle(cliente)
            # id, nombre y persona: con ellos el alta desde la cotización o la oportunidad agrega el cliente a su
            # selector sin recargar (comercial/static/comercial/cliente_rapido.js).
            persona = cliente.personas.first()
            datos = {"id": cliente.pk, "url": url, "nombre": f"{cliente.nombre} · {cliente.rfc}" if cliente.rfc
                     else cliente.nombre, "persona": {"id": persona.pk, "nombre": persona.nombre} if persona else None}  # fmt: skip
            faltan = servicios.faltantes_fiscales(cliente)
            aviso = (f" Se agregó sin {' ni '.join(faltan)}: no se podrá facturar hasta completarlo en su ficha."
                     if faltan else "")
            datos["faltan"] = faltan
            return responder(request, url, f"Se dio de alta «{cliente}».{aviso}", datos=datos)
    return responder(request, defecto, errores_de(form), ok=False, form=form)


def form_rapido_para(usuario):
    """El alta rápida de cliente para incrustar en otra pantalla (cotización, oportunidad), o None si el usuario no
    puede dar de alta clientes: entonces el enlace no aparece. Los ids llevan prefijo propio para no chocar con los
    del formulario de la pantalla anfitriona (las dos tienen «vendedor» y «etiquetas»)."""
    if not (permisos.puede(usuario, "clientes.editar") and puede_accion(usuario, "clientes", "crear")):
        return None
    return ClienteRapidoForm(initial={"vendedor": usuario.pk}, auto_id="co-cli-%s")


def _guardar(request, form, ficha_form, cliente=None):
    form.fields["responsable"].queryset = usuarios_que_venden(conservar=[form.instance.responsable_id])
    form.fields["responsable"].label = "Vendedor asignado"
    form.fields["responsable"].empty_label = "Sin asignar"
    if form.is_valid() and ficha_form.is_valid():
        datos = {**form.datos(), "es_cliente": True}
        etiquetas = [e.nombre if isinstance(e, Etiqueta) else e for e in form.etiquetas_elegidas()]
        try:
            if cliente is None:
                cliente = servicios.crear_cliente(request.user, datos, ficha_form.datos(), etiquetas)
                mensaje = f"Se dio de alta «{cliente}»."
            else:
                cliente = contactos.actualizar(cliente, request.user, datos, etiquetas)
                servicios.guardar_ficha_cliente(cliente, request.user, ficha_form.datos())
                mensaje = "Se guardaron los cambios."
        except ValidationError as error:
            errores_a_form(ficha_form if "codigo" in getattr(error, "error_dict", {}) else form, error)
        else:
            return responder(request, url_detalle(cliente), mensaje)
    contexto = {"form": form, "ficha_form": ficha_form, "cliente": cliente,
                "faltan": faltan_datos_de_contacto(cliente) if cliente else [],
                "titulo": f"Editar {cliente}" if cliente else "Nuevo cliente"}  # fmt: skip
    return render(request, "catalogos/clientes/form.html", contexto, status=422 if request.method == "POST" else 200)


@requiere("clientes.editar")
def nuevo(request):
    exigir(puede_accion(request.user, "clientes", "crear"))
    if request.method == "POST":
        form = ContactoForm(request.POST, usuario=request.user)
        exigir_correo_y_telefono(form)
        return _guardar(request, form, FichaClienteForm(request.POST))
    form = ContactoForm(initial={"responsable": request.user.pk, "es_cliente": True,
                                 "nombre": (request.GET.get("nombre") or "")[:200]}, usuario=request.user)
    exigir_correo_y_telefono(form)
    return _guardar(request, form, FichaClienteForm())


@requiere("clientes.editar")
def editar(request, pk):
    cliente = get_object_or_404(Contacto, pk=pk, es_cliente=True)
    exigir(puede_editar_cliente(request.user, cliente))
    ficha = FichaCliente.objects.filter(contacto=cliente).first() or FichaCliente(contacto=cliente)
    if request.method == "POST":
        return _guardar(request, ContactoForm(request.POST, instance=cliente, usuario=request.user),
                        FichaClienteForm(request.POST, instance=ficha), cliente)  # fmt: skip
    form = ContactoForm(instance=cliente, usuario=request.user, initial={"etiquetas": cliente.etiquetas.all()})
    return _guardar(request, form, FichaClienteForm(instance=ficha), cliente)


@require_POST
@requiere("clientes.editar")
def activo(request, pk):
    cliente = get_object_or_404(Contacto, pk=pk, es_cliente=True)
    exigir(puede_editar_cliente(request.user, cliente))
    if request.POST.get("activo") == "1":
        contactos.reactivar(cliente, request.user)
        return responder(request, url_detalle(cliente), f"«{cliente}» está activo otra vez.")
    contactos.archivar(cliente, request.user, (request.POST.get("nota") or "")[:500])
    return responder(request, url_detalle(cliente), f"Se desactivó «{cliente}».")


def _pestanas(request, cliente):
    u = request.user
    opciones = [("datos", "Datos"), ("contactos", "Contactos"), ("direcciones", "Direcciones"),
                ("documentos", "Documentos")]  # fmt: skip
    if permisos.puede(u, "cotizaciones.ver"):
        opciones.append(("cotizaciones", "Cotizaciones"))
    if permisos.puede(u, "ordenes_trabajo.ver"):
        opciones.append(("ot", "Órdenes de trabajo"))
    if permisos.puede(u, "remisiones.ver"):
        opciones.append(("remisiones", "Remisiones"))
    if permisos.puede(u, "equipos.ver"):
        opciones.append(("equipos", "Equipos"))
    opciones.append(("base", "Base instalada"))
    if permisos.puede(u, "cotizaciones.ver") or permisos.puede(u, "ordenes_trabajo.ver"):
        opciones.append(("historicos", "Históricos"))
    opciones += [("portal", "Portal"), ("historial", "Historial")]
    return elegir(request, opciones)


def _cotizaciones_qs(request, cliente):
    from comercial.models import Cotizacion, sin_autoguardadas_ajenas

    qs = filtrar_por_empresa(Cotizacion.objects.filter(venta__cliente=cliente), request)
    qs = sin_autoguardadas_ajenas(qs, request.user)
    if _solo_propias(request.user, "cotizaciones"):
        qs = qs.filter(venta__vendedor=request.user)
    return qs.select_related("venta", "razon_social")


def _cotizaciones(request, cliente):
    qs = _cotizaciones_qs(request, cliente)[:LIMITE_RELACIONADOS]
    return [(c, url_o_vacio("comercial:cotizacion_detalle", c.pk)) for c in qs]


def _relacionados(request, cliente, pestanas, cotizaciones):
    """Resumen de las pestañas con listas, al lado de Datos: cada tarjeta filtra igual que su pestaña."""
    from comercial.vistas_cotizaciones import TONOS
    from operacion.models import Equipo, OrdenTrabajo

    rel = []
    if cotizaciones is not None:
        rel.append(fichas.relacionado(
            "Cotizaciones", cotizaciones.order_by("-venta__fecha", "-pk"),
            lambda c: (c.folio, url_o_vacio("comercial:cotizacion_detalle", c.pk),
                       fichas.tono_registro(TONOS.get(c.estado)), c.get_estado_display(),
                       f"{c.razon_social.nombre_corto} · {fecha_corta(c.venta.fecha)} · "
                       f"{dinero(c.venta.total, c.venta.moneda)}"),
            ver_todas=fichas.url_pestana(pestanas, "cotizaciones"), vacio="Sin cotizaciones."))  # fmt: skip
    for clave, titulo, modelo, url, tonos, vacio in (
        ("ot", "Órdenes de trabajo", OrdenTrabajo, "operacion:ot_detalle", fichas.TONOS_OT,
         "Sin órdenes de trabajo."),
        ("equipos", "Equipos", Equipo, "operacion:equipo_detalle", fichas.TONOS_ACTA, "Sin equipos entregados."),
    ):
        ver_todas = fichas.url_pestana(pestanas, clave)
        if not ver_todas:
            continue
        qs = filtrar_por_empresa(modelo.objects.filter(cliente=cliente), request)
        rel.append(fichas.relacionado(
            titulo, qs.select_related("razon_social").order_by("-fecha", "-pk"),
            lambda d, url=url, tonos=tonos: (
                d.folio, url_o_vacio(url, d.pk), fichas.tono_registro(tonos.get(d.estado)), d.get_estado_display(),
                f"{d.razon_social.nombre_corto} · {fecha_corta(d.fecha)}"),
            ver_todas=ver_todas, vacio=vacio))  # fmt: skip
    return rel


def _puede_cotizar(usuario) -> bool:
    from comercial.vistas_cotizaciones import puede_cotizar

    return puede_cotizar(usuario)


def _solo_propias(usuario, modulo: str) -> bool:
    rol = permisos.rol_de(usuario)
    return bool(rol) and not usuario.is_superuser and any(solo_lo_propio(r.clave, modulo) for r in rol.partes)


def _documentos_de(request, modelo, cliente, campo_cliente: str, url: str, alcance=None):
    qs = filtrar_por_empresa(modelo.objects.filter(**{campo_cliente: cliente}), request)
    if alcance is not None:
        qs = alcance(request.user, qs)
    return [(d, url_o_vacio(url, d.pk)) for d in qs.select_related("razon_social").order_by("-fecha", "-pk")
            [:LIMITE_RELACIONADOS]]  # fmt: skip


@requiere("clientes.ver")
def detalle(request, pk):
    cliente = get_object_or_404(Contacto.objects.select_related("responsable"), pk=pk, es_cliente=True)
    ficha = FichaCliente.objects.filter(contacto=cliente).first()
    actual, pestanas = _pestanas(request, cliente)
    puede = puede_editar_cliente(request.user, cliente)
    cotizaciones = _cotizaciones_qs(request, cliente) if permisos.puede(request.user, "cotizaciones.ver") else None
    contexto = {"cliente": cliente, "ficha": ficha, "pestanas": pestanas, "pestana": actual, "puede_editar": puede,
                "etiquetas": cliente.etiquetas.all(), "miga": cliente.nombre,
                "cab": fichas.cabecera_cliente(cliente, ficha, cotizaciones),
                "url_nueva_cotizacion": url_o_vacio("comercial:cotizacion_nueva") if _puede_cotizar(request.user)
                else ""}  # fmt: skip
    if actual == "datos":
        contexto["relacionados"] = _relacionados(request, cliente, pestanas, cotizaciones)
    if actual == "contactos":
        contexto.update(contexto_personas(cliente, puede))
    elif actual == "direcciones":
        contexto.update(contexto_direcciones(cliente, puede))
    elif actual == "cotizaciones":
        contexto["cotizaciones"] = _cotizaciones(request, cliente)
    elif actual == "ot":
        from operacion.models import OrdenTrabajo

        contexto["ordenes"] = _documentos_de(request, OrdenTrabajo, cliente, "cliente", "operacion:ot_detalle")
    elif actual == "remisiones":
        from nucleo.alcance import remisiones_visibles
        from operacion.models import Remision

        contexto["remisiones"] = _documentos_de(request, Remision, cliente, "cliente", "operacion:remision_detalle",
                                                remisiones_visibles)  # fmt: skip
    elif actual == "equipos":
        from operacion.models import Equipo

        contexto["equipos"] = _documentos_de(request, Equipo, cliente, "cliente", "operacion:equipo_detalle")
    elif actual == "base":
        from operacion.models import EquipoInstalado
        from operacion.vistas_base_instalada import puede_registrar

        contexto["base_instalada"] = EquipoInstalado.objects.filter(cliente=cliente).select_related("levantamiento")
        contexto["puede_editar_instalados"] = puede_registrar(request.user, cliente, "editar")
        contexto["url_nuevo_instalado"] = reverse("operacion:instalado_nuevo", args=[cliente.pk]) \
            if puede_registrar(request.user, cliente) else ""
    elif actual == "portal":
        from comercial.models import CuentaPortal, PiezaPortal

        contexto["url_portal"] = url_o_vacio("comercial:portal_cliente", cliente.pk)
        contexto["cuentas"] = CuentaPortal.objects.filter(cliente=cliente).select_related("usuario")
        contexto["piezas"] = PiezaPortal.objects.filter(cliente=cliente, activo=True).count()
    elif actual == "historicos":
        from .vistas_historicos import cotizaciones_visibles, ordenes_visibles

        for clave, qs in (("historicos_cotizaciones", cotizaciones_visibles(request)),
                          ("historicos_ordenes", ordenes_visibles(request))):
            contexto[clave] = None if qs is None else list(qs.filter(cliente=cliente)[:LIMITE_RELACIONADOS])
    elif actual == "historial":
        contexto["registros"] = historial(cliente)[:100]
    return render(request, "catalogos/clientes/detalle.html", contexto)
