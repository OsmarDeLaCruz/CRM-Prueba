"""Acciones de adjuntos: lo que una persona hace en el panel «Documentos» de un registro, para que un agente lo haga
igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: subir_varios, subir, reemplazar y archivar. Subir y reemplazar escriben en el storage, que no se revierte con la
base: son `externa` y no se simulan (archivar solo toca la base). Las vistas las llaman por `acciones.ejecutar`.

Un archivo llega de dos maneras: un agente manda `contenido` en base64 (con el tope de ADJUNTOS_MAX_MB, y el tipo real
se detecta por los bytes en servicios.revisar, no por lo que declare); la vista web pasa el archivo subido tal cual
en `archivo`, que no existe en el esquema JSON, para no copiar hasta 200 MB por petición. Todo archivo es contenido de
terceros y marca el contexto como contaminado.

Lectura: expediente, listar (lo que pinta el panel), versiones, detalle, descargar y descargar_zip. Las dos últimas
devuelven metadatos y la URL firmada o la ruta protegida, nunca los bytes: el archivo lo sirve la vista.

El dueño de los archivos viaja como «app.modelo:pk» (servicios.ref_de), solo de los modelos de ADJUNTOS_MODELOS.
"""

import base64
import binascii
import hashlib
from datetime import date
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.urls import reverse
from pydantic import Field, field_serializer, model_validator
from pydantic.json_schema import SkipJsonSchema

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste

from . import descarga, servicios
from .models import Adjunto, TipoDocumento
from .templatetags.djangom_adjuntos import panel_de

# El módulo de permisos se lee al cargar las acciones: ADJUNTOS_MODULO es de settings, no cambia en ejecución.
# shortcut: las vistas lo leen en cada petición (con_permiso); si un proyecto lo cambia en caliente, las acciones
# siguen con el valor del arranque. Mejorarlo si el ejecutor admite un permiso calculado.
VER = f"{servicios.modulo()}.ver"
EDITAR = f"{servicios.modulo()}.editar"
TOPE = 200

SIN_ACCION = {
    "extension_de": "texto de presentación: va como `extension` en cada adjunto que devuelven las lecturas",
    "extensiones_permitidas": "va como `limites.extensiones` en adjuntos.listar",
    "maximo_bytes": "regla interna de la subida; adjuntos.listar la da como `limites.max_mb`",
    "maximo_por_envio": "regla interna de subir_varios; adjuntos.listar la da como `limites.max_por_envio`",
    "modelo_permitido": "regla interna: un modelo fuera de ADJUNTOS_MODELOS responde «no encontrado» en toda acción",
    "modulo": "lo usa el permiso de las acciones",
    "modulo_del_dueno": "regla interna: la usa llega_al_dueno",
    "llega_al_dueno": "regla interna: sin el módulo del dueño, toda acción responde «no encontrado»",
    "ref_de": "formato de la referencia: las lecturas ya devuelven `objeto.ref`",
    "nombre_seguro": "regla interna de la revisión del archivo",
    "sha256_de": "regla interna de la revisión del archivo; sale como `sha256` en adjuntos.detalle",
    "revisar": "la llaman subir_varios, subir y reemplazar antes de guardar",
    "tipos_para": "lo devuelve adjuntos.expediente (`filas[].tipo`): los ids valen como `tipo` al subir",
    "adjuntos_de": "bloque de consulta: adjuntos.listar y adjuntos.descargar_zip",
    "revision_zip": "bloque de consulta de adjuntos.descargar_zip",
    "expediente": "lo devuelve adjuntos.expediente",
    "versiones": "lo devuelve adjuntos.versiones",
}


def _dueno(usuario, ref: str, nivel: str = "ver"):
    """El dueño de «app.modelo:pk» si su modelo admite adjuntos y el usuario lo ve; si no, Http404 (no se confirma
    que exista)."""
    etiqueta, _, pk = str(ref or "").partition(":")
    app_label, _, modelo = etiqueta.partition(".")
    if not (app_label and modelo and pk) or len(pk) > 64:
        raise Http404("Registro no encontrado")
    try:
        tipo = ContentType.objects.get_by_natural_key(app_label, modelo)
    except ContentType.DoesNotExist:
        raise Http404("Registro no encontrado") from None
    clase = servicios.modelo_permitido(tipo)
    if clase is None or not servicios.llega_al_dueno(usuario, clase, nivel):
        raise Http404("Registro no encontrado")
    try:
        return permisos.obtener(usuario, clase, pk=clase._meta.pk.to_python(pk))
    except (ValidationError, ValueError):
        raise Http404("Registro no encontrado") from None


