"""Escritura y lectura de la bitácora (djangom.auditoria.models.Registro).

Escritura explícita desde los servicios, dentro de su transacción: foto() antes de cambiar, cambios_entre() para el
diff y registrar() para escribir. Un modelo que prefiera no armar la foto a mano hereda de Auditado y llama a
auditar() después de guardar. Lectura: historial() de un objeto, registros_de() un modelo, y ultimo_paso_a() como
Subquery anotable (Creativo: un cancelado cuenta en el periodo de su último paso a Cancelado).
"""

from collections.abc import Iterable
from uuid import UUID

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import CharField, OuterRef, Subquery, Value
from django.db.models.functions import Cast, Replace

from djangom import contexto

from ._valores import a_json, normal
from .models import Evento, Registro

__all__ = [
    "Auditado",
    "Evento",
    "Registro",
    "cambios_entre",
    "foto",
    "historial",
    "nuevo_registro",
    "registrar",
    "registros_de",
    "ultimo_paso_a",
]

# Eventos que sin cambios no dicen nada: guardar sin cambiar no ensucia la bitácora (Creativo, CambioPago).
EVENTOS_DE_CAMBIO = (Evento.CAMPO, Evento.ESTADO)
_FALTA = object()


# --- Llave del objeto ------------------------------------------------------------------------------------------


def _pk_es_uuid(modelo) -> bool:
    pk = modelo._meta.pk
    return isinstance(pk.target_field if pk.is_relation else pk, models.UUIDField)


def clave(objeto) -> str:
    """El object_id con que se guarda un objeto: su pk como texto; un UUID, sin guiones (ver Registro)."""
    if objeto.pk is None:
        raise ValueError("El objeto no tiene pk: guárdalo antes de registrarlo en la bitácora.")
    return UUID(str(objeto.pk)).hex if _pk_es_uuid(type(objeto)) else str(objeto.pk)


def _clave_externa(modelo):
    """La pk de la consulta de afuera, como texto comparable con object_id en SQLite y en Postgres."""
    texto = Cast(OuterRef("pk"), output_field=CharField())
    return Replace(texto, Value("-"), Value("")) if _pk_es_uuid(modelo) else texto


# --- Fotos y diferencias ---------------------------------------------------------------------------------------


def _campos(modelo, nombres: Iterable[str]) -> list:
    campos = []
    for nombre in nombres:
        campo = modelo._meta.get_field(nombre)
        if not getattr(campo, "concrete", False) or campo.many_to_many:
            raise ValueError(f"{modelo.__name__}.{nombre}: solo se auditan campos concretos (no M2M ni inversos).")
        campos.append(campo)
    return campos


def foto(objeto, campos: Iterable[str]) -> dict:
    """Los valores crudos de `campos` (una FK, por su id): lo que hay que tomar antes de cambiar el objeto."""
    return {campo.name: getattr(objeto, campo.attname) for campo in _campos(type(objeto), campos)}


def _vacio(valor) -> bool:
    return valor is None or valor == ""


def _texto_fk(campo, valor, fuente) -> dict | None:
    """{"pk", "texto"} de una FK. El texto sale del objeto ya cargado en `fuente` si es el mismo; si no, de una
    consulta (solo para las FK que cambiaron)."""
    if _vacio(valor):
        return None
    if isinstance(fuente, models.Model) and campo.is_cached(fuente):
        relacionado = campo.get_cached_value(fuente)
        if relacionado is not None and normal(campo, getattr(relacionado, campo.target_field.attname)) == normal(
            campo, valor
        ):
            return {"pk": a_json(valor), "texto": texto_de(relacionado)}
    relacionado = campo.related_model._base_manager.filter(**{campo.target_field.attname: valor}).first()
    return {"pk": a_json(valor), "texto": texto_de(relacionado) if relacionado is not None else ""}


def texto_de(objeto) -> str:
    """Cómo se nombra un objeto relacionado en la bitácora. Un usuario, por su nombre completo como en el detalle
    («Dante Demo») y no por su username, que es lo que da str() (hatch-crm 2026-10-27)."""
    if isinstance(objeto, get_user_model()):
        completo = getattr(objeto, "get_full_name", None)  # AbstractBaseUser no lo trae
        return (completo() if completo else "") or objeto.get_username()
    return str(objeto)


