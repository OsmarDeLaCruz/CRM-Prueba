"""Gestión de cuentas como servicio: cambiar el rol de una cuenta y ajustar sus permisos sobre el rol.

Los roles los declara el código; lo que se guarda por cuenta es el ajuste (AjusteDePermisos): el nivel de un módulo en
lugar del que da su rol, para dar («esta vendedora sí ve reportes») o quitar («este no cotiza»). Lo usan las acciones
`permisos.asignar_rol`, `permisos.ajustes` y `permisos.guardar_ajustes`, y la pantalla de usuarios del proyecto.

Reglas, cada una de una escalada que coebsa arregló en uso real (095fe22, 6a889b4, 9e10415, 615b77a, ff63f90, f811d52,
11dfa25, f2306a1):

- Solo una persona: ninguna vía de agente cambia un rol ni un permiso (`contexto.es_agente`).
- Quien gestiona necesita «usuarios.administrar», releído de la base bajo el candado: un administrador pudo
  quitárselo hace un momento.
- Nadie gestiona a quien tiene más que él en algún módulo, contando los ajustes de esa cuenta, ni a un superusuario
  si no lo es.
- Nadie se cambia el rol ni se ajusta a sí mismo.
- Nadie deja a una cuenta con más de lo que él tiene. Se mide el resultado (rol + ajustes) módulo por módulo, así que
  devolverle al nivel de su rol lo que un administrador le quitó también cuenta como dar.
- El módulo de usuarios solo lo ajusta un administrador: dos gestores se devolvían entre sí lo quitado.
- `visto` (el rol que mostró la pantalla): si otra persona lo cambió desde entonces, no se pisa. Si el rol no cambia,
  no se reasigna.
- Los ajustes sobreviven a un cambio de rol: cambiarlo no borra lo que un administrador recortó (coebsa ff63f90).
- Siempre queda al menos una cuenta activa con «usuarios.administrar» (superusuario, rol `todo`, nivel en el módulo
  o permiso directo): un cambio de rol, un ajuste o una desactivación que la deje en cero no se guarda. Sin esto,
  dos gestores que se desactivaban a la vez dejaban el CRM sin quien dé de alta a nadie (auditoría 2026-11-08).

Candado: las filas de las dos cuentas con `select_for_update(of=("self",))`, en orden de pk para que dos gestores que
se tocan entre sí no se crucen; todo se valida después de bloquear. Cada cambio queda en la bitácora de la cuenta si
djangom.auditoria está instalado.

Ajustes (`DJANGOM`): PERMISOS_MODULO_USUARIOS (el módulo que da «usuarios.administrar»; ver acciones.py).
"""

from collections.abc import Mapping

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from djangom import contexto
from djangom.conf import ajuste

from . import nucleo
from ._registro import NIVELES, NOMBRE_NIVEL, registro
from .models import AjusteDePermisos

MODULO = ajuste("PERMISOS_MODULO_USUARIOS", "usuarios")
ADMINISTRAR = f"{MODULO}.administrar"
NO_VISTO = object()


def alcanza(actor, rol) -> bool:
    """¿El rol no da, en ningún módulo, más de lo que tiene `actor`? Un rol `todo`, solo para un administrador."""
    if rol is None:
        return True
    if rol.todo:
        return nucleo.es_admin(actor)
    return all(NIVELES.index(rol.nivel(m)) <= NIVELES.index(nucleo.nivel_de(actor, m)) for m in registro.modulos)


def exigir_gestionable(actor, cuenta) -> None:
    """ValidationError si `actor` no puede tocar la cuenta: superusuario solo por otro, y nadie con más que él."""
    if cuenta.is_superuser and not actor.is_superuser:
        raise ValidationError("Solo un superusuario cambia la cuenta de otro superusuario.")
    if not alcanza(actor, nucleo.rol_vigente_de_cuenta(cuenta)):
        raise ValidationError("No puedes cambiar la cuenta de alguien con más permisos que tú.")


def _solo_personas() -> None:
    if contexto.actual().es_agente:
        raise ValidationError("Los roles y permisos los cambia una persona en el CRM.", code="solo_personas")