def _del_dueno(usuario, adjunto: Adjunto, nivel: str = "ver") -> Adjunto:
    """El adjunto, si el usuario llega al módulo de su dueño y lo ve: Adjunto no tiene alcance propio, lo hereda del
    registro."""
    clase = servicios.modelo_permitido(adjunto.content_type)
    if clase is None or not servicios.llega_al_dueno(usuario, clase, nivel) or adjunto.objeto is None:
        raise Http404("Archivo no encontrado")
    permisos.exigir(usuario, adjunto.objeto)
    return adjunto


def _persona(usuario) -> dict | None:
    if usuario is None:
        return None
    return {"id": usuario.pk, "nombre": usuario.get_full_name() or usuario.get_username()}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def resumen(adjunto: Adjunto) -> dict:
    """Un archivo como lo pinta el panel (del_objeto.html)."""
    tipo = adjunto.content_type
    return {
        "id": adjunto.pk,
        "nombre": adjunto.nombre,
        "extension": adjunto.extension,
        "documento": {"id": adjunto.tipo_id, "nombre": adjunto.tipo.nombre} if adjunto.tipo_id else None,
        "version": adjunto.version,
        "actual": adjunto.actual,
        "archivado": adjunto.archivado,
        "mime": adjunto.mime,
        "tamano": adjunto.tamano,
        "descripcion": adjunto.descripcion,
        "subido_en": _momento(adjunto.subido_en),
        "subido_por": _persona(adjunto.subido_por),
        "vence": _momento(adjunto.vence),
        "vencido": adjunto.vencido(),
        "objeto": f"{tipo.app_label}.{tipo.model}:{adjunto.object_id}",
    }


def _texto_de(objeto) -> dict:
    return {"ref": servicios.ref_de(objeto), "texto": str(objeto)}


class ArchivoIn(Entrada):
    """Un archivo: `contenido` en base64. `tipo_mime` es lo que el emisor declara; el real sale de los bytes."""

    nombre: str = Field(min_length=1, max_length=1024, description="Nombre con extensión: «acta.pdf».")
    tipo_mime: str = Field("", max_length=255, description="Tipo declarado; solo informativo.")
    contenido: str = Field("", description="Bytes del archivo en base64, hasta ADJUNTOS_MAX_MB.")
    # Solo la vista web: el archivo subido, sin base64. Fuera del esquema y de la bitácora.
    archivo: SkipJsonSchema[Any] = Field(None, exclude=True)

    @model_validator(mode="after")
    def _uno_solo(self):
        if self.archivo is not None:
            if self.contenido or not hasattr(self.archivo, "read"):
                raise ValueError("Manda el archivo en `contenido`, en base64.")
            return self
        if not self.contenido:
            raise ValueError("Falta `contenido` (base64).")
        # 4 caracteres por cada 3 bytes, más el relleno: se corta antes de decodificar algo enorme.
        if len(self.contenido) > servicios.maximo_bytes() * 4 // 3 + 4:
            raise ValueError(f"«{self.nombre}» pesa más de {ajuste('ADJUNTOS_MAX_MB', 20)} MB.")
        return self

    @field_serializer("contenido", when_used="json")
    def _huella(self, valor: str) -> str:
        """La bitácora guarda la huella, no megas de base64; así una clave de idempotencia reusada con otro archivo
        sigue dando conflicto."""
        return f"sha256:{hashlib.sha256(valor.encode()).hexdigest()}" if valor else ""


def _archivo(datos: ArchivoIn):
    if datos.archivo is not None:
        return datos.archivo
    try:
        bytes_ = base64.b64decode(datos.contenido, validate=True)
    except (binascii.Error, ValueError):
        raise ValidationError({"archivos": f"«{datos.nombre}»: el contenido no es base64 válido."}) from None
    return SimpleUploadedFile(datos.nombre, bytes_, content_type=datos.tipo_mime or "application/octet-stream")


def _tipo(objeto, pk: int | None) -> TipoDocumento | None:
    if pk is None:
        return None
    tipo = servicios.tipos_para(objeto).filter(pk=pk).first()
    if tipo is None:
        raise ValidationError({"tipo": "Ese documento no existe o no aplica a este registro."})
    return tipo


class SubirVariosIn(Entrada):
    objeto: str = Field(min_length=1, max_length=200, description="Dueño de los archivos, «app.modelo:pk».")
    archivos: list[ArchivoIn] = Field(min_length=1, description="Todos o ninguno; a lo más ADJUNTOS_MAX_POR_ENVIO.")
    tipo: int | None = Field(None, description="Id de un documento de adjuntos.expediente (`filas[].tipo.id`).")
    vence: date | None = None
    descripcion: str = Field("", max_length=255)


@accion("adjuntos.subir_varios", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=SubirVariosIn, externa=True,
        evento="adjuntos.subidos", servicio=servicios.subir_varios)  # fmt: skip