def cambios_entre(antes, despues, campos: Iterable[str], modelo=None) -> dict:
    """{campo: [antes, después]} de los campos que cambiaron, con valores JSON (ver Registro).

    `antes` y `despues` son instancias o fotos (foto()); con dos fotos hace falta `modelo`. Compara con el
    to_python del campo: "100" contra Decimal("100.00") no es un cambio, y None contra "" tampoco. Un campo que
    falta en una foto (diferido al cargar) no se compara.
    """
    modelo = modelo or next((type(x) for x in (despues, antes) if isinstance(x, models.Model)), None)
    if modelo is None:
        raise ValueError("Con dos fotos, cambios_entre necesita el modelo.")
    resultado = {}
    for campo in _campos(modelo, campos):
        # Primero `antes`: si le falta el campo no se lee `despues`, que con el campo diferido haría una consulta.
        a = _valor(antes, campo)
        d = _FALTA if a is _FALTA else _valor(despues, campo)
        if d is _FALTA or (_vacio(a) and _vacio(d)) or normal(campo, a) == normal(campo, d):
            continue
        if campo.is_relation:
            resultado[campo.name] = [_texto_fk(campo, a, antes), _texto_fk(campo, d, despues)]
        else:
            resultado[campo.name] = [a_json(normal(campo, a)), a_json(normal(campo, d))]
    return resultado


def _valor(fuente, campo):
    if isinstance(fuente, models.Model):
        return getattr(fuente, campo.attname)
    return fuente.get(campo.name, fuente.get(campo.attname, _FALTA))


# --- Escritura -------------------------------------------------------------------------------------------------


def _valor_de_estado(valor) -> str:
    if isinstance(valor, dict):  # FK
        valor = valor.get("pk")
    return "" if valor is None else str(valor)


def nuevo_registro(
    objeto,
    usuario=None,
    evento: str = Evento.CAMPO,
    cambios: dict | None = None,
    nota: str = "",
    *,
    estado: str = "",
    origen: str = "",
    datos: dict | None = None,
    fecha=None,
) -> Registro:
    """El Registro sin guardar, para bulk_create de muchos objetos a la vez (Creativo: pagar una relación).

    `estado` nombra el campo de estado dentro de `cambios`: su valor nuevo queda en columnas con índice para
    ultimo_paso_a. Si ese campo no cambió, el registro se escribe sin estado. `usuario` puede ser request.user:
    un anónimo cuenta como sin usuario.
    """
    cambios = cambios or {}
    ctx = contexto.actual()
    if usuario is not None and not getattr(usuario, "is_authenticated", True):
        usuario = None
    registro = Registro(
        content_type=ContentType.objects.get_for_model(objeto),
        object_id=clave(objeto),
        objeto_texto=str(objeto)[:200],
        evento=evento,
        usuario=usuario,
        cambios=cambios,
        nota=nota,
        origen=origen,
        datos=datos or {},
        via=ctx.via,
        token_id=ctx.token_id,
    )
    if fecha is not None:
        registro.fecha = fecha
    if estado and estado in cambios:
        registro.estado_campo = estado
        registro.estado_valor = _valor_de_estado(cambios[estado][1])
    return registro


def registrar(
    objeto,
    usuario=None,
    evento: str = Evento.CAMPO,
    cambios: dict | None = None,
    nota: str = "",
    *,
    estado: str = "",
    origen: str = "",
    datos: dict | None = None,
    fecha=None,
) -> Registro | None:
    """Escribe un evento en la bitácora del objeto, en la transacción en curso. Va dentro del
    `transaction.atomic` del servicio que hace el cambio: si el cambio se revierte, el registro también.

    Un cambio de campo o de estado sin cambios ni nota no se escribe y devuelve None: guardar sin cambiar no
    ensucia la bitácora (Creativo). Una nota libre exige texto.
    """
    nota = (nota or "").strip()
    if evento == Evento.NOTA and not nota:
        raise ValueError("Una nota en la bitácora necesita texto.")
    if evento in EVENTOS_DE_CAMBIO and not cambios and not nota:
        return None
    registro = nuevo_registro(
        objeto, usuario, evento, cambios, nota, estado=estado, origen=origen, datos=datos, fecha=fecha
    )
    registro.save()
    return registro


