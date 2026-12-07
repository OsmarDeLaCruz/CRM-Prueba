"""Escritura y consultas de actividades. Toda escritura pasa por aquí, en una transacción y con su registro en la
bitácora (djangom.auditoria).

Escritura: crear, editar, reprogramar, completar (con «programar siguiente», como cimejal) y cancelar. Las cuatro
últimas releen la fila con select_for_update y exigen que siga pendiente: un doble clic o una segunda pestaña reciben
ActividadCerrada en vez de cerrarla dos veces o de reprogramar algo ya hecho (cimejal: UPDATE condicional).

Consultas: pendientes, vencidas, de_hoy, proximas, del_objeto, de_responsable, en_periodo y agenda (los grupos de
«Mi agenda»). Todas reciben un queryset opcional para encadenarse con visibles(usuario). «Hoy» es siempre
timezone.localdate(): el día del proyecto, no el del servidor.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models, transaction
from django.db.models import Q, prefetch_related_objects
from django.utils import timezone

from djangom.auditoria.bitacora import Evento, cambios_entre, clave, foto, registrar
from djangom.conf import ajuste
from djangom.fechas import dia_largo, fecha_corta

from .apps import MODULO
from .models import Actividad, Estado, orden, tipo_por_defecto, tipos

# Lo que se audita al crear y al editar (el estado y el resultado van en su propio evento).
CAMPOS_AUDITADOS = ("tipo", "titulo", "notas", "vence", "hora", "responsable")
CAMPOS_DEL_ALTA = (*CAMPOS_AUDITADOS, "objeto_texto", "anterior")
EDITABLES = frozenset(CAMPOS_AUDITADOS)
_SIN_CAMBIO = object()


class DatoInvalido(ValueError):
    """Un dato que la regla de negocio rechaza (sin título, tipo desconocido). Hereda de ValueError para no romper a
    quien ya lo atrapaba; las acciones lo declaran en `errores` sin tragarse cualquier ValueError de un bug."""


class ActividadCerrada(Exception):
    """La actividad ya no estaba pendiente (se cerró en otra pestaña o con un doble envío)."""

    def __init__(self, mensaje: str = "Esa actividad ya estaba cerrada."):
        super().__init__(mensaje)


# --- Objeto relacionado ----------------------------------------------------------------------------------------


def modelo_permitido(content_type: ContentType) -> bool:
    """¿Se le pueden colgar actividades a este modelo? DJANGOM["ACTIVIDADES_MODELOS"] (None: a cualquiera)."""
    permitidos = ajuste("ACTIVIDADES_MODELOS", None)
    if permitidos is None:
        return content_type.model_class() is not None
    return f"{content_type.app_label}.{content_type.model}" in {str(m).lower() for m in permitidos}


def ref_de(objeto) -> str:
    """«app.modelo:pk»: cómo viaja un objeto en la URL del alta (?objeto=…)."""
    tipo = ContentType.objects.get_for_model(objeto)
    return f"{tipo.app_label}.{tipo.model}:{clave(objeto)}"


def objeto_de_ref(ref: str):
    """El objeto de una referencia de ref_de(), o None si no existe, no se entiende o su modelo no está permitido.
    No revisa permisos: la vista llama a djangom.permisos.exigir con el objeto."""
    etiqueta, _, pk = str(ref or "").partition(":")
    app_label, _, modelo = etiqueta.partition(".")
    if not (app_label and modelo and pk) or len(pk) > 64:
        return None
    try:
        tipo = ContentType.objects.get_by_natural_key(app_label, modelo)
    except ContentType.DoesNotExist:
        return None
    if not modelo_permitido(tipo):
        return None
    try:
        return tipo.get_object_for_this_type(pk=pk)
    except (ObjectDoesNotExist, ValidationError, ValueError, TypeError):
        return None


def _datos_del_objeto(objeto) -> dict:
    if objeto is None:
        return {"content_type": None, "object_id": "", "objeto_texto": ""}
    tipo = ContentType.objects.get_for_model(objeto)
    if not modelo_permitido(tipo):
        raise DatoInvalido(f"No se pueden agendar actividades sobre {tipo.app_label}.{tipo.model}.")
    return {"content_type": tipo, "object_id": clave(objeto), "objeto_texto": str(objeto)[:200]}


# --- Validación ------------------------------------------------------------------------------------------------


def _validar(actividad: Actividad) -> None:
    if not (actividad.titulo or "").strip():
        raise DatoInvalido("La actividad necesita un título.")
    if not isinstance(actividad.vence, date):
        raise DatoInvalido("La actividad necesita una fecha.")
    if actividad.tipo not in {valor for valor, _ in tipos()}:
        raise DatoInvalido(f"Tipo de actividad desconocido: {actividad.tipo!r}.")


def _autenticado(usuario):
    return usuario if usuario is not None and getattr(usuario, "is_authenticated", False) else None


# --- Escritura -------------------------------------------------------------------------------------------------


def _nueva(
    usuario,
    *,
    titulo,
    vence,
    relacion: dict,
    tipo=None,
    hora=None,
    notas="",
    responsable=None,
    anterior=None,
    extra=None,
) -> Actividad:
    usuario = _autenticado(usuario)
    actividad = Actividad(
        tipo=tipo or tipo_por_defecto(),
        titulo=(titulo or "").strip(),
        notas=(notas or "").strip(),
        vence=vence,
        hora=hora,
        responsable=responsable or usuario,
        anterior=anterior,
        creada_por=usuario,
        extra=extra or {},
        **relacion,
    )
    _validar(actividad)
    actividad.save()
    registrar(
        actividad,
        usuario,
        Evento.CREADO,
        cambios_entre(dict.fromkeys(CAMPOS_DEL_ALTA), actividad, CAMPOS_DEL_ALTA, modelo=Actividad),
    )
    return actividad


@transaction.atomic
def crear(
    usuario,
    *,
    titulo: str,
    vence: date,
    tipo: str | None = None,
    hora=None,
    notas: str = "",
    responsable=None,
    objeto=None,
    anterior: Actividad | None = None,
    extra: dict | None = None,
) -> Actividad:
    """Agenda una actividad. Sin `responsable`, es de quien la crea (cimejal). `objeto`: cualquier registro guardado
    (ver ACTIVIDADES_MODELOS). `anterior`: la actividad de la que es seguimiento."""
    return _nueva(
        usuario,
        titulo=titulo,
        vence=vence,
        tipo=tipo,
        hora=hora,
        notas=notas,
        responsable=responsable,
        anterior=anterior,
        extra=extra,
        relacion=_datos_del_objeto(objeto),
    )


def _pendiente_bloqueada(actividad: Actividad) -> Actividad:
    fila = Actividad.objects.select_for_update().filter(pk=actividad.pk).first()
    if fila is None or not fila.pendiente:
        raise ActividadCerrada()
    return fila


def _copiar(origen: Actividad, destino: Actividad) -> None:
    """Deja en la instancia de quien llamó lo que quedó en la base."""
    if origen is destino:
        return
    for campo in Actividad._meta.concrete_fields:
        setattr(destino, campo.attname, getattr(origen, campo.attname))
    destino._state.fields_cache.clear()


@transaction.atomic
def editar(actividad: Actividad, usuario, **campos) -> Actividad:
    """Cambia los datos de una actividad pendiente (tipo, título, notas, fecha, hora, responsable)."""
    sobran = set(campos) - EDITABLES
    if sobran:
        raise ValueError(f"No se editan con editar(): {', '.join(sorted(sobran))}.")
    fila = _pendiente_bloqueada(actividad)
    antes = foto(fila, CAMPOS_AUDITADOS)
    for nombre, valor in campos.items():
        setattr(fila, nombre, valor.strip() if isinstance(valor, str) and nombre in ("titulo", "notas") else valor)
    _validar(fila)
    cambios = cambios_entre(antes, fila, CAMPOS_AUDITADOS, modelo=Actividad)
    if cambios:
        fila.save(update_fields=[*cambios])
        registrar(fila, usuario, Evento.CAMPO, cambios)
    _copiar(fila, actividad)
    return actividad


@transaction.atomic
def reprogramar(actividad: Actividad, usuario, vence: date, hora=_SIN_CAMBIO, motivo: str = "") -> Actividad:
    """Mueve una actividad pendiente a otra fecha (y hora, si se da; `hora=None` la quita). El motivo va a la
    bitácora como nota del cambio."""
    fila = _pendiente_bloqueada(actividad)
    antes = foto(fila, ("vence", "hora"))
    fila.vence = vence
    if hora is not _SIN_CAMBIO:
        fila.hora = hora
    _validar(fila)
    cambios = cambios_entre(antes, fila, ("vence", "hora"), modelo=Actividad)
    if cambios:
        fila.save(update_fields=[*cambios])
        registrar(fila, usuario, Evento.CAMPO, cambios, (motivo or "").strip())
    _copiar(fila, actividad)
    return actividad


def _cerrar(actividad: Actividad, usuario, estado: str, texto: str) -> Actividad:
    fila = _pendiente_bloqueada(actividad)
    antes = foto(fila, ("estado",))
    fila.estado = estado
    fila.resultado = (texto or "").strip()
    fila.cerrada_en = timezone.now()
    fila.cerrada_por = _autenticado(usuario)
    fila.save(update_fields=["estado", "resultado", "cerrada_en", "cerrada_por"])
    registrar(fila, usuario, Evento.ESTADO, cambios_entre(antes, fila, ("estado",)), fila.resultado, estado="estado")
    return fila


@transaction.atomic
def completar(actividad: Actividad, usuario, resultado: str = "", siguiente: dict | None = None) -> Actividad | None:
    """Marca la actividad como hecha, con su resultado opcional, y si se pide agenda el siguiente paso en la misma
    transacción (cimejal completar_tarea). Devuelve la siguiente o None.

    `siguiente` = {"titulo", "vence", "hora"?, "tipo"?, "responsable"?, "notas"?}: hereda el objeto relacionado, y sin
    tipo ni responsable, los de la que se cierra (sin responsable en ninguna, de quien la completa).
    """
    fila = _cerrar(actividad, usuario, Estado.HECHA, resultado)
    _copiar(fila, actividad)
    if not siguiente:
        return None
    return _nueva(
        usuario,
        titulo=siguiente.get("titulo", ""),
        vence=siguiente.get("vence"),
        tipo=siguiente.get("tipo") or fila.tipo,
        hora=siguiente.get("hora"),
        notas=siguiente.get("notas", ""),
        responsable=siguiente.get("responsable") or fila.responsable,
        anterior=fila,
        relacion={"content_type": fila.content_type, "object_id": fila.object_id, "objeto_texto": fila.objeto_texto},
    )


@transaction.atomic
def cancelar(actividad: Actividad, usuario, motivo: str = "") -> Actividad:
    """Cancela una actividad pendiente; el motivo queda como su resultado y en la bitácora."""
    fila = _cerrar(actividad, usuario, Estado.CANCELADA, motivo)
    _copiar(fila, actividad)
    return actividad


# --- Consultas -------------------------------------------------------------------------------------------------


def _qs(qs=None) -> models.QuerySet:
    return Actividad.objects.all() if qs is None else qs


def _hoy(hoy: date | None) -> date:
    return hoy or timezone.localdate()


def visibles(usuario, qs=None) -> models.QuerySet:
    """Las actividades que el usuario ve (djangom.permisos: «solo las mías» salvo administrar)."""
    from djangom import permisos

    return permisos.visibles(usuario, _qs(qs))


def pendientes(qs=None) -> models.QuerySet:
    return _qs(qs).filter(estado=Estado.PENDIENTE)


def vencidas(qs=None, hoy: date | None = None) -> models.QuerySet:
    """Pendientes de un día anterior a hoy (hoy en la zona del proyecto)."""
    return pendientes(qs).filter(vence__lt=_hoy(hoy))


def de_hoy(qs=None, hoy: date | None = None) -> models.QuerySet:
    return pendientes(qs).filter(vence=_hoy(hoy))


def proximas(qs=None, hoy: date | None = None) -> models.QuerySet:
    """Pendientes de mañana en adelante."""
    return pendientes(qs).filter(vence__gt=_hoy(hoy))


def del_objeto(objeto, qs=None) -> models.QuerySet:
    """Las actividades colgadas de un objeto, de cualquier estado."""
    return _qs(qs).filter(content_type=ContentType.objects.get_for_model(objeto), object_id=clave(objeto))


def de_responsable(usuario, qs=None) -> models.QuerySet:
    return _qs(qs).filter(responsable=usuario)


def en_periodo(qs, periodo) -> models.QuerySet:
    """Las que vencen dentro de un djangom.periodo.Periodo (días completos, ambos extremos incluidos)."""
    return _qs(qs).filter(vence__gte=periodo.desde, vence__lte=periodo.hasta)


def cerradas_el(dia: date, qs=None) -> models.QuerySet:
    """Las que se cerraron (hechas o canceladas) ese día local."""
    inicio = timezone.make_aware(datetime.combine(dia, time.min))
    fin = timezone.make_aware(datetime.combine(dia + timedelta(days=1), time.min))
    return _qs(qs).exclude(estado=Estado.PENDIENTE).filter(cerrada_en__gte=inicio, cerrada_en__lt=fin)


def conteo_vencidas(usuario, hoy: date | None = None) -> int:
    """Las vencidas a cargo del usuario: el número junto a «Agenda» en el menú."""
    if not getattr(usuario, "is_authenticated", False):
        return 0
    return vencidas(de_responsable(usuario), hoy).count()


# --- Agenda ----------------------------------------------------------------------------------------------------


@dataclass
class Grupo:
    clave: str
    titulo: str
    actividades: list
    total: int
    nota: str = ""
    tono: str = "neutro"  # data-tono del chip con el conteo

    @property
    def ocultas(self) -> int:
        return max(self.total - len(self.actividades), 0)


@dataclass
class Agenda:
    hoy: date
    grupos: list[Grupo] = field(default_factory=list)

    def grupo(self, clave_grupo: str) -> Grupo | None:
        return next((g for g in self.grupos if g.clave == clave_grupo), None)

    @property
    def vacia(self) -> bool:
        return not any(g.total for g in self.grupos)


def _ordenadas(qs) -> models.QuerySet:
    return qs.select_related("responsable").order_by(*orden())


def agenda(qs, hoy: date | None = None, periodo=None, limite: int | None = None) -> Agenda:
    """Los grupos de «Mi agenda»: vencidas, hoy, próximas y, abajo, lo cerrado.

    Sin periodo: todas las de hoy, las vencidas y las próximas hasta `limite` (ACTIVIDADES_PROXIMAS_MAX, 50; el grupo
    dice cuántas quedan ocultas y el resto se ve eligiendo un periodo) y las cerradas hoy. Banco de carga 2026-10-31:
    con años de vencidas la agenda pintaba miles de filas. Con periodo: lo mismo, solo de las que vencen en él, las
    vencidas sin tope y las cerradas son las que vencían en él. Nunca una ventana móvil (regla de Chamba): lo lejano
    se pide con un mes o un rango.
    """
    hoy = _hoy(hoy)
    limite = limite if limite is not None else ajuste("ACTIVIDADES_PROXIMAS_MAX", 50)
    base = en_periodo(qs, periodo) if periodo is not None else qs

    def grupo(clave_grupo, titulo, consulta, nota="", tono="neutro", tope=None):
        consulta = _ordenadas(consulta)
        filas = list(consulta[:tope] if tope else consulta)
        total = consulta.count() if tope and len(filas) == tope else len(filas)
        return Grupo(clave_grupo, titulo, filas, total, nota, tono)

    if periodo is not None:
        cerradas = grupo("cerradas", "Cerradas", base.exclude(estado=Estado.PENDIENTE), tope=limite)
        cerradas.actividades.sort(key=lambda a: a.cerrada_en, reverse=True)
    else:
        cerradas = grupo("cerradas", "Cerradas hoy", cerradas_el(hoy, qs), tope=limite)
        cerradas.actividades.sort(key=lambda a: a.cerrada_en, reverse=True)
    grupos = [
        # Consejo 2026-10-31: el tope de vencidas solo sin periodo, para que elegir uno que las cubra las muestre todas
        # (con tope también ahí, pasadas las 50 no había forma de verlas); las de hoy nunca se topan, son el día.
        grupo("vencidas", "Vencidas", vencidas(base, hoy), tono="error", tope=None if periodo is not None else limite),
        grupo("hoy", "Hoy", de_hoy(base, hoy), nota=dia_largo(hoy, hoy).capitalize(), tono="activo"),
        grupo("proximas", "Próximas", proximas(base, hoy), tope=limite),
        cerradas,
    ]
    # El objeto de cada fila, de una vez para los cuatro grupos: una consulta por tipo de objeto en vez de una por
    # tipo y grupo (banco de carga, 2026-10-31: la agenda de un jefe pasó de 14 a 8 consultas).
    prefetch_related_objects([a for g in grupos for a in g.actividades], "objeto")
    return Agenda(hoy, grupos)


# --- Textos ----------------------------------------------------------------------------------------------------


def nombre_de(usuario) -> str:
    if usuario is None:
        return ""
    nombre = usuario.get_full_name() if hasattr(usuario, "get_full_name") else ""
    return (nombre or usuario.get_username()).strip()


def cuando(actividad: Actividad, hoy: date | None = None) -> str:
    """La fecha de una actividad en palabras, relativa a hoy: «Venció ayer», «Venció hace 3 días», «Hoy · 10:30»,
    «Mañana», «jueves 22 oct». Las cerradas, con el día en que vencían."""
    hoy = _hoy(hoy)
    hora = f" · {actividad.hora:%H:%M}" if actividad.hora else ""
    dias = (hoy - actividad.vence).days
    if actividad.pendiente and dias > 0:
        if dias == 1:
            return f"Venció ayer{hora}"
        if dias <= 14:
            return f"Venció hace {dias} días{hora}"
        return f"Venció el {fecha_corta(actividad.vence, con_anio=actividad.vence.year != hoy.year)}{hora}"
    if dias == 0:
        return f"Hoy{hora}"
    if dias == -1:
        return f"Mañana{hora}"
    return f"{dia_largo(actividad.vence, hoy).capitalize()}{hora}"


# --- Responsables ----------------------------------------------------------------------------------------------


def ve_el_objeto(usuario, objeto) -> bool:
    """¿Puede `usuario` quedar a cargo de una actividad sobre `objeto`? Debe ver el módulo que administra su modelo
    (`permisos.registrar_modulo(..., modelos=)`) y la fila (`permisos.visibles`). Sin objeto, sí.
    T1-13, cimejal ccbb83b: quedaban responsables de trabajo de empresas que no veían. Un modelo sin módulo declarado
    solo lo toma el administrador, como en adjuntos (auditoría 2026-11-08): abierto, cualquiera con la agenda se
    colgaba de registros que el CRM no protege por fila."""
    from djangom import permisos

    if objeto is None:
        return True
    if permisos.es_admin(usuario):
        return True
    modulo = permisos.modulo_del_modelo(objeto)
    if modulo is None or not permisos.puede(usuario, modulo, "ver"):
        return False
    return permisos.visibles(usuario, type(objeto)._default_manager.filter(pk=objeto.pk)).exists()


def responsables_de(objeto) -> models.QuerySet:
    """`responsables()` que además ven `objeto` (ve_el_objeto): el select del formulario no ofrece a quien la acción
    rechazaría. Sin objeto, todos los responsables. Una revisión por candidato: la lista es la del personal."""
    qs = responsables()
    if objeto is None:
        return qs
    return qs.filter(pk__in=[u.pk for u in qs if ve_el_objeto(u, objeto)])


def responsables() -> models.QuerySet:
    """Usuarios activos a los que se les puede asignar una actividad: los que ven el módulo (por su rol, por un
    permiso directo, por un rol de administración o por ser superusuario). Sin el módulo registrado, todos los activos.
    """
    from djangom.permisos import registro
    from djangom.permisos.nucleo import APP

    Usuario = get_user_model()
    qs = Usuario._default_manager.filter(is_active=True)
    if MODULO in registro.modulos:
        codigo = f"ver_{MODULO}"
        condicion = (
            Q(is_superuser=True)
            | Q(groups__permissions__content_type__app_label=APP, groups__permissions__codename=codigo)
            | Q(user_permissions__content_type__app_label=APP, user_permissions__codename=codigo)
        )
        todo = [rol.nombre for rol in registro.roles.values() if rol.todo]
        if todo:
            condicion |= Q(groups__name__in=todo)
        qs = Usuario._default_manager.filter(pk__in=qs.filter(condicion).values("pk"))
    nombres = {f.name for f in Usuario._meta.get_fields()}
    orden = [c for c in ("first_name", "last_name") if c in nombres] + [Usuario.USERNAME_FIELD]
    return qs.order_by(*orden)
