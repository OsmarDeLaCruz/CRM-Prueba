"""Escritura de djangom.organizacion. Errores: ValidationError con el texto para el usuario."""


from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.db.models import Q
from django.http import Http404

from djangom import contexto, uuid_fiscal
from djangom.auditoria import Evento, cambios_entre, foto, registrar

from .activa import opciones_de as _opciones_de
from .mixin import PorOrganizacion
from .models import ActivaDeAgente, Membresia, Organizacion

CAMPOS = ("nombre", "razon_social", "rfc", "regimen", "cp", "direccion", "telefono", "correo", "sitio", "logo", "leyenda",
          "color", "prefijo_folios", "extra")  # fmt: skip
# El logo no entra a la bitácora: es una imagen entera en base64.
CAMPOS_AUDITADOS = tuple(c for c in CAMPOS if c not in ("logo", "extra"))


def _db() -> str:
    return router.db_for_write(Organizacion)


def _aplicar(organizacion: Organizacion, datos: dict) -> None:
    for campo, valor in datos.items():
        if campo not in CAMPOS:
            raise ValueError(f"organizacion no escribe «{campo}».")
        setattr(organizacion, campo, valor)
    organizacion.full_clean()


def crear(usuario, datos: dict) -> Organizacion:
    """La da de alta. Quien la crea queda de miembro: si no, un administrador de módulo no vería lo que acaba de crear."""
    organizacion = Organizacion()
    _aplicar(organizacion, datos)
    with transaction.atomic(using=_db()):
        organizacion.save()
        Membresia.objects.create(usuario=usuario, organizacion=organizacion)
        registrar(organizacion, usuario, Evento.CREADO, nota=f"Organización {organizacion.nombre}.")
    return organizacion


def editar(organizacion: Organizacion, usuario, datos: dict) -> Organizacion:
    """Cambia sus datos. Los PDF que se generen de aquí en adelante salen con lo nuevo. Cambiar el prefijo abre series
    nuevas: las anteriores quedan donde iban."""
    antes = foto(organizacion, CAMPOS_AUDITADOS)
    _aplicar(organizacion, datos)
    with transaction.atomic(using=_db()):
        organizacion.save()
        registrar(organizacion, usuario, Evento.CAMPO, cambios_entre(antes, organizacion, CAMPOS_AUDITADOS))
    return organizacion


def _activo(organizacion: Organizacion, usuario, activo: bool, nota: str) -> Organizacion:
    if organizacion.activo != activo:
        with transaction.atomic(using=_db()):
            organizacion.activo = activo
            organizacion.save(update_fields=["activo", "actualizado"])
            registrar(organizacion, usuario, Evento.ESTADO, {"activo": [not activo, activo]}, nota=nota)
    return organizacion


def desactivar(organizacion: Organizacion, usuario) -> Organizacion:
    """Deja de ofrecerse y de aceptar documentos nuevos; sus documentos y saldos siguen ahí."""
    return _activo(organizacion, usuario, False, "Desactivada.")


def reactivar(organizacion: Organizacion, usuario) -> Organizacion:
    return _activo(organizacion, usuario, True, "Reactivada.")


def _exigir_contencion(actor, organizacion: Organizacion) -> None:
    """Nadie da lo que no tiene (cimejal, `contiene`): solo quien trabaja en esa organización reparte acceso a ella."""
    if organizacion.pk not in {o.pk for o in _opciones_de(actor)}:
        raise ValidationError("Solo quien pertenece a una organización da o quita acceso a ella.")


def agregar_miembro(organizacion: Organizacion, actor, miembro) -> Membresia:
    _exigir_contencion(actor, organizacion)
    with transaction.atomic(using=_db()):
        membresia, creada = Membresia.objects.get_or_create(usuario=miembro, organizacion=organizacion)
        if creada:
            registrar(organizacion, actor, Evento.NOTA, nota=f"Se agregó a {miembro.get_username()}.",
                      datos={"usuario": miembro.pk})  # fmt: skip
    return membresia


def quitar_miembro(organizacion: Organizacion, actor, miembro) -> None:
    _exigir_contencion(actor, organizacion)
    with transaction.atomic(using=_db()):
        borradas, _ = Membresia.objects.filter(usuario=miembro, organizacion=organizacion).delete()
        if borradas:
            registrar(organizacion, actor, Evento.NOTA, nota=f"Se quitó a {miembro.get_username()}.",
                      datos={"usuario": miembro.pk})  # fmt: skip