class Auditado:
    """Mixin para modelos que rastrean campos declarados: `class Pedido(Auditado, models.Model)` con
    `campos_auditados = ("estatus", "total", "cliente")`.

    Al cargarse de la base guarda la foto de esos campos (sin consultas: solo lo ya cargado; un campo diferido no
    se compara). Después de guardar, el servicio llama a `auditar(usuario, ...)`: compara contra la foto, escribe
    el registro y toma la foto nueva. Un objeto recién creado (sin foto) se registra como Creado con sus valores.
    No escribe nada por su cuenta: save() no audita.
    """

    campos_auditados: tuple[str, ...] = ()

    @classmethod
    def from_db(cls, db, field_names, values):
        instancia = super().from_db(db, field_names, values)
        instancia._foto_auditoria = instancia._foto_cargada()
        return instancia

    def _foto_cargada(self) -> dict:
        return {
            campo.name: self.__dict__[campo.attname]
            for campo in _campos(type(self), self.campos_auditados)
            if campo.attname in self.__dict__
        }

    def cambios_auditados(self) -> dict:
        """Los cambios de campos_auditados desde que se cargó (o desde el último auditar())."""
        antes = getattr(self, "_foto_auditoria", None)
        if antes is None:
            antes = dict.fromkeys(self.campos_auditados)
        return cambios_entre(antes, self, self.campos_auditados)

    def auditar(self, usuario=None, evento: str | None = None, nota: str = "", **extra) -> Registro | None:
        """Registra lo que cambió. Sin `evento`: Creado si es nuevo, Cambio de estado si cambió el campo `estado`
        (extra), Cambio de campo en lo demás. `extra` son los argumentos con nombre de registrar()."""
        nuevo = getattr(self, "_foto_auditoria", None) is None
        cambios = self.cambios_auditados()
        if evento is None:
            if nuevo:
                evento = Evento.CREADO
            else:
                evento = Evento.ESTADO if extra.get("estado") in cambios else Evento.CAMPO
        registro = registrar(self, usuario, evento, cambios, nota, **extra)
        self._foto_auditoria = self._foto_cargada()
        return registro


# --- Lectura ---------------------------------------------------------------------------------------------------


def registros_de(modelo) -> models.QuerySet:
    """Todos los registros de un modelo (clase o instancia), del más reciente al más viejo."""
    return Registro.objects.filter(content_type=ContentType.objects.get_for_model(modelo)).select_related(
        "content_type", "usuario"
    )


def historial(objeto) -> models.QuerySet:
    """La bitácora de un objeto, del más reciente al más viejo, lista para la plantilla historial.html (trae el
    content_type y el usuario: mostrarla no hace una consulta por registro)."""
    return registros_de(objeto).filter(object_id=clave(objeto))


def ultimo_paso_a(modelo, campo: str, valores, columna: str = "fecha") -> Subquery:
    """Subquery anotable: la fecha (u otra `columna` del Registro) del último paso de cada objeto de `modelo` a
    uno de `valores` en el campo de estado `campo`. Cuenta los registros escritos con `estado=campo`, incluido el
    alta si se marcó así. None si nunca pasó.

        pedidos.annotate(cancelado_el=ultimo_paso_a(Pedido, "estatus", Estatus.CANCELADO))

    Es el último y no el primero: un objeto reabierto y vuelto a cerrar se cerró esa vez (Creativo).
    """
    if isinstance(valores, str) or not isinstance(valores, Iterable):
        valores = [valores]
    pasos = Registro.objects.filter(
        content_type=ContentType.objects.get_for_model(modelo),
        object_id=_clave_externa(modelo),
        estado_campo=campo,
        estado_valor__in=[_valor_de_estado(a_json(v)) for v in valores],
    ).order_by("-fecha", "-pk")
    return Subquery(pasos.values(columna)[:1])
