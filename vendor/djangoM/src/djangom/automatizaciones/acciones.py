"""Acciones de automatizaciones: las reglas también se crean, editan y revisan por el ejecutor, desde la UI (fase E),
MCP, el asistente o la CLI (docs/automatizaciones.md, «Edición»).

Escritura: crear, editar, activar, pausar y rotar_webhook (efecto `configuracion`, piden `administrar`) y reintentar
una ejecución fallida (`editar`). Lectura: listar, detalle, ejecuciones (con mes o rango) y ejecucion (con sus pasos).

Avisos (módulo de permisos «avisos», nivel `ver`): `automatizaciones.avisos` lee y `automatizaciones.marcar_leido`
marca los del propio usuario; nadie lee ni marca los de otro.

Aprobaciones (fase C, módulo «avisos»): `automatizaciones.aprobaciones` lee las pendientes propias;
`automatizaciones.aprobar` y `.rechazar` las decide solo una persona aprobadora por la pantalla del CRM (toda vía de
agente responde FueraDeAlcance: llevan `solo_personas`). `automatizaciones.cancelar` (`editar`) corta una ejecución que no ha terminado.

Paso «ia» (fase D): `automatizaciones.consumo_ia` (lee, `administrar`) da lo gastado por regla, día y modelo.

Para armar una regla (fase E, lee, `administrar`): `automatizaciones.cuentas` da las cuentas de servicio y
`automatizaciones.catalogo` las acciones que una cuenta puede correr como paso, con el esquema de su entrada. Son las
mismas listas que ofrece el formulario de la pantalla.

Contaminación: `ejecucion` siempre, y `ejecuciones`, `avisos` y `aprobaciones` cuando devuelven filas, marcan el
contexto con `contexto.contaminar()`: traen texto de terceros (mensajes del cliente final, cuerpos de webhook, salidas
de IA). En una vía de agente, lo que siga en la misma conversación cae en el sub-alcance `contaminado`.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.utils import timezone
from pydantic import Field, model_validator

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.acciones import catalogo as catalogo_de
from djangom.acciones.models import CuentaDeServicio
from djangom.conf import ajuste
from djangom.periodo import periodo_y_aviso

from . import servicios
from .apps import MODULO, MODULO_AVISOS
from .esquema import Disparador, Grupo, Pasos, a_json
from .models import Aprobacion, Aviso, ConsumoIA, EjecucionDeRegla, Estado, EstadoAprobacion, Regla

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
VER_AVISOS = f"{MODULO_AVISOS}.ver"
TOPE = 200
APROBACION_PERSONA = (
    "Una aprobación la decide una persona en el CRM: ningún agente, integración ni automatización puede aprobar o "
    "rechazar."
)

SIN_ACCION: dict[str, str] = {
    "revisar_autoridad": "consulta sin escritura: la llaman crear, editar, activar, rotar_webhook y el chatbot",
}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def resumen(regla: Regla) -> dict:
    return {
        "id": regla.pk,
        "nombre": regla.nombre,
        "activa": regla.activa,
        "disparador": {"tipo": regla.disparador_tipo, **(regla.disparador_config or {})},
        "pasos": len(regla.pasos or []),
        "cuenta": None if regla.cuenta_id is None else {"id": regla.cuenta_id, "nombre": regla.cuenta.get_username()},
        "version": regla.version,
    }


def resumen_ejecucion(ejecucion: EjecucionDeRegla) -> dict:
    return {
        "id": ejecucion.pk,
        "regla": {"id": ejecucion.regla_id, "nombre": ejecucion.regla.nombre},
        "estado": ejecucion.estado,
        "estado_texto": ejecucion.get_estado_display(),
        "contaminada": ejecucion.contaminada,
        "evento": ejecucion.evento_id,
        "profundidad": ejecucion.profundidad,
        "paso_actual": ejecucion.paso_actual,
        "intentos": ejecucion.intentos,
        "error": ejecucion.error,
        "creada": _momento(ejecucion.creada),
        "terminada": _momento(ejecucion.terminada),
    }


class CrearIn(Entrada):
    nombre: str = Field(min_length=1, max_length=120)
    disparador: Disparador
    condiciones: Grupo | None = None
    pasos: Pasos
    cuenta_id: int
    activa: bool = False
    se_dispara_con_lo_propio: bool = False


def _disparador(disparador: Disparador) -> tuple[str, dict]:
    return disparador.tipo, a_json(disparador, excluir={"tipo"})


# v2 (fase G): el disparador admite «mensaje».
@accion("automatizaciones.crear", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CrearIn, version=3,
        evento="automatizaciones.creada", servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Una regla nueva. Cada acción de sus pasos debe existir en el catálogo y la cuenta debe ser de servicio."""
    tipo, config = _disparador(datos.disparador)
    return servicios.crear(
        usuario, nombre=datos.nombre, disparador_tipo=tipo, disparador_config=config,
        condiciones=a_json(datos.condiciones), pasos=[a_json(p) for p in datos.pasos], cuenta_id=datos.cuenta_id,
        activa=datos.activa, se_dispara_con_lo_propio=datos.se_dispara_con_lo_propio,
    )  # fmt: skip