def elegir(usuario, pk: int | None) -> int | None:
    """Fija la activa de esta operación y, en una vía de agente, de las siguientes de esa credencial. En la web la guarda
    la vista, que es quien tiene la sesión. None es «Todas». Una organización ajena no existe: Http404."""
    ctx = contexto.actual()
    if pk is not None and pk not in {o.pk for o in _opciones_de(usuario)}:
        raise Http404("Organización no encontrada")
    if ctx.es_agente:
        filtro = {"usuario": usuario, "token_id": ctx.token_id}
        if pk is None:
            ActivaDeAgente.objects.filter(**filtro).delete()
        else:
            ActivaDeAgente.objects.update_or_create(**filtro, defaults={"organizacion_id": pk})
    contexto.fijar_organizacion(pk)
    return pk


def modelos_con_organizacion() -> list:
    return [m for m in apps.get_models() if issubclass(m, PorOrganizacion)]


def _exclusiones(omitidos: dict[str, set[int]]) -> dict[str, Q]:
    """Por modelo, el filtro de lo que se queda sin organización: los documentos omitidos y las filas que cuelgan de
    uno por su documento genérico (`GenericForeignKey`, como los pagos de una factura o de un gasto, y sus reversos),
    o su dinero contaría en una organización y el documento en ninguna. Es un filtro y no una lista de pks para que el
    UPDATE lo evalúe al correr: un pago creado en paralelo sobre un documento omitido también se queda fuera."""
    if not omitidos:
        return {}
    filtros = {label: Q(pk__in=pks) for label, pks in omitidos.items()}
    tipos = ContentType.objects.db_manager(_db())
    for modelo in modelos_con_organizacion():
        for campo in (c for c in modelo._meta.private_fields if isinstance(c, GenericForeignKey)):
            apunta = Q()
            for label, pks in omitidos.items():
                tipo = tipos.get_for_model(apps.get_model(label))
                apunta |= Q(**{campo.ct_field: tipo, f"{campo.fk_field}__in": [str(pk) for pk in pks]})
            label = modelo._meta.label_lower
            filtros[label] = filtros[label] | apunta if label in filtros else apunta
    return filtros


def asignar_huerfanos(organizacion: Organizacion, usuario) -> dict:
    """Pone `organizacion` a todo documento sin ninguna: lo de antes de abrir la segunda, que hasta aquí ve cualquiera.
    Devuelve {"asignados": {modelo: filas}, "omitidos": {modelo: [ids]}}. Se omite, y se queda sin organización, el
    documento cuyo CFDI ya vive en ella o en otro huérfano (`uuid_fiscal.en_choque_al_asignar`): se contaría dos veces.
    Con él se omiten sus pagos (`_exclusiones`). Cancelar uno de los dos y volver a correrlo lo resuelve. No es
    reversible por este camino: después, cada fila es de su organización."""
    asignados = {}
    with transaction.atomic(using=_db()):
        excluir = _exclusiones(uuid_fiscal.en_choque_al_asignar(organizacion, using=_db()))
        omitidos = {}
        for modelo in modelos_con_organizacion():
            label = modelo._meta.label_lower
            # QuerySet pelón: Pago prohíbe `update` en su manager para que nadie reescriba dinero, y esto no toca montos.
            huerfanas = models.QuerySet(modelo).using(_db()).filter(organizacion__isnull=True)
            filas = huerfanas.exclude(excluir[label]) if label in excluir else huerfanas
            if cuantas := filas.update(organizacion=organizacion):
                asignados[label] = cuantas
            if label in excluir and (pks := sorted(huerfanas.filter(excluir[label]).values_list("pk", flat=True))):
                omitidos[label] = pks
        registrar(organizacion, usuario, Evento.NOTA, nota="Documentos sin organización asignados.",
                  datos={**asignados, **({"omitidos_por_uuid": omitidos} if omitidos else {})})  # fmt: skip
    return {"asignados": asignados, "omitidos": omitidos}


def usuario_por_id(pk: int):
    """El usuario activo con ese id; si no, Http404."""
    usuario = get_user_model()._default_manager.filter(pk=pk, is_active=True).first()
    if usuario is None:
        raise Http404("Usuario no encontrado")
    return usuario
