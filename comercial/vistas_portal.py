"""Portal de clientes (rol cliente_portal) y su lado interno: solicitudes del portal y cuentas y piezas por cliente.

El cliente solo ve lo de su CuentaPortal: piezas, equipos (entregados con acta y su base instalada), remisiones y sus
solicitudes, y pide cotizar piezas o una visita. Lo interno pide «cotizaciones» (solicitudes) y «clientes» (cuentas y piezas); ventas solo ve las
de sus clientes.
"""

from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.contactos.models import Contacto
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ui.pestanas import elegir

from nucleo.empresa import empresa_por_defecto
from nucleo.roles import puede_accion
from nucleo.vistas_configuracion import contrasena_temporal

from . import crm, cuentas_portal, servicios, visitas_portal
from .forms_levantamientos import CuentaPortalForm, PiezaPortalForm, VisitaPortalForm
from .models import (
    ClaseSolicitudPortal,
    CuentaPortal,
    EstadoSolicitudPortal,
    FichaCliente,
    PiezaPortal,
    SolicitudPortal,
    TipoVisita,
)
from .vistas_levantamientos import solo_propios

S = EstadoSolicitudPortal
TONO_SOLICITUD = {S.NUEVA: "aviso", S.ATENDIDA: "activo", S.COTIZADA: "bien"}
TOPE_SOLICITUDES = 300


def disponibilidad(pieza, mostrar_cantidad: bool, razon_social=None) -> dict:
    """Disponible, limitada (menos que el consumo mensual estimado) o sin existencia, en el almacén de `razon_social`:
    la que le vende al cliente (`servicios.razon_que_vende`: la de su cotización más reciente o, sin ninguna, COEBSA,
    dueña del almacén por defecto). Nunca la suma de las empresas: lo de otra razón social no se le puede vender así."""
    from almacen.servicios import disponible

    hay = disponible(pieza.producto, razon_social) if pieza.producto.inventariable else None
    if hay is None:
        return {"texto": "Consultar tiempo de entrega", "tono": "neutro", "cantidad": None}
    if hay <= 0:
        estado = {"texto": "Sin existencia — consultar tiempo de entrega", "tono": "error"}
    elif pieza.consumo_estimado_mensual and hay < pieza.consumo_estimado_mensual:
        estado = {"texto": "Disponibilidad limitada", "tono": "aviso"}
    else:
        estado = {"texto": "Disponible", "tono": "bien"}
    return {**estado, "cantidad": hay if mostrar_cantidad and hay > 0 else None}


# Lado del cliente


def _equipos_del_cliente(cliente) -> list[dict]:
    """Lo único que el portal ve de cada equipo. La base instalada se pide campo por campo: sus notas y sus fotos son
    internas y así ni llegan a la plantilla."""
    from operacion.models import Equipo, EquipoInstalado, EstadoActa

    actas = (Equipo.objects.filter(cliente=cliente, estado__in=[EstadoActa.VALIDADO, EstadoActa.ENTREGADO])
             .prefetch_related("series"))  # fmt: skip
    filas = [{"equipo": f"{a.marca} {a.modelo}".strip(), "serie": a.series_bomba, "area": "", "acta": a.folio,
              "entrega": a.fecha_entrega,
              "origen": "Entregado con acta" if a.estado == EstadoActa.ENTREGADO else "Acta validada",
              "tono": "bien" if a.estado == EstadoActa.ENTREGADO else "activo"}
             for a in actas.order_by("-fecha_entrega", "-pk")]  # fmt: skip
    base = EquipoInstalado.objects.filter(cliente=cliente).values("marca", "modelo", "numero_serie", "area")
    return filas + [{"equipo": f"{e['marca']} {e['modelo']}".strip(), "serie": e["numero_serie"], "area": e["area"],
                     "acta": "", "entrega": None, "origen": "Registrado", "tono": "neutro"} for e in base]  # fmt: skip


def _pedir_visita(request):
    """POST de la pestaña «Solicitar visita»: se publica a la misma página (con ?pestana=visita) para que, con
    errores, el formulario vuelva en su pestaña con lo escrito."""
    form = VisitaPortalForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        try:
            visitas_portal.solicitar_visita(
                request.user, tipo=d["tipo_visita"], prioridad=d["prioridad"], fecha_preferida=d["fecha_preferida"],
                descripcion=d["mensaje"], contacto_nombre=d["contacto_nombre"],
                contacto_telefono=d["contacto_telefono"], contacto_correo=d["contacto_correo"],
            )  # fmt: skip
        except ValidationError as e:
            for campo, errores in e.message_dict.items():
                form.add_error(campo if campo in form.fields else None, errores)
        else:
            messages.success(request, "Solicitud de visita enviada. Tu asesor de COEBSA te contactará.")
            return None, redirect(reverse("portal:inicio") + "?pestana=solicitudes")
    return form, None