class EditarIn(Entrada):
    """Solo cambia lo que viene; `condiciones: null` las quita."""

    id: int
    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    disparador: Disparador | None = None
    condiciones: Grupo | None = None
    pasos: Pasos | None = None
    cuenta_id: int | None = None
    se_dispara_con_lo_propio: bool | None = None

    @model_validator(mode="after")
    def _sin_nulos(self):
        nulos = [c for c in ("nombre", "disparador", "pasos", "cuenta_id", "se_dispara_con_lo_propio")
                 if c in self.model_fields_set and getattr(self, c) is None]  # fmt: skip
        if nulos:
            raise ValueError(f"No se pueden vaciar: {', '.join(nulos)}.")
        return self


@accion("automatizaciones.editar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=EditarIn, modelo=Regla,
        version=3, evento="automatizaciones.editada", servicio=servicios.editar)  # fmt: skip
def editar(usuario, regla: Regla, datos: EditarIn):
    """Cambia una regla y sube su versión."""
    cambios = {}
    campos = datos.model_fields_set
    for campo in ("nombre", "cuenta_id", "se_dispara_con_lo_propio"):
        if campo in campos:
            cambios[campo] = getattr(datos, campo)
    if "disparador" in campos:
        cambios["disparador_tipo"], cambios["disparador_config"] = _disparador(datos.disparador)
    if "condiciones" in campos:
        cambios["condiciones"] = a_json(datos.condiciones)
    if "pasos" in campos:
        cambios["pasos"] = [a_json(p) for p in datos.pasos]
    return servicios.editar(regla, cambios, usuario)


class IdIn(Entrada):
    id: int


@accion("automatizaciones.activar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=Regla,
        evento="automatizaciones.activada", servicio=servicios.activar)  # fmt: skip
def activar(usuario, regla: Regla, datos: IdIn):
    """La regla empieza a dispararse con los eventos desde este momento."""
    return servicios.activar(regla, usuario)


@accion("automatizaciones.pausar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=Regla,
        evento="automatizaciones.pausada", servicio=servicios.pausar)  # fmt: skip
def pausar(usuario, regla: Regla, datos: IdIn):
    """La regla deja de dispararse; lo pendiente termina como cancelado."""
    return servicios.pausar(regla)


class ListarIn(PaginaIn):
    activa: bool | None = None


@accion("automatizaciones.listar", permiso=VER, efecto=Efecto.LEE, entrada=ListarIn, version=2)
def listar(usuario, datos: ListarIn):
    qs = Regla.objects.select_related("cuenta")
    if datos.activa is not None:
        qs = qs.filter(activa=datos.activa)
    filas, pagina = paginar(qs, datos)
    return {**pagina, "reglas": [resumen(r) for r in filas]}


