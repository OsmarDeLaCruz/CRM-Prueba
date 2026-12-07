"""Acciones del embudo: lo que una persona hace con una oportunidad en la lista, el tablero y el detalle, para que un
agente lo haga igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: crear, editar, mover (de etapa), ganar, perder (pide motivo), reabrir, enlazar_documento y crear_documento
(la función de DJANGOM["EMBUDO_CREAR_DOCUMENTO"], p. ej. la cotización de ventas). Las vistas y el tablero las llaman por
`acciones.ejecutar`. Aquí se repiten las reglas de los formularios que un agente se saltaría: el contacto activo y
visible, la persona de ese contacto, el responsable activo, la etapa de alta abierta y el motivo de pérdida activo.

Lectura: lista y tablero (los filtros de la pantalla, el periodo de cierre como mes, año o rango), detalle,
indicadores (pronóstico ponderado, conversión, tiempo por etapa, cierres y motivos de pérdida), etapas y motivos.
Cada lista trae su tope explícito. Las etapas y los motivos se configuran desde el admin: no hay acción que los
escriba porque la UI del módulo no los da de alta.
"""

from datetime import date
from decimal import Decimal
from typing import Literal
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured, ObjectDoesNotExist, ValidationError
from django.http import Http404, HttpRequest, QueryDict
from django.utils import timezone
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, SinPermiso, accion, paginar
from djangom.conf import ajuste
from djangom.contactos.forms import nombre_de_usuario
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.periodo import periodo_de

from . import consultas, servicios
from . import indicadores as calculo
from .apps import MODULO
from .models import Etapa, MotivoPerdida, Oportunidad, TipoEtapa, origenes
from .tablero import TableroEmbudo

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
# Tope de cualquier lista que devuelve una lectura: un agente afina el filtro para ver lo demás.
TOPE = 200

# Todas las funciones públicas de servicios.py tienen acción, salvo estas lecturas de configuración.
SIN_ACCION: dict[str, str] = {
    "permiso_de_documento": "ajuste del CRM que revisa embudo.crear_documento; no es algo que un agente pida",
    "seguir_documento": "lo llama ventas.nueva_version en su transacción: el agente pide la versión, no el reenlace",
}