@requiere("portal.ver")
def inicio(request):
    cuenta = servicios.cuenta_de(request.user)
    if cuenta is None or not servicios.portal_activo(cuenta.cliente):
        return render(request, "comercial/portal/no_disponible.html")
    from operacion.models import EstadoRemision, Remision

    cliente = cuenta.cliente
    actual, pestanas = elegir(request, [("piezas", "Mis piezas"), ("equipos", "Mis equipos"),
                                        ("remisiones", "Mis remisiones"), ("visita", "Solicitar visita"),
                                        ("solicitudes", "Mis solicitudes")])  # fmt: skip
    contexto = {"cliente": cliente, "actual": actual, "pestanas": pestanas, "q": ""}
    if request.method == "POST":
        if actual != "visita":
            return redirect("portal:inicio")
        form, respuesta = _pedir_visita(request)
        if respuesta:
            return respuesta
        return render(request, "comercial/portal/inicio.html", {**contexto, "form_visita": form}, status=422)
    if actual == "visita":
        contexto["form_visita"] = VisitaPortalForm()
    elif actual == "piezas":
        q = (request.GET.get("q") or "").strip()[:120]
        ficha = FichaCliente.objects.filter(contacto=cliente).first()
        mostrar = bool(ficha and ficha.portal_mostrar_cantidad)
        piezas = PiezaPortal.objects.filter(cliente=cliente, activo=True).select_related("producto")
        piezas = buscar(piezas, q, ("producto__codigo", "producto__nombre", "alias_cliente", "equipo_relacionado"))
        razon = servicios.razon_que_vende(cliente)
        contexto.update(q=q, piezas=[(p, disponibilidad(p, mostrar, razon)) for p in piezas])
    elif actual == "equipos":
        contexto["equipos"] = _equipos_del_cliente(cliente)
    elif actual == "remisiones":
        contexto["remisiones"] = Remision.objects.filter(cliente=cliente).exclude(
            estado=EstadoRemision.CANCELADA).order_by("-fecha", "-pk")
    else:
        contexto["solicitudes"] = [(s, TONO_SOLICITUD.get(s.estado, "neutro")) for s in
                                   SolicitudPortal.objects.filter(cliente=cliente).select_related("producto")[:200]]
    return render(request, "comercial/portal/inicio.html", contexto)


@require_POST
@requiere("portal.ver")
def solicitar(request):
    cuenta = servicios.cuenta_de(request.user)
    if cuenta is None:
        return permisos.sin_permiso(request, modulo="portal")
    piezas = {p.producto_id: p.producto for p in
              PiezaPortal.objects.filter(cliente=cuenta.cliente, activo=True).select_related("producto")}
    filas, invalida = [], False
    for clave, valor in request.POST.items():
        if not clave.startswith("cantidad_") or not valor.strip():
            continue
        try:
            producto, cantidad = piezas.get(int(clave[9:])), Decimal(valor)
        except (ValueError, InvalidOperation):
            invalida = True
            continue
        if producto is None or cantidad < 0 or cantidad != cantidad.to_integral_value() or cantidad > 100000:
            invalida = True
        elif cantidad > 0:
            filas.append((producto, cantidad))
    if invalida:
        messages.error(request, "Las cantidades deben ser números enteros de 0 en adelante.")
        return redirect("portal:inicio")
    try:
        creadas = servicios.crear_solicitudes_portal(request.user, filas, request.POST.get("mensaje", ""))
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
        return redirect("portal:inicio")
    n = len(creadas)
    messages.success(request, f"Solicitud enviada ({n} pieza{'s' if n != 1 else ''}). COEBSA te contactará en breve.")
    return redirect(reverse("portal:inicio") + "?pestana=solicitudes")


# Lado interno


def _solicitudes_visibles(usuario):
    qs = SolicitudPortal.objects.select_related("cliente", "producto", "cotizacion")
    return qs.filter(cliente__responsable=usuario) if solo_propios(usuario, "cotizaciones") else qs


def _url(nombre, *args) -> str:
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


ESTADOS_SOLICITUD = (S.NUEVA, S.ATENDIDA, S.COTIZADA, "todas")


def _filtros(consulta) -> dict:
    """estado (uno desconocido es «nueva», como la pestaña por defecto), clase y tipo de visita; un tipo implica
    clase «visita»."""
    estado = consulta.get("estado")
    clase = consulta.get("clase") if consulta.get("clase") in ClaseSolicitudPortal.values else ""
    tipo = consulta.get("tipo") if consulta.get("tipo") in TipoVisita.values else ""
    return {"estado": estado if estado in ESTADOS_SOLICITUD else S.NUEVA,
            "clase": ClaseSolicitudPortal.VISITA if tipo else clase, "tipo": tipo}  # fmt: skip