def subir_varios(usuario, datos: SubirVariosIn):
    """Sube varios archivos a un registro, todos o ninguno. Se revisan por su contenido: un ejecutable, un HTML
    disfrazado de PDF o un SVG con código se rechazan."""
    contexto.contaminar()
    objeto = _dueno(usuario, datos.objeto, "editar")
    if len(datos.archivos) > servicios.maximo_por_envio():
        raise servicios.ArchivoRechazado(
            f"Sube a lo más {servicios.maximo_por_envio()} archivos a la vez.", code="cantidad"
        )
    return servicios.subir_varios(
        objeto,
        [_archivo(a) for a in datos.archivos],
        usuario,
        tipo=_tipo(objeto, datos.tipo),
        vence=datos.vence,
        descripcion=datos.descripcion,
    )


class SubirIn(Entrada):
    objeto: str = Field(min_length=1, max_length=200, description="Dueño del archivo, «app.modelo:pk».")
    archivo: ArchivoIn
    tipo: int | None = Field(None, description="Id de un documento de adjuntos.expediente (`filas[].tipo.id`).")
    vence: date | None = None
    descripcion: str = Field("", max_length=255)


@accion("adjuntos.subir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=SubirIn, externa=True,
        evento="adjuntos.subido", servicio=servicios.subir)  # fmt: skip
def subir(usuario, datos: SubirIn):
    """Sube un archivo a un registro. Sin `vence`, lo da la vigencia del documento si la tiene."""
    contexto.contaminar()
    objeto = _dueno(usuario, datos.objeto, "editar")
    return servicios.subir(
        objeto, _archivo(datos.archivo), usuario, tipo=_tipo(objeto, datos.tipo), vence=datos.vence,
        descripcion=datos.descripcion,
    )  # fmt: skip


class ReemplazarIn(Entrada):
    id: int
    archivo: ArchivoIn
    vence: date | None = None
    descripcion: str | None = Field(None, max_length=255, description="Sin ella se conserva la de la versión anterior.")


@accion("adjuntos.reemplazar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReemplazarIn, modelo=Adjunto,
        externa=True, evento="adjuntos.reemplazado", servicio=servicios.reemplazar)  # fmt: skip
def reemplazar(usuario, adjunto: Adjunto, datos: ReemplazarIn):
    """Sube una nueva versión del documento; la anterior se conserva. Solo se reemplaza la versión vigente de un
    documento sin archivar."""
    contexto.contaminar()
    _del_dueno(usuario, adjunto, "editar")
    return servicios.reemplazar(
        adjunto, _archivo(datos.archivo), usuario, vence=datos.vence, descripcion=datos.descripcion
    )


class ArchivarIn(Entrada):
    id: int
    nota: str = Field("", max_length=500)


@accion("adjuntos.archivar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=ArchivarIn, modelo=Adjunto,
        evento="adjuntos.archivado", servicio=servicios.archivar)  # fmt: skip
def archivar(usuario, adjunto: Adjunto, datos: ArchivarIn):
    """Saca el documento (todas sus versiones) de la lista y del expediente. No borra el archivo: sigue en el
    storage y en la bitácora."""
    _del_dueno(usuario, adjunto, "editar")
    return servicios.archivar(adjunto, usuario, nota=datos.nota)


class ObjetoIn(Entrada):
    objeto: str = Field(min_length=1, max_length=200, description="Registro, «app.modelo:pk».")


@accion("adjuntos.expediente", permiso=VER, efecto=Efecto.LEE, entrada=ObjetoIn, servicio=servicios.expediente)
def expediente(usuario, datos: ObjetoIn):
    """Los documentos que pide el registro y el estado de cada uno: entregado, vencido, falta u opcional. Los `id` de
    `filas[].tipo` son los que acepta `tipo` al subir."""
    objeto = _dueno(usuario, datos.objeto)
    exp = servicios.expediente(objeto)
    return {
        "objeto": _texto_de(objeto),
        "completo": exp.completo,
        "requeridos": len(exp.requeridos),
        "presentes": len(exp.presentes),
        "faltantes": [f.tipo.nombre for f in exp.faltantes],
        "vencidos": [f.tipo.nombre for f in exp.vencidos],
        "filas": [
            {
                "tipo": {"id": f.tipo.pk, "nombre": f.tipo.nombre, "requerido": f.requerido},
                "estado": f.estado,
                "etiqueta": f.etiqueta,
                "adjunto": resumen(f.adjunto) if f.adjunto else None,
            }
            for f in exp.filas
        ],
    }


class ListarIn(PaginaIn):
    objeto: str = Field(min_length=1, max_length=200, description="Registro, «app.modelo:pk».")
    limite: int = Field(100, ge=1, le=TOPE, description="Documentos por página.")