def _bloquear(por, cuenta):
    """(quien gestiona, la cuenta), releídos de la base con sus filas bloqueadas y sus permisos sin caché."""
    User = get_user_model()
    filas = (
        User._default_manager.select_for_update(of=("self",))
        .filter(pk__in={por.pk, cuenta.pk})
        .order_by("pk")
        .prefetch_related("groups", "ajustes_de_permisos")
    )
    por_fila = cuenta_fila = None
    for fila in filas:
        if fila.pk == por.pk:
            por_fila = fila
        if fila.pk == cuenta.pk:
            cuenta_fila = fila
    if por_fila is None or cuenta_fila is None:
        raise ValidationError("La cuenta ya no existe.")
    nucleo.recargar(por_fila)
    if por_fila.pk == cuenta_fila.pk:
        raise ValidationError("Tu rol y tus permisos los cambia otra persona.")
    if not nucleo.puede(por_fila, ADMINISTRAR):
        raise ValidationError("Ya no tienes permiso para administrar usuarios.")
    exigir_gestionable(por_fila, cuenta_fila)
    return por_fila, cuenta_fila


def _exigir_administrador() -> None:
    """ValidationError si ya no queda ninguna cuenta activa que administre usuarios. Corre al final de la transacción
    del cambio, con las filas bloqueadas: si falla, el cambio no se guarda."""
    User = get_user_model()
    alcanza_modulo = NIVELES.index("administrar")
    roles = [r.nombre for r in registro.roles.values() if r.todo or NIVELES.index(r.nivel(MODULO)) >= alcanza_modulo]
    codigo = {"codename": nucleo.codigo_permiso(MODULO, "administrar"), "content_type__app_label": nucleo.APP}
    candidatos = (
        User._default_manager.filter(is_active=True)
        .filter(
            Q(is_superuser=True)
            | Q(groups__name__in=roles)
            | Q(ajustes_de_permisos__modulo=MODULO)
            | Q(**{f"user_permissions__{k}": v for k, v in codigo.items()})
            | Q(**{f"groups__permissions__{k}": v for k, v in codigo.items()})
        )
        .distinct()
        .order_by("-is_superuser", "pk")
    )
    if not any(nucleo.puede(nucleo.recargar(c), ADMINISTRAR) for c in candidatos.iterator()):
        raise ValidationError("Debe quedar al menos una cuenta activa que administre usuarios.", code="ultimo_admin")


def cambiar_activa(cuenta, activa: bool, *, por):
    """Activa o desactiva `cuenta` bajo el candado, con las reglas de gestión y sin dejar al CRM sin quien administre
    usuarios. Nadie se desactiva a sí mismo. Devuelve la cuenta releída."""
    if not activa and cuenta.pk == por.pk:
        raise ValidationError("No puedes desactivar tu propia cuenta.")
    with transaction.atomic():
        _, cuenta_fila = _bloquear(por, cuenta)
        if cuenta_fila.is_active != activa:
            cuenta_fila.is_active = activa
            cuenta_fila.save(update_fields=["is_active"])
            if not activa:
                _exigir_administrador()
    nucleo.olvidar(cuenta)
    return cuenta_fila


def _bitacora(cuenta, por, cambios: dict, nota: str = "") -> None:
    if apps.is_installed("djangom.auditoria"):
        from djangom.auditoria import Evento, registrar

        registrar(cuenta, por, Evento.CAMPO, cambios, nota)


def _texto(nivel: str) -> str:
    return NOMBRE_NIVEL.get(nivel, "Ninguno")


def _ajustes(cuenta) -> dict[str, str]:
    return {a.modulo: a.nivel for a in cuenta.ajustes_de_permisos.all()}