def _solicitudes_en(request, filtros):
    qs = _solicitudes_visibles(request.user)
    if filtros["estado"] != "todas":
        qs = qs.filter(estado=filtros["estado"])
    if filtros["clase"]:
        qs = qs.filter(clase=filtros["clase"])
    if filtros["tipo"]:
        qs = qs.filter(tipo_visita=filtros["tipo"])
    return qs


def contar_solicitudes(request, consulta) -> int:
    return _solicitudes_en(request, _filtros(consulta)).count()


@requiere("cotizaciones.ver")
def solicitudes(request):
    filtros = _filtros(request.GET)
    qs = _solicitudes_en(request, filtros).select_related("levantamiento")
    filas = [{"s": s, "tono": TONO_SOLICITUD.get(s.estado, "neutro"),
              "url_cotizacion": _url("comercial:cotizacion_detalle", s.cotizacion_id) if s.cotizacion_id else "",
              "url_oportunidad": _url("comercial:oportunidad_detalle", s.oportunidad_id) if s.oportunidad_id else "",
              "url_levantamiento": _url("comercial:levantamiento_detalle", s.levantamiento_id) if s.levantamiento_id else "",
              "url_cliente": _url("catalogos:cliente_detalle", s.cliente_id)}
             for s in qs.order_by("-fecha", "-pk")[:TOPE_SOLICITUDES]]  # fmt: skip
    return render(request, "comercial/portal/solicitudes.html", {
        "filas": filas, "actual": filtros["estado"], "clase": filtros["clase"], "tipo": filtros["tipo"],
        "tipos": TipoVisita.choices, "tope": TOPE_SOLICITUDES,
        "puede_cotizar": puede_accion(request.user, "cotizaciones", "crear"),
        "puede_atender": permisos.puede(request.user, "cotizaciones.editar"),
        "puede_oportunidad": crm.puede_crear(request.user),
        "puede_levantamiento": puede_accion(request.user, "levantamientos", "crear"),
    })  # fmt: skip


@require_POST
@requiere("cotizaciones.editar")
def visita_atender(request, pk):
    """Crea con un clic la oportunidad o el levantamiento de una visita del portal y lleva a él."""
    visita = get_object_or_404(_solicitudes_visibles(request.user), pk=pk, clase=ClaseSolicitudPortal.VISITA)
    destino = request.POST.get("destino", "")
    modulo, puede = (("crm", crm.puede_crear(request.user)) if destino == "oportunidad" else
                     ("levantamientos", puede_accion(request.user, "levantamientos", "crear")))  # fmt: skip
    if not puede:
        return permisos.sin_permiso(request, modulo=modulo)
    volver = reverse("comercial:solicitudes_portal") + "?" + urlencode({"clase": "visita", "estado": "todas"})
    try:
        creado = visitas_portal.atender_visita(visita, request.user, destino=destino,
                                               razon_social=empresa_por_defecto(request))  # fmt: skip
    except ValidationError as e:
        messages.error(request, " ".join(e.messages))
        return redirect(volver)
    if destino == "oportunidad":
        messages.success(request, f"Se creó la oportunidad «{creado}».")
        return redirect(_url("comercial:oportunidad_detalle", creado.pk) or volver)
    messages.success(request, f"Se creó el levantamiento {creado.folio}.")
    return redirect(_url("comercial:levantamiento_detalle", creado.pk) or volver)


@require_POST
@requiere("cotizaciones.editar")
def solicitudes_accion(request):
    unica = request.POST.get("unica", "")
    # «ids» viene de la barra de selección; «solicitud», del formulario anterior.
    marcadas = request.POST.getlist("ids") or request.POST.getlist("solicitud")
    ids = [int(unica)] if unica.isdigit() else [int(i) for i in marcadas if i.isdigit()]
    elegidas = list(_solicitudes_visibles(request.user).filter(pk__in=ids))
    estado = request.POST.get("estado") or request.GET.get("estado") or ""
    volver = reverse("comercial:solicitudes_portal") + (f"?{urlencode({'estado': estado})}" if estado else "")
    if not elegidas:
        messages.error(request, "Elige al menos una solicitud.")
        return redirect(volver)
    if request.POST.get("accion") == "cotizar" or unica.isdigit():
        if not puede_accion(request.user, "cotizaciones", "crear"):
            return permisos.sin_permiso(request, modulo="cotizaciones")
        try:
            # La del cliente, no la empresa activa de quien atiende: el cliente vio la disponibilidad de esa razón social
            # en el portal y la cotización debe salir a nombre de quien le vende.
            razon = servicios.razon_que_vende(elegidas[0].cliente) or empresa_por_defecto(request)
            cot = servicios.cotizar_solicitudes(elegidas, request.user, razon_social=razon)
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
            return redirect(volver)
        messages.success(request, f"Se creó la cotización {cot.folio} en borrador.")
        return redirect(_url("comercial:cotizacion_detalle", cot.pk) or volver)
    n = servicios.atender_solicitudes(elegidas, request.user)
    messages.success(request, f"Se marcaron {n} como atendidas." if n != 1 else "Se marcó 1 como atendida.")
    return redirect(volver)


