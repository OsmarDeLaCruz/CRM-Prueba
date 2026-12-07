"""Vistas de adjuntos: la página del objeto, subir, descargar (uno o todos en .zip), reemplazar y archivar.

Cada una pide el permiso del módulo (DJANGOM["ADJUNTOS_MODULO"], «adjuntos»: ver para abrir y descargar, editar
para lo demás), el mismo nivel en el módulo del modelo dueño (`servicios.llega_al_dueno`) y el objeto dueño visible
para el usuario (`permisos.obtener` / `permisos.exigir`): un archivo de un registro ajeno responde 404, igual que el
registro. Solo se adjunta a los modelos de
DJANGOM["ADJUNTOS_MODELOS"] («app_label.modelo»): sin esa lista, un usuario con permiso de editar podría colgar
archivos de cualquier modelo que pueda ver, incluidos los usuarios.
"""

import re
import tempfile
import zipfile
from functools import wraps

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste
from djangom.permisos.vistas import revisar
from djangom.web.vistas import errores_de, responder

from . import servicios
from .descarga import _privada, servir
from .forms import ReemplazarForm, SubirForm
from .models import Adjunto
from .servicios import modelo_permitido, modulo

ANCLA = "dm-adjuntos"


def con_permiso(nivel: str):
    """Como `permisos.requiere`, pero con el módulo que diga el ajuste al momento de la petición."""

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            respuesta = revisar(request, f"{modulo()}.{nivel}")
            return respuesta if respuesta is not None else vista(request, *args, **kwargs)

        return envoltura

    return decorador


def url_de(objeto) -> str:
    """La página de adjuntos del objeto."""
    ct = ContentType.objects.get_for_model(objeto)
    return reverse("djangom_adjuntos:objeto", args=[ct.pk, clave(objeto)])


def _dueno(request, ct_id: int, oid: str, nivel: str = "ver"):
    try:
        ct = ContentType.objects.get_for_id(ct_id)
    except ContentType.DoesNotExist:
        raise Http404("Registro no encontrado") from None
    modelo = modelo_permitido(ct)
    if modelo is None or not servicios.llega_al_dueno(request.user, modelo, nivel):
        raise Http404("Registro no encontrado")
    try:
        pk = modelo._meta.pk.to_python(oid)
    except ValidationError:
        raise Http404("Registro no encontrado") from None
    return permisos.obtener(request.user, modelo, pk=pk)


def _archivo_de(archivo) -> dict:
    """El archivo subido por la web como entrada de las acciones: va el objeto mismo, sin pasarlo a base64."""
    return {"nombre": archivo.name or "archivo", "tipo_mime": archivo.content_type or "", "archivo": archivo}


def _adjunto(request, pk: int, nivel: str = "ver") -> Adjunto:
    """El adjunto, si el usuario llega al módulo de su dueño y lo ve; si no, 404 (no se confirma que exista)."""
    adjunto = get_object_or_404(Adjunto.objects.select_related("content_type", "tipo"), pk=pk)
    modelo = modelo_permitido(adjunto.content_type)
    if modelo is None or not servicios.llega_al_dueno(request.user, modelo, nivel):
        raise Http404("Archivo no encontrado")
    dueno = adjunto.objeto
    if dueno is None:
        raise Http404("Archivo no encontrado")
    permisos.exigir(request.user, dueno)
    return adjunto


@require_safe
@con_permiso("ver")
def objeto(request, ct: int, oid: str):
    dueno = _dueno(request, ct, oid)
    contexto = {"objeto": dueno, "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html")}
    return render(request, "djangom/adjuntos/pagina.html", contexto)


@require_POST
@con_permiso("editar")
def subir(request, ct: int, oid: str):
    dueno = _dueno(request, ct, oid, "editar")
    destino = url_de(dueno)
    form = SubirForm(request.POST, request.FILES, tipos=servicios.tipos_para(dueno))
    if not form.is_valid():
        return responder(request, destino, errores_de(form), ok=False, ancla=ANCLA)
    datos = form.cleaned_data
    try:
        hecho = acciones.ejecutar(
            "adjuntos.subir_varios",
            request.user,
            {
                "objeto": servicios.ref_de(dueno),
                "archivos": [_archivo_de(f) for f in datos["archivos"]],
                "tipo": datos["tipo"].pk if datos["tipo"] else None,
                "vence": datos["vence"],
                "descripcion": datos["descripcion"],
            },
        )
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False, ancla=ANCLA)
    nuevos = hecho.valor
    mensaje = f"Se subió «{nuevos[0].nombre}»." if len(nuevos) == 1 else f"Se subieron {len(nuevos)} archivos."
    return responder(request, destino, mensaje, datos={"ids": [a.pk for a in nuevos]}, ancla=ANCLA)


@require_safe
@con_permiso("ver")
def descargar(request, pk: int):
    return servir(_adjunto(request, pk), descargar="descargar" in request.GET)