@accion("automatizaciones.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Regla)
def detalle(usuario, regla: Regla, datos: IdIn):
    """La regla completa: disparador, condiciones y pasos."""
    return {
        **resumen(regla),
        "condiciones": regla.condiciones,
        "pasos": regla.pasos,
        "se_dispara_con_lo_propio": regla.se_dispara_con_lo_propio,
        "activa_desde": _momento(regla.activa_desde),
        "creada_por": regla.creada_por_id,
        "creada": _momento(regla.creada),
        "modificada": _momento(regla.modificada),
    }


class EjecucionesIn(PeriodoIn, PaginaIn):
    """Periodo como en las pantallas (mes, rango, año o atajo); sin él, todas."""

    regla: int | None = None
    estado: Literal[tuple(Estado.values)] | None = None  # type: ignore[valid-type]


def _inicio_del_dia(dia, mas_dias: int = 0):
    """El primer momento del día (más `mas_dias`) en la zona del CRM, como lo corta creada__date."""
    momento = datetime.combine(dia + timedelta(days=mas_dias), time.min)
    return timezone.make_aware(momento) if settings.USE_TZ else momento


SIN_JSON_EN_LISTADO = ("variables", "regla__disparador_config", "regla__condiciones", "regla__pasos")


@accion("automatizaciones.ejecuciones", permiso=VER, efecto=Efecto.LEE, entrada=EjecucionesIn, version=3)
def ejecuciones(usuario, datos: EjecucionesIn):
    """El historial, de lo más nuevo a lo más viejo, con los filtros de regla, estado y periodo."""
    # El listado no muestra `variables` (lleva el cuerpo del webhook, hasta AUTOMATIZACIONES_WEBHOOK_MAX_KB) ni el
    # JSON de la regla: solo los trae el detalle. Con 200 filas de webhooks grandes eran decenas de MB por petición.
    qs = EjecucionDeRegla.objects.select_related("regla").defer(*SIN_JSON_EN_LISTADO)
    if datos.regla is not None:
        qs = qs.filter(regla_id=datos.regla)
    if datos.estado:
        qs = qs.filter(estado=datos.estado)
    periodo, aviso = periodo_y_aviso(datos.parametros(), contexto.hoy(), defecto=None)
    if periodo is not None:
        # Rango de momentos y no creada__date: DATE() por fila no usa el índice (regla, creada). Banco 2026-10-31.
        qs = qs.filter(creada__gte=_inicio_del_dia(periodo.desde), creada__lt=_inicio_del_dia(periodo.hasta, 1))
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()  # el error de un paso puede citar la respuesta de un webhook o de la IA
    return {
        "periodo": None
        if periodo is None
        else {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat()},
        "aviso": aviso,
        **pagina,
        "ejecuciones": [resumen_ejecucion(e) for e in filas],
    }


@accion("automatizaciones.ejecucion", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=EjecucionDeRegla)
def ejecucion(usuario, ejecucion: EjecucionDeRegla, datos: IdIn):
    """Una ejecución con cada paso corrido. Las variables, entradas y salidas traen datos de otros módulos (la venta
    del evento, el cobro que se registró): solo las ve quien administra automatizaciones, que ya pudo armar la regla
    con esos permisos; con `ver` quedan el estado, los tipos de paso y los errores."""
    completo = permisos.puede(usuario, ADMINISTRAR)
    contexto.contaminar()  # texto de terceros: mensajes del cliente final, cuerpos de webhook, salidas de IA
    return {
        **resumen_ejecucion(ejecucion),
        "variables": ejecucion.variables if completo else None,
        "pasos": [
            {
                "orden": p.orden,
                "tipo": p.tipo,
                "entrada": p.entrada if completo else None,
                "salida": p.salida if completo else None,
                "error": p.error,
                "accion_ejecucion": p.accion_ejecucion_id,
                "fecha": _momento(p.fecha),
            }
            for p in ejecucion.pasos_ejecutados.all()
        ],  # fmt: skip
    }


@accion("automatizaciones.reintentar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=EjecucionDeRegla,
        evento="automatizaciones.reintentada", servicio=servicios.reintentar)  # fmt: skip
def reintentar(usuario, ejecucion: EjecucionDeRegla, datos: IdIn):
    """Una ejecución fallida vuelve a correr desde el paso que falló."""
    return servicios.reintentar(ejecucion)


class RotarIn(Entrada):
    id: int
    que: Literal["entrante", "saliente"] = "entrante"


@accion("automatizaciones.rotar_webhook", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=RotarIn,
        modelo=Regla, evento="automatizaciones.webhook_rotado", servicio=servicios.rotar_webhook)  # fmt: skip
def rotar_webhook(usuario, regla: Regla, datos: RotarIn):
    """Token y secreto nuevos del webhook entrante, o secreto nuevo del saliente; lo anterior deja de servir. Lo nuevo
    se ve una sola vez, en `Hecho.valor.secretos`: la salida JSON no lo lleva, para que no quede en la bitácora."""
    return servicios.rotar_webhook(regla, datos.que, usuario)


def resumen_aviso(aviso: Aviso) -> dict:
    return {
        "id": aviso.pk,
        "titulo": aviso.titulo,
        "texto": aviso.texto,
        "enlace": aviso.enlace,
        "leido": aviso.leido,
        "fecha": _momento(aviso.fecha),
    }


class AvisosIn(PaginaIn):
    leidos: bool | None = None


@accion("automatizaciones.avisos", permiso=VER_AVISOS, efecto=Efecto.LEE, entrada=AvisosIn, version=2)
def avisos(usuario, datos: AvisosIn):
    """Los avisos del propio usuario, de lo más nuevo a lo más viejo; `leidos` filtra leídos o no leídos."""
    qs = Aviso.objects.filter(usuario=usuario)
    no_leidos = qs.filter(leido=False).count()
    if datos.leidos is not None:
        qs = qs.filter(leido=datos.leidos)
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()  # el texto del aviso sale de las variables de la ejecución: puede traer texto de terceros
    return {**pagina, "no_leidos": no_leidos, "avisos": [resumen_aviso(a) for a in filas]}


class MarcarLeidoIn(Entrada):
    """`ids` de avisos propios, o `todos`."""

    ids: list[int] = Field(default_factory=list, max_length=TOPE)
    todos: bool = False

    @model_validator(mode="after")
    def _algo(self):
        if not self.ids and not self.todos:
            raise ValueError("Lleva `ids` o `todos`.")
        return self


@accion("automatizaciones.marcar_leido", permiso=VER_AVISOS, efecto=Efecto.ESCRIBE, entrada=MarcarLeidoIn,
        servicio=servicios.marcar_leidos)  # fmt: skip
def marcar_leido(usuario, datos: MarcarLeidoIn):
    """Marca como leídos avisos propios; un id de otro usuario se ignora."""
    return {"marcados": servicios.marcar_leidos(usuario, datos.ids, datos.todos)}


@accion("automatizaciones.cancelar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=EjecucionDeRegla,
        evento="automatizaciones.cancelada", servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, ejecucion: EjecucionDeRegla, datos: IdIn):
    """Una ejecución pendiente, en espera o en aprobación termina cancelada; sus aprobaciones pendientes también."""
    return servicios.cancelar(ejecucion, usuario)


def resumen_aprobacion(aprobacion: Aprobacion) -> dict:
    return {
        "id": aprobacion.pk,
        "titulo": aprobacion.titulo,
        "texto": aprobacion.texto,
        "regla": {"id": aprobacion.ejecucion.regla_id, "nombre": aprobacion.ejecucion.regla.nombre},
        "ejecucion": aprobacion.ejecucion_id,
        "caduca_en": _momento(aprobacion.caduca_en),
        "al_caducar": aprobacion.al_caducar,
        "creada": _momento(aprobacion.creada),
    }


class AprobacionesIn(PaginaIn):
    pass


@accion("automatizaciones.aprobaciones", permiso=VER_AVISOS, efecto=Efecto.LEE, entrada=AprobacionesIn, version=2)
def aprobaciones(usuario, datos: AprobacionesIn):
    """Las aprobaciones pendientes en las que el propio usuario es aprobador, de lo más nuevo a lo más viejo."""
    qs = Aprobacion.objects.filter(
        aprobadores=usuario, estado=EstadoAprobacion.PENDIENTE, caduca_en__gt=contexto.ahora()
    ).select_related("ejecucion__regla")
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()  # el título y el texto salen de las variables de la ejecución, como en los avisos
    return {**pagina, "aprobaciones": [resumen_aprobacion(a) for a in filas]}


class AprobarIn(Entrada):
    id: int
    motivo: str = Field(default="", max_length=1000)


class RechazarIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=1000)


