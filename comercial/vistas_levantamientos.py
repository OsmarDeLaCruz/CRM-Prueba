"""Levantamientos (solicitud técnica de equipo de bombeo): listado, alta, detalle con sus secciones, estado, archivos,
enlace público, y el formulario público sin cuenta.

Ver pide «levantamientos.ver»; escribir, «levantamientos.editar». Ventas solo ve los suyos (vendedor): lo ajeno, 404.
Los archivos van a djangom.adjuntos con vistas propias, porque el módulo «adjuntos» de djangoM no está en la matriz
de roles de COEBSA y ventas debe poder subir y bajar las fotos de sus levantamientos.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom import formato, permisos
from djangom.adjuntos import descarga
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.auditoria import historial
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar

from nucleo.empresa import de_mis_empresas, empresa_por_defecto, filtrar_por_empresa
from nucleo.roles import puede_accion, solo_lo_propio

from . import servicios
from .forms_levantamientos import ArchivosForm, LevantamientoForm, NuevoLevantamientoForm, PublicoForm
from .models import EstadoLevantamiento, Levantamiento

L = EstadoLevantamiento
TONOS = {L.PENDIENTE: "aviso", L.EN_REVISION: "activo", L.LISTO: "bien", L.COTIZADO: "neutro", L.NO_VIABLE: "error"}
DIAS_ESPERA = 7
CAMPOS_BUSQUEDA = ("folio", "aplicacion", "fluido", "cliente__nombre", "cliente__nombre_comercial")
# Enlace público: límites más estrechos que los de adjuntos (sin cuenta, cualquiera con el enlace).
PUBLICO_MAX_MB = 10
PUBLICO_POR_ENVIO = 5
PUBLICO_MAX_ARCHIVOS = 40
PUBLICO_ENVIOS_HORA = 30
PUBLICO_MAX_PETICION = PUBLICO_POR_ENVIO * PUBLICO_MAX_MB * 1024 * 1024 + 1024 * 1024


def solo_propios(usuario, modulo: str = "levantamientos") -> bool:
    if usuario.is_superuser:
        return False
    rol = permisos.rol_de(usuario)
    return rol is not None and any(solo_lo_propio(p.clave, modulo) for p in rol.partes)


def visibles(usuario):
    qs = de_mis_empresas(Levantamiento.objects.select_related("cliente", "vendedor", "razon_social"), usuario)
    return qs.filter(vendedor=usuario) if solo_propios(usuario) else qs


def obtener(request, pk) -> Levantamiento:
    return get_object_or_404(visibles(request.user), pk=pk)


def url_o_nada(nombre: str, *args, consulta: str = "") -> str:
    try:
        return reverse(nombre, args=args) + (f"?{consulta}" if consulta else "")
    except NoReverseMatch:
        return ""


def _consulta_sin(request, quitar) -> str:
    q = request.GET.copy()
    for k in quitar:
        q.pop(k, None)
    return q.urlencode()


def filtrar(request, g=None):
    """(queryset, filtros, periodo, aviso, propio, base) de la consulta `g` (request.GET si no se da), con el alcance
    del usuario; la usan el listado y el contador de las vistas guardadas."""
    g = request.GET if g is None else g
    propio = solo_propios(request.user)
    f = {"q": (g.get("q") or "").strip()[:120], "estado": g.get("estado") if g.get("estado") in L.values else "",
         "vendedor": None if propio else id_entero(g.get("vendedor") or "")}  # fmt: skip
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    base = filtrar_por_empresa(visibles(request.user), request)
    qs = base
    if f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["vendedor"]:
        qs = qs.filter(vendedor_id=f["vendedor"])
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA).order_by("-fecha", "-pk")
    return qs, f, periodo, aviso, propio, base


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


def _vendedores():
    return [(str(u.pk), u.get_full_name() or u.get_username())
            for u in get_user_model().objects.filter(pk__in=Levantamiento.objects.values("vendedor"))]  # fmt: skip


class FiltrosLevantamientos(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    q = forms.CharField(label="Buscar", required=False)
    estado = forms.ChoiceField(label="Estado", choices=L.choices, required=False)
    vendedor = forms.ChoiceField(label="Vendedor", choices=_vendedores, required=False)

    def __init__(self, datos, *, propio: bool):
        super().__init__(datos)
        if propio:
            del self.fields["vendedor"]


@requiere("levantamientos.ver")
def listado(request):
    qs, f, periodo, aviso, propio, base = filtrar(request)
    qs = qs.prefetch_related(Prefetch("cotizaciones", queryset=_cotizaciones_de_otros_fuera(request.user)))
    pagina = paginar(request, qs, 25)
    hoy = timezone.localdate()
    filas = []
    for lev in pagina.object_list:
        dias = (hoy - timezone.localtime(lev.actualizado).date()).days if lev.estado == L.PENDIENTE else 0
        cot = next(iter(sorted(lev.cotizaciones.all(), key=lambda c: -c.pk)), None)
        filas.append({"lev": lev, "tono": TONOS.get(lev.estado, "neutro"), "dias": dias, "ambar": dias > DIAS_ESPERA,
                      "cotizacion": cot, "url_cotizacion": url_o_nada("comercial:cotizacion_detalle", cot.pk) if cot
                      else ""})  # fmt: skip
    vendedores = [] if propio else get_user_model().objects.filter(
        pk__in=base.values("vendedor")).order_by("first_name", "username")
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "comercial/levantamientos/listado.html", {
        "pagina": pagina, "filas": filas, "filtros": f, "estados": L.choices, "vendedores": vendedores,
        "periodo": periodo, "aviso_periodo": aviso, "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _consulta_sin(request, {"pagina"}), "dias_espera": DIAS_ESPERA,
        "hay_filtros": bool(f["q"] or f["estado"] or f["vendedor"]) or periodo is not None,
        "puede_crear": puede_accion(request.user, "levantamientos", "crear"),
        "form_filtros": FiltrosLevantamientos(request.GET, propio=propio),
    })  # fmt: skip


@requiere("levantamientos.editar")
def nuevo(request):
    if not puede_accion(request.user, "levantamientos", "crear"):
        return permisos.sin_permiso(request, modulo="levantamientos")
    form = NuevoLevantamientoForm(request.POST or None, initial={"razon_social": empresa_por_defecto(request)})
    if request.method == "POST" and form.is_valid():
        datos = {k: v for k, v in form.cleaned_data.items() if k != "razon_social"}
        try:
            lev = servicios.crear_levantamiento(request.user, razon_social=form.cleaned_data["razon_social"],
                                                datos=datos)  # fmt: skip
        except ValidationError as e:
            form.add_error(None, e)
        else:
            messages.success(request, f"Se creó el levantamiento {lev.folio}.")
            return redirect("comercial:levantamiento_detalle", lev.pk)
    return render(request, "comercial/levantamientos/nuevo.html", {"form": form})


def _cotizaciones_de_otros_fuera(usuario):
    from .models import Cotizacion, sin_autoguardadas_ajenas

    return sin_autoguardadas_ajenas(Cotizacion.objects.all(), usuario)


def _contexto_detalle(request, lev, form):
    puede_editar = permisos.puede(request.user, "levantamientos.editar")
    tipos = adjuntos.tipos_para(lev)
    archivos = list(adjuntos.adjuntos_de(lev).filter(actual=True).select_related("tipo", "subido_por")
                    .order_by("-subido_en"))  # fmt: skip
    cot = lev.cotizaciones.filter(pk__in=_cotizaciones_de_otros_fuera(request.user)).order_by("-pk").first()
    destinos = [(v, e) for v, e in L.choices if lev.puede_pasar_a(v)]
    enlace = request.build_absolute_uri(reverse("levantamiento_publico", args=[lev.token])) if lev.enlace_vigente else ""
    contexto = {
        "lev": lev, "form": form, "tono": TONOS.get(lev.estado, "neutro"), "puede_editar": puede_editar,
        "editable": puede_editar and lev.estado != L.COTIZADO, "destinos": destinos, "faltantes": lev.faltantes(),
        "archivos": archivos, "form_archivos": ArchivosForm(tipos=tipos, maximo=adjuntos.maximo_por_envio(),
                                                            max_mb=adjuntos.maximo_bytes() // 1024 // 1024),
        "enlace": enlace, "cotizacion": cot,
        "url_cotizacion": url_o_nada("comercial:cotizacion_detalle", cot.pk) if cot else "",
        "url_crear_cotizacion": url_o_nada("comercial:cotizacion_nueva", consulta=f"levantamiento={lev.pk}")
        if puede_accion(request.user, "cotizaciones", "crear") and lev.cliente_id else "",
        "registros": list(historial(lev)[:100]),
        "url_equipo_existente": _url_equipo_existente(request, lev),
    }  # fmt: skip
    contexto.update(_ficha(request, lev, contexto))
    return contexto


def _url_equipo_existente(request, lev) -> str:
    """«Registrar equipo existente»: un equipo en la base instalada del cliente, ligado a esta visita."""
    if not lev.cliente_id:
        return ""
    from operacion.vistas_base_instalada import puede_registrar

    if not puede_registrar(request.user, lev.cliente):
        return ""
    return url_o_nada("operacion:instalado_nuevo", lev.cliente_id, consulta=f"levantamiento={lev.pk}")


def _ficha(request, lev, contexto) -> dict:
    """Cabecera con etapas, el avance como acción primaria (en «listo», crear la cotización), línea de tiempo con
    historial y archivos, y las cotizaciones que salieron del levantamiento con el alcance de cotizaciones."""
    from djangom.ui.registro import Cabecera, Relacionado, eventos_de_historial

    from . import fichas
    from . import vistas_cotizaciones as vc

    registros = contexto["registros"]
    desde = fichas.estado_anterior(registros, "estado", L.NO_VIABLE) if lev.estado == L.NO_VIABLE else None
    url_cliente = url_o_nada("catalogos:cliente_detalle", lev.cliente_id) if lev.cliente_id else ""
    cab = Cabecera(
        titulo=f"Levantamiento {lev.folio}", estado=lev.get_estado_display(), estado_tono=fichas.tono(contexto["tono"]),
        subtitulo=" · ".join(x for x in (lev.razon_social.nombre_corto, lev.planta, lev.fluido) if x),
        icono=fichas.svg("visita"), claves=fichas.claves_levantamiento(lev, url_cliente),
        etapas=fichas.etapas_de_levantamiento(lev, desde),
    )  # fmt: skip
    eventos = eventos_de_historial(registros, {k: fichas.tono(v) for k, v in TONOS.items()})
    eventos += [fichas.evento_de_adjunto(a, reverse("comercial:levantamiento_archivo", args=[lev.pk, a.pk]))
                for a in contexto["archivos"]]  # fmt: skip
    avance = fichas.AVANCE_LEVANTAMIENTO.get(lev.estado)
    if not (contexto["puede_editar"] and any(v == avance for v, _ in contexto["destinos"])):
        avance = None
    relacionados = []
    if permisos.puede(request.user, "cotizaciones.ver"):
        cots = vc.visibles(request.user).filter(levantamiento=lev).order_by("-pk")
        filas = [(c.folio, vc.url_detalle(c), fichas.tono(vc.TONOS.get(c.estado)), c.get_estado_display(),
                  formato.dinero(c.venta.total, c.venta.moneda)) for c in cots[:5]]  # fmt: skip
        relacionados.append(Relacionado("Cotizaciones", filas, icono=fichas.svg("file"),
                                        cuenta=cots.count() if len(filas) == 5 else len(filas),
                                        vacio="Todavía no se cotiza."))  # fmt: skip
    return {"cab": cab, "miga": lev.folio, "eventos": eventos, "avance": avance, "avance_texto": L(avance).label if avance else "",
            "otros_destinos": [(v, e) for v, e in contexto["destinos"] if v != avance],
            "relacionados": relacionados}  # fmt: skip


@requiere("levantamientos.ver", editar="levantamientos.editar")
def detalle(request, pk):
    lev = obtener(request, pk)
    form = LevantamientoForm(request.POST or None, instance=lev)
    if request.method == "POST" and form.is_valid():
        try:
            servicios.guardar_levantamiento(lev, request.user, form.cleaned_data)
        except ValidationError as e:
            form.add_error(None, e)
        else:
            messages.success(request, f"Se guardó el levantamiento {lev.folio}.")
            return redirect("comercial:levantamiento_detalle", lev.pk)
    status = 422 if request.method == "POST" else 200
    return render(request, "comercial/levantamientos/detalle.html", _contexto_detalle(request, lev, form), status=status)


@require_POST
@requiere("levantamientos.editar")
def estado(request, pk):
    lev = obtener(request, pk)
    try:
        servicios.cambiar_estado_levantamiento(lev, request.user, request.POST.get("estado", ""))
    except (ValidationError, ValueError) as e:
        messages.error(request, " ".join(getattr(e, "messages", [str(e)])))
    else:
        messages.success(request, f"El levantamiento {lev.folio} cambió de estado.")
    return redirect("comercial:levantamiento_detalle", lev.pk)


@require_POST
@requiere("levantamientos.editar")
def enlace(request, pk):
    lev = obtener(request, pk)
    if request.POST.get("accion") == "revocar":
        servicios.revocar_enlace(lev, request.user)
        messages.success(request, "Se revocó el enlace: ya no sirve.")
    else:
        servicios.generar_enlace(lev, request.user)
        messages.success(request, "Se generó el enlace de 30 días. Cópialo y compártelo con el cliente.")
    return redirect(reverse("comercial:levantamiento_detalle", args=[lev.pk]) + "#enlace")


@require_POST
@requiere("levantamientos.editar")
def archivos_subir(request, pk):
    lev = obtener(request, pk)
    form = ArchivosForm(request.POST, request.FILES, tipos=adjuntos.tipos_para(lev),
                        maximo=adjuntos.maximo_por_envio(), max_mb=adjuntos.maximo_bytes() // 1024 // 1024)  # fmt: skip
    if form.is_valid():
        try:
            subidos = adjuntos.subir_varios(lev, form.cleaned_data["archivos"], request.user,
                                            tipo=form.cleaned_data["tipo"])  # fmt: skip
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        else:
            n = len(subidos)
            messages.success(request, f"Se subi{'eron' if n != 1 else 'ó'} {n} archivo{'s' if n != 1 else ''}.")
    else:
        messages.error(request, " ".join(e for errores in form.errors.values() for e in errores))
    return redirect(reverse("comercial:levantamiento_detalle", args=[lev.pk]) + "#archivos")


def _adjunto(request, pk, apk) -> Adjunto:
    lev = obtener(request, pk)
    ct = ContentType.objects.get_for_model(Levantamiento)
    return get_object_or_404(Adjunto, pk=apk, content_type=ct, object_id=str(lev.pk), archivado=False)


@requiere("levantamientos.ver")
def archivo(request, pk, apk):
    return descarga.servir(_adjunto(request, pk, apk), descargar=request.GET.get("descargar") == "1")


@require_POST
@requiere("levantamientos.editar")
def archivo_archivar(request, pk, apk):
    adjunto = _adjunto(request, pk, apk)
    adjuntos.archivar(adjunto, request.user)
    messages.success(request, f"Se quitó «{adjunto.nombre}».")
    return redirect(reverse("comercial:levantamiento_detalle", args=[pk]) + "#archivos")


# Formulario público


def _abuso(request, token: str) -> bool:
    """Tope de envíos por enlace y dirección en una hora (cache de Django)."""
    llave = f"coebsa:lev-publico:{token[:16]}:{request.META.get('REMOTE_ADDR', '')}"
    cache.add(llave, 0, timeout=3600)
    try:
        return cache.incr(llave) > PUBLICO_ENVIOS_HORA
    except ValueError:
        return False


@login_not_required
def publico(request, token):
    lev = servicios.levantamiento_publico(token)
    if lev is None:
        return render(request, "comercial/levantamientos/publico_no_disponible.html", status=404)
    if request.method == "POST":
        if int(request.META.get("CONTENT_LENGTH") or 0) > PUBLICO_MAX_PETICION:
            return render(request, "comercial/levantamientos/publico_no_disponible.html",
                          {"motivo": f"El envío pesa demasiado: sube a lo más {PUBLICO_POR_ENVIO} archivos de "
                                     f"{PUBLICO_MAX_MB} MB."}, status=413)  # fmt: skip
        if _abuso(request, token):
            return render(request, "comercial/levantamientos/publico_no_disponible.html",
                          {"motivo": "Recibimos demasiados envíos de este enlace. Intenta de nuevo en una hora."},
                          status=429)  # fmt: skip
    form = PublicoForm(request.POST or None, instance=lev)
    tipos = adjuntos.tipos_para(lev)
    con_archivos = request.method == "POST" and request.FILES.getlist("archivos")
    form_archivos = ArchivosForm(request.POST if con_archivos else None, request.FILES if con_archivos else None,
                                 tipos=tipos, maximo=PUBLICO_POR_ENVIO, max_mb=PUBLICO_MAX_MB)  # fmt: skip
    if request.method == "POST":
        enviar = request.POST.get("accion") == "enviar"
        ya = adjuntos.adjuntos_de(lev).count()
        valido = form.is_valid() and (not con_archivos or form_archivos.is_valid())
        if valido and con_archivos and ya + len(form_archivos.cleaned_data["archivos"]) > PUBLICO_MAX_ARCHIVOS:
            form_archivos.add_error("archivos", f"Este levantamiento ya tiene el máximo de {PUBLICO_MAX_ARCHIVOS} archivos.")
            valido = False
        if valido:
            try:
                if con_archivos:
                    adjuntos.subir_varios(lev, form_archivos.cleaned_data["archivos"], None,
                                          tipo=form_archivos.cleaned_data["tipo"])  # fmt: skip
                servicios.guardar_publico(token, form.cleaned_data, enviar=enviar)
            except ValidationError as e:
                form.add_error(None, e)
            else:
                if enviar:
                    return render(request, "comercial/levantamientos/publico_enviado.html", {"lev": lev})
                messages.success(request, "Avance guardado. Puedes volver al enlace y continuar después.")
                return redirect("levantamiento_publico", token)
    archivos = adjuntos.adjuntos_de(lev).filter(actual=True).select_related("tipo").order_by("-subido_en")
    return render(request, "comercial/levantamientos/publico.html", {
        "lev": lev, "form": form, "form_archivos": form_archivos, "archivos": archivos,
        "vence": lev.token_expira, "dias": (lev.token_expira - timezone.localdate()).days,
    }, status=422 if request.method == "POST" else 200)  # fmt: skip