def _persona_de(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": nombre_de_usuario(usuario)}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _dinero(valor) -> str:
    """Una suma como texto de dos decimales, igual en cualquier base."""
    return f"{Decimal(valor):.2f}"


def _etapa_json(etapa: Etapa | None) -> dict | None:
    if etapa is None:
        return None
    return {
        "id": etapa.pk, "nombre": etapa.nombre, "tipo": etapa.tipo, "tono": etapa.tono,
        "probabilidad": etapa.probabilidad, "orden": etapa.orden,
    }  # fmt: skip


def resumen(o: Oportunidad) -> dict:
    """Una oportunidad como la pinta la fila de la lista (y la tarjeta del tablero)."""
    siguiente = getattr(o, "siguiente_titulo", None)
    return {
        "id": o.pk,
        "titulo": o.titulo,
        "contacto": {"id": o.contacto_id, "nombre": o.contacto.nombre},
        "etapa": {"id": o.etapa_id, "nombre": o.etapa.nombre, "tipo": o.etapa.tipo},
        "monto": str(o.monto),
        "moneda": o.moneda,
        "probabilidad": o.probabilidad_efectiva,
        "ponderado": str(o.monto_ponderado),
        "cierre_estimado": _momento(o.cierre_estimado),
        "fecha_cierre": _momento(o.fecha_cierre),
        "motivo_perdida": o.motivo_perdida.nombre if o.motivo_perdida_id else None,
        "origen": o.origen,
        "responsable": _persona_de(o.responsable),
        "dias_en_etapa": o.dias_en_etapa(),
        "atrasada": o.atrasada(),
        "siguiente_actividad": {"titulo": siguiente, "vence": _momento(o.siguiente_vence)} if siguiente else None,
    }


def _etapa(pk: int) -> Etapa:
    etapa = Etapa.objects.filter(pk=pk).first()
    if etapa is None:
        raise ValidationError({"etapa": ["Esa etapa no existe."]})
    return etapa


def _motivo(pk: int | None) -> MotivoPerdida | None:
    if pk is None:
        return None
    motivo = MotivoPerdida.objects.filter(pk=pk, activo=True).first()
    if motivo is None:
        raise ValidationError({"motivo_perdida": ["Elige el motivo de la pérdida."]})
    return motivo


def _contacto(usuario, pk: int, actual: Oportunidad | None = None) -> Contacto:
    """Un contacto activo que el usuario ve; en la edición, también el que ya tenía (como el formulario)."""
    elegido = permisos.visibles(usuario, Contacto.objects.filter(activo=True)).filter(pk=pk).first()
    if elegido is None and actual is not None and actual.contacto_id == pk:
        elegido = actual.contacto
    if elegido is None:
        raise ValidationError({"contacto": ["Elige un contacto activo."]})
    return elegido


def _persona(pk: int, contacto: Contacto) -> PersonaDeContacto:
    persona = PersonaDeContacto.objects.filter(pk=pk, contacto=contacto).first()
    if persona is None:
        raise ValidationError({"persona": ["Esa persona no es de ese contacto."]})
    return persona


def _responsable(pk: int, actual: Oportunidad | None = None):
    """Un usuario activo; en la edición, también el responsable que ya tenía."""
    usuarios = get_user_model().objects
    elegido = usuarios.filter(pk=pk, is_active=True).first()
    if elegido is None and actual is not None and actual.responsable_id == pk:
        elegido = actual.responsable
    if elegido is None:
        raise ValidationError({"responsable": ["Elige un responsable activo."]})
    return elegido


def _documento(usuario, ref: str):
    """El objeto de «app.modelo:pk», si existe y el usuario lo ve; si no, el error de una referencia que no sirve."""
    etiqueta, _, pk = ref.partition(":")
    app_label, _, modelo = etiqueta.partition(".")
    try:
        if not (app_label and modelo and pk):
            raise ObjectDoesNotExist
        tipo = ContentType.objects.get_by_natural_key(app_label, modelo)
        return permisos.exigir(usuario, tipo.get_object_for_this_type(pk=pk))
    except (ObjectDoesNotExist, ValidationError, ValueError, TypeError, AttributeError, Http404):
        raise ValidationError({"documento": ["Ese documento no existe o no se puede ver."]}) from None


def _periodo_json(periodo) -> dict | None:
    if periodo is None:
        return None
    return {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat(), "etiqueta": periodo.etiqueta}


Responsable = Literal["yo", "sin", "todas"] | int


def _responsable_pedido(valor: Responsable) -> str | int:
    return "" if valor == "todas" else valor


class CrearIn(Entrada):
    """Sin `responsable` queda sin responsable; sin `etapa`, la de entrada (la primera abierta)."""

    titulo: str = Field(min_length=1, max_length=200)
    contacto: int = Field(description="Id de un contacto activo que el usuario ve.")
    persona: int | None = Field(None, description="Id de una persona de ese contacto.")
    responsable: int | None = Field(None, description="Id de un usuario activo.")
    monto: Decimal = Field(Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    moneda: str | None = Field(None, description="Una de EMBUDO_MONEDAS; sin ella, MXN.")
    probabilidad: int | None = Field(None, ge=0, le=100, description="Vacía: la de la etapa.")
    cierre_estimado: date | None = None
    origen: str = Field("", description="Uno de embudo.origenes del CRM; vacío, sin dato.")
    notas: str = ""
    etapa: int | None = Field(None, description="Id de una etapa abierta y activa (embudo.etapas).")


@accion("embudo.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="embudo.creada",
        servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta una oportunidad abierta con un contacto. La etapa del alta queda en su historial."""
    contacto = _contacto(usuario, datos.contacto)
    campos = {
        "titulo": datos.titulo, "contacto": contacto, "monto": datos.monto, "probabilidad": datos.probabilidad,
        "cierre_estimado": datos.cierre_estimado, "origen": datos.origen, "notas": datos.notas,
    }  # fmt: skip
    if datos.moneda is not None:
        campos["moneda"] = datos.moneda
    if datos.persona is not None:
        campos["persona"] = _persona(datos.persona, contacto)
    if datos.responsable is not None:
        campos["responsable"] = _responsable(datos.responsable)
    if datos.etapa is not None:
        etapa = Etapa.objects.filter(pk=datos.etapa, activa=True, tipo=TipoEtapa.ABIERTA).first()
        if etapa is None:
            raise ValidationError({"etapa": ["Elige una etapa abierta y activa."]})
        campos["etapa"] = etapa
    return servicios.crear(usuario, campos)


class EditarIn(Entrada):
    """Solo cambian los campos que vienen; `null` explícito en persona, responsable, probabilidad o cierre_estimado los
    vacía. La etapa no se cambia aquí: es embudo.mover."""

    id: int
    titulo: str = Field("", min_length=1, max_length=200)
    contacto: int = 0
    persona: int | None = None
    responsable: int | None = None
    monto: Decimal = Field(Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    moneda: str = ""
    probabilidad: int | None = Field(None, ge=0, le=100)
    cierre_estimado: date | None = None
    origen: str = ""
    notas: str = ""


@accion("embudo.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Oportunidad,
        evento="embudo.editada", servicio=servicios.editar)  # fmt: skip
def editar(usuario, o: Oportunidad, datos: EditarIn):
    """Cambia los datos de una oportunidad. Al cambiar de contacto, la persona de otro contacto no se queda."""
    dados = datos.model_fields_set - {"id"}
    campos = {nombre: getattr(datos, nombre) for nombre in dados - {"contacto", "persona", "responsable"}}
    contacto = o.contacto
    if "contacto" in dados:
        contacto = campos["contacto"] = _contacto(usuario, datos.contacto, o)
    if "persona" in dados:
        campos["persona"] = None if datos.persona is None else _persona(datos.persona, contacto)
    elif contacto.pk != o.contacto_id and o.persona_id:
        campos["persona"] = None
    if "responsable" in dados:
        campos["responsable"] = None if datos.responsable is None else _responsable(datos.responsable, o)
    return servicios.editar(o, usuario, campos)


class MoverIn(Entrada):
    """Perder por aquí pide `motivo`; ganar y perder también tienen su acción."""

    id: int
    etapa: int = Field(description="Id de una etapa activa (embudo.etapas).")
    motivo: int | None = Field(None, description="Id de un motivo de pérdida activo (embudo.motivos).")
    nota: str = Field("", max_length=1000)
    probabilidad: int | None = Field(None, ge=0, le=100, description="Se fija al llegar; sin ella se conserva.")


@accion("embudo.mover", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=MoverIn, modelo=Oportunidad,
        evento="embudo.movida", servicio=servicios.mover)  # fmt: skip
def mover(usuario, o: Oportunidad, datos: MoverIn):
    """Pasa la oportunidad a otra etapa. Una etapa de pérdida exige el motivo; ganar o perder fija la fecha de cierre
    y volver a una abierta quita cierre y motivo."""
    etapa = _etapa(datos.etapa)
    if o.etapa_id == etapa.pk:
        raise ValidationError(f"«{o}» ya estaba en «{o.etapa}».")
    return servicios.mover(
        o, etapa, usuario, motivo=_motivo(datos.motivo), nota=datos.nota, probabilidad=datos.probabilidad
    )


class GanarIn(Entrada):
    id: int
    nota: str = Field("", max_length=1000)


@accion("embudo.ganar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=GanarIn, modelo=Oportunidad,
        evento="embudo.ganada", servicio=servicios.ganar)  # fmt: skip
def ganar(usuario, o: Oportunidad, datos: GanarIn):
    """Pasa la oportunidad a la primera etapa ganada activa, con cierre hoy."""
    return servicios.ganar(o, usuario, nota=datos.nota)


class PerderIn(Entrada):
    id: int
    motivo: int = Field(description="Id de un motivo de pérdida activo (embudo.motivos).")
    nota: str = Field("", max_length=1000)


@accion("embudo.perder", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=PerderIn, modelo=Oportunidad,
        evento="embudo.perdida", servicio=servicios.perder)  # fmt: skip
def perder(usuario, o: Oportunidad, datos: PerderIn):
    """Pasa la oportunidad a la primera etapa perdida activa con su motivo y nota. Se puede reabrir."""
    return servicios.perder(o, usuario, _motivo(datos.motivo), nota=datos.nota)


class ReabrirIn(Entrada):
    id: int
    etapa: int | None = Field(
        None, description="Una etapa abierta y activa; sin ella, la última abierta en que estuvo."
    )
    nota: str = Field("", max_length=1000)


@accion("embudo.reabrir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReabrirIn, modelo=Oportunidad,
        evento="embudo.reabierta", servicio=servicios.reabrir)  # fmt: skip
def reabrir(usuario, o: Oportunidad, datos: ReabrirIn):
    """De ganada o perdida a una abierta. Quita la fecha de cierre y el motivo; quedan en el historial."""
    etapa = None
    if datos.etapa is not None:
        etapa = Etapa.objects.filter(pk=datos.etapa, activa=True).first()
        if etapa is None:
            raise ValidationError({"etapa": ["Esa etapa no existe o está desactivada."]})
    return servicios.reabrir(o, usuario, etapa, nota=datos.nota)


class EnlazarDocumentoIn(Entrada):
    id: int
    documento: str | None = Field(description="«app.modelo:pk» del documento que el usuario ve; null lo quita.")


@accion("embudo.enlazar_documento", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EnlazarDocumentoIn,
        modelo=Oportunidad, evento="embudo.documento_enlazado", servicio=servicios.enlazar_documento)  # fmt: skip
def enlazar_documento(usuario, o: Oportunidad, datos: EnlazarDocumentoIn):
    """Apunta la oportunidad a su cotización o pedido; null quita el enlace."""
    documento = None if datos.documento is None else _documento(usuario, datos.documento)
    return servicios.enlazar_documento(o, usuario, documento)


class CrearDocumentoIn(Entrada):
    id: int


@accion("embudo.crear_documento", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearDocumentoIn,
        modelo=Oportunidad, evento="embudo.documento_creado", errores=(ImproperlyConfigured,),
        servicio=servicios.crear_documento)  # fmt: skip
def crear_documento(usuario, o: Oportunidad, datos: CrearDocumentoIn):
    """Crea el documento del CRM (la cotización de ventas, según DJANGOM["EMBUDO_CREAR_DOCUMENTO"]) a partir de la
    oportunidad y lo enlaza. Sin esa función configurada, la acción se rechaza; sin el permiso de
    DJANGOM["EMBUDO_PERMISO_DOCUMENTO"] (ventas.editar por defecto), también, antes de tocar nada."""
    permiso = servicios.permiso_de_documento()
    if permiso and not permisos.puede(usuario, permiso):
        texto = ajuste("EMBUDO_TEXTO_DOCUMENTO", "Crear cotización")
        raise SinPermiso(f"«{texto}» pide el permiso {permiso}.")
    return servicios.crear_documento(o, usuario)


class ListaIn(PeriodoIn, PaginaIn):
    """Los filtros de la lista. El periodo es el de cierre: la fecha real de una cerrada o el cierre estimado de una
    abierta. Sin `estado`, las abiertas (todas si se da `etapa`)."""

    q: str = Field("", max_length=120, description="Texto en título, contacto o notas.")
    estado: Literal["abiertas", "ganadas", "perdidas", "todas"] | None = None
    etapa: int | None = None
    responsable: Responsable = Field("todas", description="«yo», «sin», «todas» o el id de una persona.")
    origen: str = ""

    def consulta(self) -> dict:
        params = {"q": self.q, "responsable": str(_responsable_pedido(self.responsable)), "origen": self.origen}
        if self.estado:
            params["estado"] = self.estado
        if self.etapa is not None:
            params["etapa"] = str(self.etapa)
        return {**params, **self.parametros(consultas.PREFIJO_CIERRE)}


@accion("embudo.lista", permiso=VER, efecto=Efecto.LEE, entrada=ListaIn, version=2)
def lista(usuario, datos: ListaIn):
    """La lista de oportunidades con los filtros de la pantalla. Trae la página (`total`, `siguiente`, `ocultas`)."""
    if datos.origen and datos.origen not in dict(origenes()):
        raise ValidationError({"origen": [f"Origen desconocido: {datos.origen!r}."]})
    qs, filtros, periodo = consultas.filtrar(usuario, datos.consulta())
    filas, pagina = paginar(qs, datos)
    return {
        **pagina,
        "oportunidades": [resumen(o) for o in filas],
        "filtros": {k: v for k, v in filtros.items() if k != "aviso"},
        "periodo": _periodo_json(periodo),
        "aviso": filtros["aviso"],
    }


class TableroIn(Entrada):
    responsable: Responsable = Field("todas", description="«yo», «sin», «todas» o el id de una persona.")
    limite: int | None = Field(None, ge=1, le=TOPE, description="Tarjetas por columna; sin él, EMBUDO_TABLERO_LIMITE.")


@accion("embudo.tablero", permiso=VER, efecto=Efecto.LEE, entrada=TableroIn)
def tablero(usuario, datos: TableroIn):
    """El kanban: una columna por etapa activa. Las abiertas van todas y las cerradas solo las del mes en curso; cada
    columna trae `total` y `ocultas` (las que pasan de `limite`). Sin `pagina`: es una vista de columnas y cada una se
    acota por su cuenta; para recorrer las oportunidades, `embudo.lista` pagina."""
    peticion = HttpRequest()
    peticion.user = usuario
    pedido = _responsable_pedido(datos.responsable)
    peticion.GET = QueryDict(urlencode({"responsable": pedido}) if pedido != "" else "")
    kanban = TableroEmbudo()
    if datos.limite:
        kanban.limite = datos.limite
    kanban.preparar(peticion)
    etapas = {str(e.pk): e for e in kanban.etapas}
    return {
        "columnas": [
            {
                "etapa": _etapa_json(etapas[c.columna.valor]),
                "total": c.total,
                "ocultas": c.ocultas,
                "oportunidades": [resumen(t.objeto) for t in c.tarjetas],
            }
            for c in kanban.armar(peticion, False)
            if c.columna.valor in etapas
        ]
    }


class DetalleIn(Entrada):
    id: int


@accion("embudo.detalle", permiso=VER, efecto=Efecto.LEE, entrada=DetalleIn, modelo=Oportunidad)
def detalle(usuario, o: Oportunidad, datos: DetalleIn):
    """Una oportunidad con su línea de etapas (cuánto estuvo en cada una), su documento y, si está cerrada, la etapa a
    la que volvería al reabrir. El historial de cambios es de djangom.auditoria."""
    documento = o.documento if o.documento_id else None
    return {
        **resumen(o),
        "persona": None if o.persona is None else {"id": o.persona_id, "nombre": str(o.persona)},
        "notas": o.notas,
        "nota_perdida": o.nota_perdida,
        "etapa_desde": _momento(o.etapa_desde),
        "creado": _momento(o.creado),
        "actualizado": _momento(o.actualizado),
        "documento": None
        if documento is None
        else {
            "ref": f"{o.documento_tipo.app_label}.{o.documento_tipo.model}:{o.documento_id}",
            "texto": str(documento),
        },
        "linea": [
            {
                "etapa": None if paso["etapa"] is None else {"id": paso["etapa"].pk, "nombre": paso["etapa"].nombre},
                "desde": _momento(paso["desde"]),
                "hasta": _momento(paso["hasta"]),
                "dias": paso["dias"],
                "quien": str(paso["quien"]),
                "actual": paso["actual"],
            }
            for paso in consultas.linea_de_etapas(o)
        ],
        "reabriria_en": None if o.etapa.abierta else _etapa_json(servicios.ultima_abierta(o)),
    }


@accion("embudo.ultima_abierta", permiso=VER, efecto=Efecto.LEE, entrada=DetalleIn, modelo=Oportunidad,
        servicio=servicios.ultima_abierta)  # fmt: skip
def ultima_abierta(usuario, o: Oportunidad, datos: DetalleIn):
    """La última etapa abierta y activa en que estuvo la oportunidad, o null si nunca estuvo en una."""
    return _etapa_json(servicios.ultima_abierta(o))


@accion("embudo.etapa_inicial", permiso=VER, efecto=Efecto.LEE, servicio=servicios.etapa_inicial)
def etapa_inicial(usuario, datos):
    """La etapa en que nace una oportunidad: la primera abierta activa."""
    return _etapa_json(servicios.etapa_inicial())


@accion("embudo.creador_de_documento", permiso=VER, efecto=Efecto.LEE, servicio=servicios.creador_de_documento)
def creador_de_documento(usuario, datos):
    """Si este CRM sabe crear el documento de una oportunidad (embudo.crear_documento) y cómo lo llama la pantalla."""
    return {
        "configurado": servicios.creador_de_documento() is not None,
        "texto": ajuste("EMBUDO_TEXTO_DOCUMENTO", "Crear cotización"),
    }


@accion("embudo.etapas", permiso=VER, efecto=Efecto.LEE)
def etapas(usuario, datos):
    """Las etapas activas del embudo, en orden: sus ids sirven para crear, mover y reabrir."""
    return {"etapas": [_etapa_json(e) for e in Etapa.objects.filter(activa=True).order_by("orden", "pk")]}


@accion("embudo.motivos", permiso=VER, efecto=Efecto.LEE)
def motivos(usuario, datos):
    """Los motivos de pérdida activos: sus ids sirven para embudo.perder y embudo.mover."""
    return {"motivos": [{"id": m.pk, "nombre": m.nombre} for m in MotivoPerdida.objects.filter(activo=True)]}


class IndicadoresIn(PeriodoIn):
    """Sin periodo, el año en curso. Los montos son de una moneda (`moneda`, la primera de EMBUDO_MONEDAS por defecto)."""

    moneda: str | None = None
    responsable: Responsable = Field("todas", description="«yo», «sin», «todas» o el id de una persona.")


@accion("embudo.indicadores", permiso=VER, efecto=Efecto.LEE, entrada=IndicadoresIn)
def indicadores(usuario, datos: IndicadoresIn):
    """Los indicadores del tablero: pronóstico ponderado por mes, embudo de hoy, conversión, tiempo en cada etapa,
    cierres y motivos de pérdida."""
    hoy = timezone.localdate()
    monedas = consultas.monedas_del_embudo()
    moneda = datos.moneda or monedas[0]
    if moneda not in monedas:
        raise ValidationError({"moneda": [f"Moneda desconocida: {moneda!r}. Las del embudo: {', '.join(monedas)}."]})
    periodo = periodo_de(datos.parametros(), hoy, defecto="este_anio")
    qs = consultas.por_responsable(
        permisos.visibles(usuario, Oportunidad), usuario, _responsable_pedido(datos.responsable)
    )
    pron = calculo.pronostico(qs, periodo, moneda, hoy)
    foto = calculo.embudo_hoy(qs, moneda)
    conv = calculo.conversion(qs, periodo)
    cierres = calculo.cierres(qs, periodo, moneda)
    return {
        "periodo": _periodo_json(periodo),
        "moneda": moneda,
        "pronostico": {
            "ganado": _dinero(pron.ganado),
            "ponderado": _dinero(pron.ponderado),
            "bruto": _dinero(pron.bruto),
            "total": _dinero(pron.total),
            "sin_cierre": pron.sin_cierre,
            "atrasadas": pron.atrasadas,
            "meses": [
                {
                    "anio": m.anio,
                    "mes": m.mes,
                    "etiqueta": m.etiqueta,
                    "ganado": _dinero(m.ganado),
                    "ponderado": _dinero(m.ponderado),
                    "bruto": _dinero(m.bruto),
                    "total": _dinero(m.total),
                    "abiertas": m.abiertas,
                    "ganadas": m.ganadas,
                }
                for m in pron.meses
            ],
        },
        "embudo_hoy": {
            "cantidad": foto.cantidad,
            "monto": _dinero(foto.monto),
            "ponderado": _dinero(foto.ponderado),
            "otras_monedas": foto.otras_monedas,
            "etapas": [
                {
                    "etapa": _etapa_json(f.etapa),
                    "cantidad": f.cantidad,
                    "monto": _dinero(f.monto),
                    "ponderado": _dinero(f.ponderado),
                }
                for f in foto.filas
            ],
        },
        "conversion": {
            "creadas": conv.creadas,
            "ganadas": conv.ganadas,
            "perdidas": conv.perdidas,
            "abiertas": conv.abiertas,
            "tasa_ganada": conv.tasa_ganada,
            "pasos": [{"titulo": p.titulo, "cantidad": p.cantidad, "tasa": p.tasa} for p in conv.pasos],
        },
        "tiempos": [
            {"etapa": _etapa_json(t.etapa), "dias": t.dias, "estancias": t.estancias}
            for t in calculo.tiempos_por_etapa(qs, periodo)
        ],
        "cierres": {
            "ganadas": cierres.ganadas,
            "monto_ganado": _dinero(cierres.monto_ganado),
            "perdidas": cierres.perdidas,
            "monto_perdido": _dinero(cierres.monto_perdido),
            "tasa_exito": cierres.tasa_exito,
        },
        "motivos_perdida": [
            {"motivo": m.motivo, "cantidad": m.cantidad, "monto": _dinero(m.monto)}
            for m in calculo.motivos_perdida(qs, periodo, moneda)
        ],
    }