def _cliente(request, cliente_pk) -> Contacto:
    qs = Contacto.objects.filter(es_cliente=True)
    if solo_propios(request.user, "clientes"):
        qs = qs.filter(Q(responsable=request.user))
    return get_object_or_404(qs, pk=cliente_pk)


def _contexto_cliente(request, cliente, **extra):
    ficha = FichaCliente.objects.filter(contacto=cliente).first()
    return {
        "cliente": cliente, "ficha": ficha, "activo": bool(ficha and ficha.portal_activo),
        "cuentas": CuentaPortal.objects.filter(cliente=cliente).select_related("usuario").order_by("-activo", "pk"),
        "piezas": PiezaPortal.objects.filter(cliente=cliente, activo=True).select_related("producto"),
        "form_cuenta": CuentaPortalForm(), "form_pieza": PiezaPortalForm(),
        "puede_editar": permisos.puede(request.user, "clientes.editar"),
        "url_cliente": _url("catalogos:cliente_detalle", cliente.pk), **extra,
    }  # fmt: skip


@requiere("clientes.ver", editar="clientes.editar")
def portal_cliente(request, cliente_pk):
    cliente = _cliente(request, cliente_pk)
    destino = reverse("comercial:portal_cliente", args=[cliente.pk])
    if request.method != "POST":
        return render(request, "comercial/portal/cliente.html", _contexto_cliente(request, cliente))
    accion = request.POST.get("accion")
    if accion == "portal":
        activo = request.POST.get("activo") == "1"
        servicios.activar_portal(cliente, request.user, activo)
        messages.success(request, "Portal habilitado." if activo else "Portal deshabilitado.")
    elif accion == "cuenta":
        form = CuentaPortalForm(request.POST)
        if form.is_valid():
            contrasena = contrasena_temporal()
            try:
                por_ligar = cuentas_portal.cuenta_por_ligar(cliente, form.cleaned_data["correo"])
                if por_ligar:
                    return render(request, "comercial/portal/cliente.html",
                                  _contexto_cliente(request, cliente, form_cuenta=form, por_ligar=por_ligar))
                cuenta = servicios.alta_cuenta_portal(cliente, request.user, contrasena=contrasena, **form.cleaned_data)
            except ValidationError as e:
                form.add_error(None, e)
            else:
                # La contraseña se muestra en esta respuesta y en ninguna otra.
                return render(request, "comercial/portal/cuenta_lista.html",
                              {"cuenta": cuenta, "contrasena": contrasena, "cliente": cliente})
        return render(request, "comercial/portal/cliente.html",
                      _contexto_cliente(request, cliente, form_cuenta=form), status=422)
    elif accion == "cuenta_ligar":
        try:
            enlace = cuentas_portal.ligar_cuenta_portal(cliente, request.user, request.POST.get("correo", ""))
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        else:
            aviso = "" if servicios.portal_activo(cliente) else " El portal de este cliente sigue deshabilitado."
            messages.success(request, f"La cuenta {enlace.usuario.username} quedó ligada a {cliente.nombre}.{aviso}")
    elif accion == "cuenta_activo":
        cuenta = get_object_or_404(CuentaPortal, pk=request.POST.get("cuenta") or 0, cliente=cliente)
        servicios.cambiar_cuenta_portal(cuenta, request.user, request.POST.get("activo") == "1")
        messages.success(request, f"La cuenta {cuenta.usuario.username} quedó {'activa' if cuenta.activo else 'desactivada'}.")
    elif accion == "pieza":
        form = PiezaPortalForm(request.POST)
        if form.is_valid():
            datos = dict(form.cleaned_data)
            pieza = servicios.guardar_pieza_portal(cliente, request.user, producto=datos.pop("producto"), datos=datos)
            messages.success(request, f"Se agregó {pieza.producto.codigo} al portal.")
        else:
            return render(request, "comercial/portal/cliente.html",
                          _contexto_cliente(request, cliente, form_pieza=form), status=422)
    elif accion == "pieza_quitar":
        pieza = get_object_or_404(PiezaPortal, pk=request.POST.get("pieza") or 0, cliente=cliente)
        servicios.guardar_pieza_portal(cliente, request.user, producto=pieza.producto, datos={"activo": False})
        messages.success(request, f"Se quitó {pieza.producto.codigo} del portal.")
    return redirect(destino)