@accion("automatizaciones.aprobar", permiso=VER_AVISOS, efecto=Efecto.ESCRIBE, entrada=AprobarIn,
        evento="automatizaciones.aprobada", servicio=servicios.aprobar, solo_personas=APROBACION_PERSONA)  # fmt: skip
def aprobar(usuario, datos: AprobarIn):
    """Aprueba una aprobación pendiente propia: la ejecución sigue desde el paso siguiente. Solo una persona."""
    return servicios.aprobar(usuario, datos.id, datos.motivo)


@accion("automatizaciones.rechazar", permiso=VER_AVISOS, efecto=Efecto.ESCRIBE, entrada=RechazarIn,
        evento="automatizaciones.rechazada", servicio=servicios.rechazar, solo_personas=APROBACION_PERSONA)  # fmt: skip
def rechazar(usuario, datos: RechazarIn):
    """Rechaza una aprobación pendiente propia, con motivo: la ejecución termina cancelada. Solo una persona."""
    return servicios.rechazar(usuario, datos.id, datos.motivo)


def _usd(valor) -> str:
    # SQLite suma decimales como float: se devuelven a los seis decimales del campo.
    return str(Decimal(str(valor)).quantize(Decimal("0.000001")))


class ConsumoIAIn(PeriodoIn):
    """Periodo como en las pantallas (mes, rango, año o atajo); sin él, el mes en curso."""

    regla: int | None = None