def cambiar_rol(cuenta, clave: str | None, *, por, visto=NO_VISTO):
    """Deja a `cuenta` en el rol `clave` (o sin rol con None), con las reglas del módulo. Devuelve la cuenta releída.

    `visto`: la clave del rol que mostró la pantalla (None si no tenía); si ya no es la vigente, ValidationError."""
    _solo_personas()
    rol = None
    if clave is not None:
        rol = registro.roles.get(clave)
        if rol is None:
            raise ValidationError({"rol": f"No existe el rol {clave!r}; los roles se declaran en el código."})
    with transaction.atomic():
        por_fila, cuenta_fila = _bloquear(por, cuenta)
        antes = nucleo.rol_de_cuenta(cuenta_fila)
        clave_antes = antes.clave if antes else None
        if visto is not NO_VISTO and clave_antes != (visto or None):
            raise ValidationError(
                "Alguien cambió el rol de esta cuenta mientras editabas: recarga.", code="rol_cambiado"
            )
        if clave_antes == clave:
            return cuenta_fila
        if not alcanza(por_fila, rol) or not alcanza(por_fila, nucleo.con_ajustes(rol, _ajustes(cuenta_fila).items())):
            raise ValidationError({"rol": "No puedes dar un rol con más permisos que el tuyo."})
        nucleo.asignar_rol(cuenta_fila, clave)
        getattr(cuenta_fila, "_prefetched_objects_cache", {}).pop("groups", None)
        _exigir_administrador()
        _bitacora(cuenta_fila, por, {"rol": [antes.nombre if antes else "", rol.nombre if rol else ""]})
    nucleo.olvidar(cuenta)
    return cuenta_fila


def ajustes_de(cuenta) -> list[dict]:
    """Por módulo registrado: el nivel que da su rol, el ajuste (None si no hay) y el vigente."""
    rol = nucleo.rol_de_cuenta(cuenta)
    propios = _ajustes(cuenta)
    vigente = nucleo.con_ajustes(rol, propios.items())
    return [
        {
            "modulo": m.clave,
            "nombre": m.nombre,
            "rol": rol.nivel(m.clave) if rol else "ninguno",
            "ajuste": propios.get(m.clave),
            "vigente": vigente.nivel(m.clave) if vigente else "ninguno",
        }
        for m in registro.modulos.values()
    ]


def guardar_ajustes(cuenta, ajustes: Mapping[str, str | None], *, por) -> list[dict]:
    """Ajusta el nivel de `cuenta` en cada módulo de `ajustes` ({módulo: nivel}, None para volver al de su rol); los
    módulos que no vienen no se tocan. Solo se guarda lo que difiere del rol. Devuelve `ajustes_de(cuenta)`."""
    _solo_personas()
    for modulo, nivel in ajustes.items():
        if modulo not in registro.modulos:
            raise ValidationError({"ajustes": f"Módulo sin registrar: {modulo!r}."})
        if nivel is not None and nivel not in NIVELES:
            raise ValidationError({"ajustes": f"Nivel inválido en {modulo!r}: {nivel!r}."})
    with transaction.atomic():
        por_fila, cuenta_fila = _bloquear(por, cuenta)
        rol = nucleo.rol_de_cuenta(cuenta_fila)
        if cuenta_fila.is_superuser or rol is None or rol.todo:
            raise ValidationError("A esta cuenta se le cambia el rol, no los permisos.")
        actuales = _ajustes(cuenta_fila)
        nuevos = dict(actuales)
        for modulo, nivel in ajustes.items():
            if nivel is None or nivel == rol.nivel(modulo):
                nuevos.pop(modulo, None)
            else:
                nuevos[modulo] = nivel
        antes, despues = nucleo.con_ajustes(rol, actuales.items()), nucleo.con_ajustes(rol, nuevos.items())
        cambios = {
            f"Permisos: {m.nombre}": [_texto(antes.nivel(m.clave)), _texto(despues.nivel(m.clave))]
            for m in registro.modulos.values()
            if antes.nivel(m.clave) != despues.nivel(m.clave)
        }
        if not nucleo.es_admin(por_fila):
            if antes.nivel(MODULO) != despues.nivel(MODULO):
                raise ValidationError({"ajustes": "El acceso a usuarios solo lo cambia un administrador."})
            if not alcanza(por_fila, despues):
                raise ValidationError({"ajustes": "No puedes dar a otra cuenta más de lo que tú tienes."})
        AjusteDePermisos.objects.filter(usuario=cuenta_fila).exclude(modulo__in=list(nuevos)).delete()
        for modulo, nivel in nuevos.items():
            if actuales.get(modulo) != nivel:
                AjusteDePermisos.objects.update_or_create(usuario=cuenta_fila, modulo=modulo, defaults={"nivel": nivel})
        _exigir_administrador()
        _bitacora(cuenta_fila, por, cambios)
    nucleo.olvidar(cuenta)
    cuenta_fila = get_user_model()._default_manager.prefetch_related("groups", "ajustes_de_permisos").get(pk=cuenta.pk)
    return ajustes_de(cuenta_fila)
