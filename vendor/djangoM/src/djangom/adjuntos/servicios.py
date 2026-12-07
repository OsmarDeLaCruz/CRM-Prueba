"""Escritura y lectura de adjuntos: subir, reemplazar, archivar y el expediente de un objeto. Todo auditado.

    from djangom.adjuntos import servicios as adjuntos
    adjunto = adjuntos.subir(empresa, request.FILES["archivo"], request.user, tipo=acta)
    nuevo = adjuntos.reemplazar(adjunto, otro_archivo, request.user)       # la versión anterior se conserva
    adjuntos.archivar(nuevo, request.user, nota="Se subió por error")
    exp = adjuntos.expediente(empresa)      # exp.faltantes, exp.vencidos, exp.completo

Cada archivo se revisa antes de guardarse (revisar): extensión permitida (global y del tipo), tamaño máximo, que no
esté vacío y que su contenido corresponda a su extensión (djangom.adjuntos.firmas). Un «PDF» que por dentro es HTML,
un ejecutable o un SVG con código se rechazan aunque la extensión esté permitida.

El archivo se escribe en el storage antes de la transacción (S3 no participa de ella); si la transacción falla, se
borra para no dejar huérfanos (cimejal `_guardar_archivos`).
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.module_loading import import_string

from djangom.auditoria import Evento, registrar
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste

from . import firmas
from .models import Adjunto, TipoDocumento

EXTENSIONES = ["pdf", "jpg", "jpeg", "png", "gif", "webp", "heic", "doc", "docx", "xls", "xlsx", "csv", "txt", "zip"]
ORIGEN = "adjuntos"


class ArchivoRechazado(ValidationError):
    """El archivo no se guarda: el mensaje dice por qué y es para la persona que lo subió."""


# --- Revisión del archivo ------------------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def nombre_seguro(nombre: str) -> str:
    """El nombre que se muestra y con que se descarga: solo el último tramo de la ruta («../../etc/x.pdf» → «x.pdf»;
    Windows manda «C:\\fakepath\\x.pdf»), en NFC (macOS manda la «é» partida en dos), sin caracteres de control y de
    hasta 255 conservando la extensión (cimejal `_nombre_original`). En el storage nunca se usa: ver ruta_adjunto."""
    nombre = unicodedata.normalize("NFC", str(nombre or ""))
    nombre = re.split(r"[\\/]", nombre)[-1]
    nombre = _CONTROL.sub("", nombre).strip().strip(".").strip()
    if not nombre:
        return "archivo"
    if len(nombre) <= 255:
        return nombre
    base, punto, ext = nombre.rpartition(".")
    return f"{base[: 254 - len(ext)]}.{ext}" if punto and len(ext) <= 10 else nombre[:255]


def extension_de(nombre: str) -> str:
    _, punto, ext = nombre.rpartition(".")
    return ext.lower() if punto else ""


def extensiones_permitidas(tipo: TipoDocumento | None = None) -> list[str]:
    """Las de DJANGOM["ADJUNTOS_EXTENSIONES"]; si el tipo pide algunas, solo las que estén en las dos listas."""
    globales = [e.lower().lstrip(".") for e in ajuste("ADJUNTOS_EXTENSIONES", EXTENSIONES)]
    if tipo is not None and tipo.lista_extensiones:
        return [e for e in globales if e in tipo.lista_extensiones]
    return globales


def maximo_bytes() -> int:
    return int(ajuste("ADJUNTOS_MAX_MB", 20) * 1024 * 1024)


def maximo_por_envio() -> int:
    return int(ajuste("ADJUNTOS_MAX_POR_ENVIO", 10))


def modulo() -> str:
    """La clave del módulo de permisos, leída al momento de la petición."""
    return ajuste("ADJUNTOS_MODULO", "adjuntos")


def modelo_permitido(content_type: ContentType):
    """La clase del modelo si DJANGOM["ADJUNTOS_MODELOS"] lo admite; si no, None."""
    permitidos = {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}
    if f"{content_type.app_label}.{content_type.model}" not in permitidos:
        return None
    return content_type.model_class()


def modulo_del_dueno(modelo) -> str | None:
    """El módulo de permisos que administra al modelo dueño: DJANGOM["ADJUNTOS_MODULO_POR_MODELO"] («app.modelo» ->
    clave) y, si no lo nombra, el que lo declaró en `permisos.registrar_modulo(..., modelos=)`. None si ninguno."""
    from djangom import permisos

    llave = modelo._meta.concrete_model._meta.label_lower
    propios = {str(k).lower(): v for k, v in ajuste("ADJUNTOS_MODULO_POR_MODELO", {}).items()}
    if llave in propios:
        return propios[llave] or None
    return permisos.modulo_del_modelo(modelo)


def llega_al_dueno(usuario, modelo, nivel: str) -> bool:
    """¿El usuario tiene `nivel` en el módulo del modelo dueño? Ver la fila no basta: un modelo sin alcance deja ver
    todas sus filas, y con solo «adjuntos.ver» un rol sin el módulo de proveedores bajaba sus archivos (T1-01, coebsa
    01e8e2f). Sin módulo resoluble, solo el administrador."""
    from djangom import permisos

    if permisos.es_admin(usuario):
        return True
    clave_modulo = modulo_del_dueno(modelo)
    return clave_modulo is not None and permisos.puede(usuario, clave_modulo, nivel)


def ref_de(objeto) -> str:
    """«app.modelo:pk», la referencia con que un agente nombra al dueño de los archivos."""
    tipo = ContentType.objects.get_for_model(objeto)
    return f"{tipo.app_label}.{tipo.model}:{clave(objeto)}"


def sha256_de(archivo) -> str:
    archivo.seek(0)
    h = hashlib.sha256()
    for bloque in archivo.chunks() if hasattr(archivo, "chunks") else iter(lambda: archivo.read(1 << 20), b""):
        h.update(bloque)
    archivo.seek(0)
    return h.hexdigest()


@dataclass(frozen=True)
class Revisado:
    """Lo que se sabe de un archivo que pasó la revisión."""

    archivo: object
    nombre: str
    extension: str
    mime: str
    tamano: int
    sha256: str


def revisar(archivo, tipo: TipoDocumento | None = None) -> Revisado:
    """Revisa un archivo subido; ArchivoRechazado con el motivo si no se acepta."""
    nombre = nombre_seguro(getattr(archivo, "name", ""))
    ext = extension_de(nombre)
    permitidas = extensiones_permitidas(tipo)
    if ext not in permitidas:
        donde = f" para «{tipo.nombre}»" if tipo is not None and tipo.lista_extensiones else ""
        raise ArchivoRechazado(
            f"«{nombre}»: tipo de archivo no permitido{donde}. Se aceptan {', '.join(permitidas)}.", code="extension"
        )
    tamano = archivo.size or 0
    if tamano == 0:
        raise ArchivoRechazado(f"«{nombre}» está vacío.", code="vacio")
    if tamano > maximo_bytes():
        raise ArchivoRechazado(f"«{nombre}» pesa más de {ajuste('ADJUNTOS_MAX_MB', 20)} MB.", code="tamano")
    clase = firmas.detectar(archivo)
    if clase in firmas.PELIGROSOS:
        raise ArchivoRechazado(f"«{nombre}» {firmas.PELIGROSOS[clase]}: no se acepta.", code="contenido")
    mime = firmas.mime_de(clase, ext)
    if mime is None:
        raise ArchivoRechazado(f"«{nombre}»: el contenido no corresponde a un archivo .{ext}.", code="contenido")
    return Revisado(archivo, nombre, ext, mime, tamano, sha256_de(archivo))


# --- Qué documentos pide un objeto ---------------------------------------------------------------------------


def tipos_para(objeto):
    """Tipos activos que aplican al objeto: los de su modelo y los que no dicen modelo, pasados por
    DJANGOM["ADJUNTOS_TIPOS_PARA"] (función o ruta «app.modulo.funcion»: (objeto, queryset) → queryset) si el proyecto
    filtra más fino (cimejal: solo persona moral, solo persona física)."""
    ct = ContentType.objects.get_for_model(objeto)
    ids = TipoDocumento.objects.filter(Q(modelos=ct) | Q(modelos__isnull=True)).values("pk")
    qs = TipoDocumento.objects.filter(activo=True, pk__in=ids)
    filtro = ajuste("ADJUNTOS_TIPOS_PARA", None)
    if filtro:
        qs = (import_string(filtro) if isinstance(filtro, str) else filtro)(objeto, qs)
    return qs


def adjuntos_de(objeto, archivados: bool = False):
    """Todas las versiones de los adjuntos del objeto, del más reciente al más viejo (sin archivados)."""
    qs = Adjunto.objects.filter(content_type=ContentType.objects.get_for_model(objeto), object_id=clave(objeto))
    return qs if archivados else qs.filter(archivado=False)


def versiones(adjunto: Adjunto):
    """Las versiones del documento, de la más nueva a la primera."""
    return Adjunto.objects.filter(grupo=adjunto.grupo).order_by("-version")


@dataclass
class RevisionZip:
    """Lo que se sabe antes de armar el .zip: los vigentes, si pasan del tope y cuáles faltan en el storage."""

    adjuntos: list[Adjunto]
    tope_mb: int
    excede: bool
    faltan: list[str]


def revision_zip(objeto) -> RevisionZip:
    """Los documentos vigentes del objeto (versión actual, sin archivados) y si el .zip se puede armar. Los que
    faltan en el storage solo se buscan si la suma cabe: el storage puede ser remoto."""
    adjuntos = list(adjuntos_de(objeto).filter(actual=True).order_by("subido_en", "pk"))
    tope_mb = ajuste("ADJUNTOS_ZIP_MAX_MB", 200)
    excede = sum(a.tamano for a in adjuntos) > tope_mb * 1024 * 1024
    faltan = (
        [] if excede else [a.nombre for a in adjuntos if not a.archivo or not a.archivo.storage.exists(a.archivo.name)]
    )
    return RevisionZip(adjuntos, tope_mb, excede, faltan)


# --- Escritura -----------------------------------------------------------------------------------------------


def _usuario(usuario):
    return usuario if usuario is not None and getattr(usuario, "is_authenticated", False) else None


def _vence(tipo: TipoDocumento | None, vence: date | None) -> date | None:
    if vence is not None or tipo is None or not tipo.vigencia_dias:
        return vence
    return timezone.localdate() + timedelta(days=tipo.vigencia_dias)


def _escribir(revisados: list[Revisado]) -> list[Adjunto]:
    """Escribe los archivos en el storage (fuera de la transacción) en Adjuntos sin guardar."""
    nuevos = []
    try:
        for r in revisados:
            adjunto = Adjunto(nombre=r.nombre, tamano=r.tamano, mime=r.mime, sha256=r.sha256)
            adjunto.archivo.save(f"archivo.{r.extension}", r.archivo, save=False)
            nuevos.append(adjunto)
    except Exception:
        _borrar_archivos(nuevos)
        raise
    return nuevos


def _borrar_archivos(adjuntos: list[Adjunto]) -> None:
    for adjunto in adjuntos:
        if adjunto.archivo:
            try:
                adjunto.archivo.delete(save=False)
            except Exception:  # noqa: BLE001 - el error que importa es el que se está propagando
                pass


def _cambios(adjunto: Adjunto) -> dict:
    cambios = {"nombre": [None, adjunto.nombre], "version": [None, adjunto.version], "sha256": [None, adjunto.sha256]}
    if adjunto.tipo_id:
        cambios["tipo"] = [None, {"pk": adjunto.tipo_id, "texto": str(adjunto.tipo)}]
    if adjunto.vence:
        cambios["vence"] = [None, adjunto.vence.isoformat()]
    return cambios


def subir_varios(objeto, archivos, usuario=None, *, tipo=None, vence=None, descripcion: str = "") -> list[Adjunto]:
    """Sube varios archivos al objeto, todos o ninguno: primero se revisan todos y después se guardan."""
    if objeto.pk is None:
        raise ValueError("Guarda el objeto antes de adjuntarle archivos.")
    if tipo is not None and not tipos_para(objeto).filter(pk=tipo.pk).exists():
        raise ArchivoRechazado(f"«{tipo.nombre}» no aplica a este registro.", code="tipo")
    archivos = list(archivos)
    maximo = maximo_por_envio()
    if not archivos:
        raise ArchivoRechazado("Elige al menos un archivo.", code="vacio")
    if len(archivos) > maximo:
        raise ArchivoRechazado(f"Sube a lo más {maximo} archivos a la vez.", code="cantidad")
    revisados = [revisar(a, tipo) for a in archivos]
    nuevos = _escribir(revisados)
    usuario = _usuario(usuario)
    ct, oid, vence = ContentType.objects.get_for_model(objeto), clave(objeto), _vence(tipo, vence)
    try:
        with transaction.atomic():
            for adjunto in nuevos:
                adjunto.content_type, adjunto.object_id, adjunto.tipo = ct, oid, tipo
                adjunto.subido_por, adjunto.vence, adjunto.descripcion = usuario, vence, descripcion[:255]
                adjunto.save()
                registrar(adjunto, usuario, Evento.CREADO, _cambios(adjunto), origen=ORIGEN)
    except Exception:
        _borrar_archivos(nuevos)
        raise
    return nuevos


def subir(objeto, archivo, usuario=None, *, tipo=None, vence=None, descripcion: str = "") -> Adjunto:
    """Sube un archivo al objeto. ArchivoRechazado si no pasa la revisión o si el tipo no aplica al objeto."""
    return subir_varios(objeto, [archivo], usuario, tipo=tipo, vence=vence, descripcion=descripcion)[0]


def reemplazar(anterior: Adjunto, archivo, usuario=None, *, vence=None, descripcion: str | None = None) -> Adjunto:
    """Nueva versión del documento: la anterior deja de ser la actual y se conserva (Creativo VersionDiseno).
    Solo se reemplaza la versión actual de un documento sin archivar."""
    revisado = revisar(archivo, anterior.tipo)
    [nuevo] = _escribir([revisado])
    usuario = _usuario(usuario)
    try:
        with transaction.atomic():
            anterior = Adjunto.objects.select_for_update(of=("self",)).select_related("tipo").get(pk=anterior.pk)
            if not anterior.actual or anterior.archivado:
                raise ArchivoRechazado("Solo se reemplaza la versión vigente de un documento.", code="version")
            anterior.actual = False
            anterior.save(update_fields=["actual"])
            nuevo.content_type_id, nuevo.object_id, nuevo.tipo = (
                anterior.content_type_id,
                anterior.object_id,
                anterior.tipo,
            )
            nuevo.grupo, nuevo.version, nuevo.reemplaza = anterior.grupo, anterior.version + 1, anterior
            nuevo.subido_por, nuevo.vence = usuario, _vence(anterior.tipo, vence)
            nuevo.descripcion = (anterior.descripcion if descripcion is None else descripcion)[:255]
            nuevo.save()
            registrar(anterior, usuario, Evento.ESTADO, {"actual": [True, False]}, estado="actual", origen=ORIGEN,
                      nota=f"Lo reemplazó la versión {nuevo.version}.")  # fmt: skip
            registrar(nuevo, usuario, Evento.CREADO, _cambios(nuevo), origen=ORIGEN,
                      nota=f"Reemplaza la versión {anterior.version} («{anterior.nombre}»).")  # fmt: skip
    except Exception:
        _borrar_archivos([nuevo])
        raise
    return nuevo


def archivar(adjunto: Adjunto, usuario=None, nota: str = "") -> Adjunto:
    """Saca el documento (todas sus versiones) de la lista y del expediente. No borra nada: el archivo sigue en el
    storage y en la bitácora."""
    with transaction.atomic():
        adjunto = Adjunto.objects.select_for_update().get(pk=adjunto.pk)
        if adjunto.archivado:
            return adjunto
        ahora = timezone.now()
        Adjunto.objects.filter(grupo=adjunto.grupo).update(archivado=True, archivado_en=ahora)
        adjunto.archivado, adjunto.archivado_en = True, ahora
        registrar(adjunto, _usuario(usuario), Evento.ARCHIVADO, nota=nota, origen=ORIGEN)
    return adjunto


# --- Expediente ----------------------------------------------------------------------------------------------

ESTADOS = {
    "presente": ("Entregado", "bien"),
    "vencido": ("Vencido", "error"),
    "faltante": ("Falta", "aviso"),
    "opcional": ("Sin entregar", "neutro"),
}


@dataclass
class Fila:
    """Un documento del expediente: su tipo, el archivo vigente (o None) y su estado."""

    tipo: TipoDocumento
    adjunto: Adjunto | None
    estado: str  # presente | vencido | faltante | opcional (no requerido y sin archivo)

    @property
    def requerido(self) -> bool:
        return self.tipo.requerido

    @property
    def etiqueta(self) -> str:
        return ESTADOS[self.estado][0]

    @property
    def tono(self) -> str:
        """Para `dm-chip data-tono`."""
        return ESTADOS[self.estado][1]


@dataclass
class Expediente:
    """Los documentos que pide el objeto. `presentes`, `faltantes` y `vencidos` cuentan solo los requeridos."""

    filas: list[Fila] = field(default_factory=list)

    @property
    def requeridos(self) -> list[Fila]:
        return [f for f in self.filas if f.requerido]

    @property
    def presentes(self) -> list[Fila]:
        return [f for f in self.requeridos if f.estado == "presente"]

    @property
    def faltantes(self) -> list[Fila]:
        return [f for f in self.requeridos if f.estado == "faltante"]

    @property
    def vencidos(self) -> list[Fila]:
        return [f for f in self.requeridos if f.estado == "vencido"]

    @property
    def completo(self) -> bool:
        return not self.faltantes and not self.vencidos


def expediente(objeto, hoy: date | None = None) -> Expediente:
    """El expediente del objeto: cada tipo que le aplica con su archivo vigente más reciente. Dos consultas."""
    hoy = hoy or timezone.localdate()
    tipos = list(tipos_para(objeto))
    vigentes: dict[int, Adjunto] = {}
    for adjunto in adjuntos_de(objeto).filter(actual=True, tipo__in=tipos).order_by("subido_en", "pk"):
        vigentes[adjunto.tipo_id] = adjunto  # el último gana
    filas = []
    for tipo in tipos:
        adjunto = vigentes.get(tipo.pk)
        if adjunto is None:
            estado = "faltante" if tipo.requerido else "opcional"
        else:
            estado = "vencido" if adjunto.vencido(hoy) else "presente"
        filas.append(Fila(tipo, adjunto, estado))
    return Expediente(filas)