@accion("automatizaciones.consumo_ia", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=ConsumoIAIn, version=2)
def consumo_ia(usuario, datos: ConsumoIAIn):
    """Lo gastado por el paso «ia» por regla, día y modelo, con los topes vigentes. El costo es estimado con
    AUTOMATIZACIONES_IA_PRECIOS; la factura real es la de Anthropic."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), contexto.hoy(), defecto="este_mes")
    qs = ConsumoIA.objects.filter(dia__gte=periodo.desde, dia__lte=periodo.hasta)
    if datos.regla is not None:
        qs = qs.filter(regla_id=datos.regla)
    filas = list(
        qs.values("regla_id", "regla__nombre", "dia", "alias")
        .annotate(
            llamadas=Count("pk"), entrada=Sum("tokens_entrada"), salida=Sum("tokens_salida"), costo=Sum("costo_usd")
        )  # fmt: skip
        .order_by("-dia", "regla_id", "alias")
    )
    return {
        "periodo": {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat()},
        "aviso": aviso,
        "topes": {
            "por_regla_dia_usd": str(ajuste("AUTOMATIZACIONES_IA_TOPE_DIARIO_USD", 5)),
            "global_dia_usd": str(ajuste("AUTOMATIZACIONES_IA_TOPE_GLOBAL_USD", 50)),
        },  # fmt: skip
        "total_usd": _usd(sum((f["costo"] for f in filas), start=Decimal(0))),
        "consumo": [
            {
                "regla": None if f["regla_id"] is None else {"id": f["regla_id"], "nombre": f["regla__nombre"]},
                "dia": f["dia"].isoformat(),
                "modelo": f["alias"],
                "llamadas": f["llamadas"],
                "tokens_entrada": f["entrada"],
                "tokens_salida": f["salida"],
                "costo_usd": _usd(f["costo"]),
            }
            for f in filas
        ],
    }


def cuentas_de_servicio():
    """Las cuentas de servicio activas, por nombre: con las que puede correr una regla."""
    return (
        CuentaDeServicio.objects.select_related("usuario").filter(usuario__is_active=True).order_by("usuario__username")
    )


def acciones_para(cuenta, usuario=None) -> list:
    """Las acciones que `cuenta` puede correr como paso de una regla: su rol, el alcance de agentes de la vía
    «automatizacion» y, con `usuario`, solo las que también permite el rol de quien arma la regla
    (servicios.revisar_autoridad rechazaría las demás al guardar). Nunca aprobar ni rechazar: es decisión de una persona."""
    if cuenta is None:
        return []
    with contexto.usar(via="automatizacion"):
        disponibles = catalogo_de(cuenta)
    return [
        a for a in disponibles
        if a.nombre not in servicios.DECISIONES and (usuario is None or permisos.puede(usuario, a.permiso))
    ]  # fmt: skip


class SinDatosIn(Entrada):
    pass


@accion("automatizaciones.cuentas", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=SinDatosIn)
def cuentas(usuario, datos: SinDatosIn):
    """Las cuentas de servicio con las que puede correr una regla (`cuenta_id` de crear y editar)."""
    filas = list(cuentas_de_servicio()[:TOPE])
    return {"cuentas": [{"id": c.usuario_id, "nombre": c.usuario.get_username(), "descripcion": c.descripcion}
                        for c in filas]}  # fmt: skip


class CatalogoIn(Entrada):
    cuenta_id: int


@accion("automatizaciones.catalogo", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=CatalogoIn)
def catalogo(usuario, datos: CatalogoIn):
    """Las acciones que la cuenta de servicio puede correr como paso de una regla armada por quien pregunta, con el
    esquema JSON de su entrada (los `datos` del paso, que aceptan variables `{{...}}`)."""
    cuenta = cuentas_de_servicio().filter(usuario_id=datos.cuenta_id).first()
    if cuenta is None:
        raise ValidationError({"cuenta_id": ["No es una cuenta de servicio activa."]})
    return {
        "cuenta": {"id": cuenta.usuario_id, "nombre": cuenta.usuario.get_username()},
        "acciones": [
            {"nombre": a.nombre, "efecto": a.efecto.value, "descripcion": a.descripcion, "entrada": a.esquema()}
            for a in acciones_para(cuenta.usuario, usuario)
        ],
    }


# Las del chatbot (fase G) viven aparte para que este archivo no crezca; importarlas aquí las registra.
from . import acciones_chatbot  # noqa: E402, F401