ZIP_EN_MEMORIA = 8 * 1024 * 1024
_PROHIBIDOS = re.compile(r'[<>:"|?*]')


def _nombre_en_zip(nombre: str, usados: set[str]) -> str:
    """El nombre del adjunto sin rutas ni `..` (servicios.nombre_seguro) y sin caracteres que Windows no admite;
    si ya está en el zip (sin distinguir mayúsculas, como macOS y Windows), « (2)», « (3)» antes de la extensión."""
    nombre = _PROHIBIDOS.sub("_", servicios.nombre_seguro(nombre))
    base, punto, extension = nombre.rpartition(".")
    if not punto or not base:
        base, extension = nombre, ""
    sufijo = f".{extension}" if extension else ""
    candidato, n = nombre, 1
    while candidato.lower() in usados:
        n += 1
        candidato = f"{base} ({n}){sufijo}"
    usados.add(candidato.lower())
    return candidato


def _fecha_local(momento):
    return timezone.localtime(momento) if timezone.is_aware(momento) else momento


@require_safe
@con_permiso("ver")
def descargar_zip(request, ct: int, oid: str):
    """Todos los documentos vigentes del objeto (versión actual, sin archivados) en un .zip (hatch-crm 2026-10-27).

    Se arma en un archivo temporal que pasa a disco arriba de 8 MB. Si la suma de tamaños pasa
    de DJANGOM["ADJUNTOS_ZIP_MAX_MB"] (200), o falta algún archivo en el storage, no se arma nada: vuelve al panel
    con el aviso. Cada archivo se lee con `archivo.open("rb")`, así sirve con storage local y con S3."""
    dueno = _dueno(request, ct, oid)
    revision = servicios.revision_zip(dueno)
    adjuntos = revision.adjuntos
    if not adjuntos:
        raise Http404("No hay documentos")
    destino = url_de(dueno)
    if revision.excede:
        mensaje = f"Los documentos pasan de {revision.tope_mb} MB juntos: descárgalos uno por uno."
        return responder(request, destino, mensaje, ok=False, ancla=ANCLA)
    if revision.faltan:
        mensaje = f"«{revision.faltan[0]}» ya no está en el servidor; no se armó el .zip."
        return responder(request, destino, mensaje, ok=False, ancla=ANCLA)
    temporal = tempfile.SpooledTemporaryFile(max_size=ZIP_EN_MEMORIA)
    usados: set[str] = set()
    try:
        with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED) as z:
            for adjunto in adjuntos:
                # Con la fecha de subida: sin ella, cada entrada queda fechada el 1 de enero de 1980.
                entrada = zipfile.ZipInfo(
                    _nombre_en_zip(adjunto.nombre, usados), date_time=_fecha_local(adjunto.subido_en).timetuple()[:6]
                )
                entrada.compress_type = zipfile.ZIP_DEFLATED
                with adjunto.archivo.open("rb") as origen, z.open(entrada, "w") as dentro:
                    while bloque := origen.read(1024 * 1024):
                        dentro.write(bloque)
    except OSError:
        # El archivo pudo desaparecer del storage entre la revisión de arriba y la lectura.
        temporal.close()
        return responder(request, destino, "Un documento ya no está en el servidor; no se armó el .zip.", ok=False,
                         ancla=ANCLA)  # fmt: skip
    temporal.seek(0)
    nombre = f"{_PROHIBIDOS.sub('_', servicios.nombre_seguro(str(dueno)))} - documentos.zip"
    return _privada(FileResponse(temporal, as_attachment=True, filename=nombre, content_type="application/zip"))


@require_POST
@con_permiso("editar")
def reemplazar(request, pk: int):
    anterior = _adjunto(request, pk, "editar")
    destino = url_de(anterior.objeto)
    form = ReemplazarForm(request.POST, request.FILES)
    if not form.is_valid():
        return responder(request, destino, errores_de(form), ok=False, ancla=ANCLA)
    try:
        hecho = acciones.ejecutar(
            "adjuntos.reemplazar",
            request.user,
            {
                "id": anterior.pk,
                "archivo": _archivo_de(form.cleaned_data["archivo"]),
                "vence": form.cleaned_data["vence"],
            },
        )
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False, ancla=ANCLA)
    nuevo = hecho.valor
    return responder(request, destino, f"«{nuevo.nombre}» es la versión {nuevo.version}.", ancla=ANCLA)


@require_POST
@con_permiso("editar")
def archivar(request, pk: int):
    adjunto = _adjunto(request, pk, "editar")
    destino = url_de(adjunto.objeto)
    try:
        acciones.ejecutar(
            "adjuntos.archivar", request.user, {"id": adjunto.pk, "nota": request.POST.get("nota", "")[:500]}
        )
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False, ancla=ANCLA)
    return responder(request, destino, f"Se archivó «{adjunto.nombre}».", ancla=ANCLA)