@accion("adjuntos.listar", permiso=VER, efecto=Efecto.LEE, entrada=ListarIn, version=2)
def listar(usuario, datos: ListarIn):
    """Los archivos del registro como los lista el panel: cada documento con su versión vigente y las anteriores,
    sin los archivados, del más nuevo al más viejo. `limites` dice qué se acepta al subir."""
    objeto = _dueno(usuario, datos.objeto)
    panel = panel_de(objeto, usuario)
    documentos, pagina = paginar(panel.documentos, datos)
    return {
        "objeto": _texto_de(objeto),
        "documentos": [
            {"actual": resumen(d.actual), "anteriores": [resumen(v) for v in d.anteriores]} for d in documentos
        ],
        **pagina,
        "limites": {
            "extensiones": servicios.extensiones_permitidas(),
            "max_mb": ajuste("ADJUNTOS_MAX_MB", 20),
            "max_por_envio": servicios.maximo_por_envio(),
        },
    }


class AdjuntoIn(Entrada):
    id: int


class VersionesIn(AdjuntoIn, PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("adjuntos.versiones", permiso=VER, efecto=Efecto.LEE, entrada=VersionesIn, modelo=Adjunto,
        servicio=servicios.versiones, version=2)  # fmt: skip
def versiones(usuario, adjunto: Adjunto, datos: VersionesIn):
    """Todas las versiones del documento al que pertenece el archivo, de la más nueva a la primera."""
    _del_dueno(usuario, adjunto)
    qs = servicios.versiones(adjunto).select_related("tipo", "subido_por", "content_type")
    filas, pagina = paginar(qs, datos)
    return {"versiones": [resumen(a) for a in filas], **pagina}


@accion("adjuntos.detalle", permiso=VER, efecto=Efecto.LEE, entrada=AdjuntoIn, modelo=Adjunto)
def detalle(usuario, adjunto: Adjunto, datos: AdjuntoIn):
    """Un archivo con su huella, lo que reemplaza y lo que lo reemplazó."""
    _del_dueno(usuario, adjunto)
    reemplazado_por = Adjunto.objects.filter(reemplaza=adjunto).values_list("pk", flat=True).first()
    return {
        **resumen(adjunto),
        "sha256": adjunto.sha256,
        "grupo": str(adjunto.grupo),
        "reemplaza": adjunto.reemplaza_id,
        "reemplazado_por": reemplazado_por,
        "archivado_en": _momento(adjunto.archivado_en),
    }


@accion("adjuntos.descargar", permiso=VER, efecto=Efecto.LEE, entrada=AdjuntoIn, modelo=Adjunto)
def descargar(usuario, adjunto: Adjunto, datos: AdjuntoIn):
    """Cómo bajar un archivo, sin los bytes: `url_firmada` si el storage firma (caduca en `caduca_seg`) y `ruta`, la
    descarga protegida del CRM, que pide sesión. `disponible` es falso si el archivo ya no está en el storage."""
    _del_dueno(usuario, adjunto)
    disponible = bool(adjunto.archivo) and adjunto.archivo.storage.exists(adjunto.archivo.name)
    url = descarga.url_firmada(adjunto, en_linea=False) if disponible else None
    return {
        "id": adjunto.pk,
        "nombre": adjunto.nombre,
        "mime": adjunto.mime,
        "tamano": adjunto.tamano,
        "disponible": disponible,
        "url_firmada": url,
        "caduca_seg": int(ajuste("ADJUNTOS_URL_FIRMADA_SEG", 120)) if url else None,
        "ruta": reverse("djangom_adjuntos:descargar", args=[adjunto.pk]) + "?descargar=1",
    }


@accion("adjuntos.descargar_zip", permiso=VER, efecto=Efecto.LEE, entrada=ObjetoIn)
def descargar_zip(usuario, datos: ObjetoIn):
    """El .zip de «Descargar todos», sin los bytes: qué documentos entran (los vigentes, sin archivados), si se puede
    armar (`listo`; si no, `motivo`) y la `ruta` protegida que lo sirve."""
    objeto = _dueno(usuario, datos.objeto)
    revision = servicios.revision_zip(objeto)
    motivo = None
    if not revision.adjuntos:
        motivo = "No hay documentos."
    elif revision.excede:
        motivo = f"Los documentos pasan de {revision.tope_mb} MB juntos: se descargan uno por uno."
    elif revision.faltan:
        motivo = f"«{revision.faltan[0]}» ya no está en el servidor."
    tipo = ContentType.objects.get_for_model(objeto)
    return {
        "objeto": _texto_de(objeto),
        "documentos": [{"id": a.pk, "nombre": a.nombre, "tamano": a.tamano} for a in revision.adjuntos],
        "total_bytes": sum(a.tamano for a in revision.adjuntos),
        "tope_mb": revision.tope_mb,
        "listo": motivo is None,
        "motivo": motivo,
        "ruta": reverse("djangom_adjuntos:zip", args=[tipo.pk, clave(objeto)]),
    }
