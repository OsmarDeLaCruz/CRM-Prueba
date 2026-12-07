"""Acciones de roles y usuarios: la configuración de quién entra y con qué rol, para que un agente la lleve igual que
la pantalla de usuarios del proyecto (docs/plataforma.md, «Contratos → acciones», «la configuración también»).

Lectura (lee, «usuarios.ver»): roles (cada rol con su nivel en cada módulo) y usuarios (con su rol).
Escritura (configuracion, «usuarios.administrar»): asignar_rol, crear_usuario, activar y desactivar.
Ajuste por cuenta: `permisos.ajustes` (lee) y `permisos.guardar_ajustes` (configuracion); asignar_rol,
crear_usuario y guardar_ajustes son `solo_personas` y corren en `cuentas` (candado, reglas contra escaladas y bitácora).

El código manda sobre los roles: aquí no se crean ni se cambian, solo se asignan los registrados. Nadie da más de lo
que tiene: un rol se asigna solo si en cada módulo no pasa del nivel de quien lo asigna (un rol `todo`, solo un
administrador), y nadie toca la cuenta de alguien con más que él (un superusuario, solo otro). Nadie se desactiva a sí
mismo. La contraseña de una cuenta nueva la pone quien la crea y, con djangom.web, queda como temporal: se cambia al
entrar. No se guarda en la bitácora.

El módulo de permisos es PERMISOS_MODULO_USUARIOS («usuarios»), que djangom.permisos registra al arrancar salvo
PERMISOS_REGISTRAR_USUARIOS=False (el proyecto lo cuelga de un módulo suyo).
"""

from typing import Literal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Q
from pydantic import Field

from djangom.acciones import Efecto, Entrada, Secreto, accion

from . import cuentas, nucleo
from ._registro import registro

# El módulo se lee al cargar las acciones, como ADJUNTOS_MODULO: es de settings.
MODULO = cuentas.MODULO
VER = f"{MODULO}.ver"
ADMINISTRAR = cuentas.ADMINISTRAR
PERSONAS = "Los roles y permisos los cambia una persona en el CRM, no un agente."
# Una cuenta con contraseña es una puerta nueva al CRM: la abre una persona (auditoría 2026-11-08).
ALTAS = "Las cuentas nuevas las da de alta una persona en el CRM, no un agente."
ACCESO = "Quién entra al CRM lo decide una persona, no un agente."
TOPE = 200
User = get_user_model()

SIN_ACCION = {
    "rol_de": "consulta interna; el rol de cada cuenta lo da permisos.usuarios",
    "rol_de_cuenta": "lo da permisos.usuarios (`rol`)",
    "es_admin": "regla interna del ejecutor y del alcance por fila",
    "nombre_rol": "texto de la barra; permisos.usuarios da el rol",
    "olvidar": "interna: la llama asignar_rol",
    "partir": "interna de puede",
    "nombre_permiso": "interna: el nombre del auth.Permission",
    "puede": "la revisión del ejecutor en cada acción",
    "nivel_de": "lo da permisos.roles (niveles de cada rol)",
    "modulos_visibles": "el menú; permisos.roles da los módulos",
    "visibles": "el alcance por fila que aplica cada acción de lectura",
    "filtro_por": "el alcance al otro lado de un JOIN que aplica cada acción con agregados",
    "visibles_por": "el alcance al otro lado de un JOIN que aplica cada acción de lectura",
    "obtener": "el alcance por fila que aplica el ejecutor",
    "exigir": "el alcance por fila que aplica cada acción",
    "sincronizar": "el código manda: corre en cada migrate, no se dispara por acción",
    "alcance_de": "registro en código del alcance por fila, no es una operación",
    "codigo_permiso": "función pura: el codename de un permiso",
    "rol_de_grupos": "interna de rol_de y rol_de_cuenta",
    "padres_de": "consulta interna del alcance heredado (heredar_alcance): no es una operación",
    "asignar_rol": "la usan cuentas.cambiar_rol (permisos.asignar_rol) y crear_usuario",
    "con_ajustes": "función pura: el rol con los ajustes de una cuenta",
    "recargar": "interna de cuentas: relee al gestor bajo el candado",
    "rol_vigente_de_cuenta": "lo da permisos.ajustes (`vigente`)",
}
SIN_ACCION_CUENTAS = {
    "alcanza": "regla interna de cambiar_rol, guardar_ajustes y permisos.roles",
    "exigir_gestionable": "regla interna de cada acción que toca una cuenta",
}


def _rol_texto(rol) -> dict | None:
    return None if rol is None else {"clave": rol.clave, "nombre": rol.nombre}


def _cuenta(u) -> dict:
    return {
        "id": u.pk,
        "usuario": u.get_username(),
        "nombre": u.get_full_name(),
        "correo": getattr(u, "email", ""),
        "activo": u.is_active,
        "superusuario": u.is_superuser,
        "rol": _rol_texto(nucleo.rol_de_cuenta(u)),
    }


def _rol(actor, clave: str | None):
    if clave is None:
        return None
    rol = registro.roles.get(clave)
    if rol is None:
        raise ValidationError({"rol": f"No existe el rol {clave!r}; los roles se declaran en el código."})
    if not cuentas.alcanza(actor, rol):
        raise ValidationError({"rol": "No puedes dar un rol con más permisos que el tuyo."})
    return rol


@accion("permisos.roles", permiso=VER, efecto=Efecto.LEE)
def roles(usuario, datos):
    """Los roles que declara el código, con el nivel de cada uno en cada módulo; solo estos se pueden asignar."""
    modulos = list(registro.modulos.values())
    return {
        "modulos": [{"clave": m.clave, "nombre": m.nombre} for m in modulos],
        "roles": [
            {
                "clave": r.clave,
                "nombre": r.nombre,
                "todo": r.todo,
                "niveles": {m.clave: r.nivel(m.clave) for m in modulos},
                "puedes_asignar": cuentas.alcanza(usuario, r),
            }
            for r in registro.roles.values()
        ],  # fmt: skip
    }


class UsuariosIn(Entrada):
    q: str = Field("", max_length=100, description="Usuario, nombre o correo.")
    activos: bool | None = Field(None, description="Solo activas (true), solo inactivas (false) o todas.")
    rol: str = Field("", max_length=60, description="Clave de un rol; «sin» para las cuentas sin rol.")
    limite: int = Field(50, ge=1, le=TOPE)


@accion("permisos.usuarios", permiso=VER, efecto=Efecto.LEE, entrada=UsuariosIn)
def usuarios(usuario, datos: UsuariosIn):
    """Las cuentas con su rol, por usuario."""
    qs = User._default_manager.prefetch_related("groups").order_by(User.USERNAME_FIELD)
    if datos.q:
        filtro = Q(**{f"{User.USERNAME_FIELD}__icontains": datos.q})
        for campo in ("first_name", "last_name", "email"):
            if hasattr(User, campo):
                filtro |= Q(**{f"{campo}__icontains": datos.q})
        qs = qs.filter(filtro)
    if datos.activos is not None:
        qs = qs.filter(is_active=datos.activos)
    nombres_rol = [r.nombre for r in registro.roles.values()]
    if datos.rol == "sin":
        qs = qs.exclude(groups__name__in=nombres_rol)
    elif datos.rol:
        rol = registro.roles.get(datos.rol)
        if rol is None:
            raise ValidationError({"rol": f"No existe el rol {datos.rol!r}."})
        qs = qs.filter(groups__name=rol.nombre)
    filas = list(qs.distinct()[: datos.limite])
    total = qs.distinct().count() if len(filas) == datos.limite else len(filas)
    return {"usuarios": [_cuenta(u) for u in filas], "total": total}


class CuentaIn(Entrada):
    id: int


class AsignarIn(CuentaIn):
    rol: str | None = Field(..., max_length=60, description="Clave del rol (permisos.roles), o null para quitarlo.")


@accion("permisos.asignar_rol", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=AsignarIn, modelo=User,
        evento="permisos.rol_asignado", servicio=cuentas.cambiar_rol, solo_personas=PERSONAS)  # fmt: skip
def asignar_rol(usuario, cuenta, datos: AsignarIn):
    """Deja a la cuenta en un solo rol (o en ninguno). No da un rol con más permisos que el tuyo, no toca a quien
    tiene más que tú ni tu propia cuenta; los ajustes de la cuenta se conservan."""
    return _cuenta(cuentas.cambiar_rol(cuenta, datos.rol, por=usuario))


@accion("permisos.ajustes", permiso=VER, efecto=Efecto.LEE, entrada=CuentaIn, modelo=User,
        servicio=cuentas.ajustes_de)  # fmt: skip
def ajustes(usuario, cuenta, datos: CuentaIn):
    """Por módulo: el nivel que da el rol de la cuenta, su ajuste propio (null si no tiene) y el vigente."""
    return {"cuenta": _cuenta(cuenta), "modulos": cuentas.ajustes_de(cuenta)}


class AjustesIn(CuentaIn):
    ajustes: dict[str, Literal["ninguno", "ver", "editar", "administrar"] | None] = Field(
        ..., description="{módulo: nivel}; null vuelve al nivel del rol. Los módulos que no vienen no cambian."
    )


@accion("permisos.guardar_ajustes", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=AjustesIn, modelo=User,
        evento="permisos.ajustes_guardados", servicio=cuentas.guardar_ajustes, solo_personas=PERSONAS)  # fmt: skip
def guardar_ajustes(usuario, cuenta, datos: AjustesIn):
    """Da o quita a una cuenta un nivel en un módulo, sobre su rol. No das más de lo que tienes, no te ajustas a ti
    mismo y el módulo de usuarios solo lo ajusta un administrador."""
    return {"cuenta": _cuenta(cuenta), "modulos": cuentas.guardar_ajustes(cuenta, datos.ajustes, por=usuario)}


class CrearIn(Entrada):
    usuario: str = Field(min_length=1, max_length=150)
    nombre: str = Field("", max_length=150)
    apellidos: str = Field("", max_length=150)
    correo: str = Field("", max_length=254)
    contrasena: Secreto = Field(min_length=1, max_length=128, description="Temporal: se cambia al entrar.")
    rol: str | None = Field(None, max_length=60)


@accion("permisos.crear_usuario", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CrearIn, version=2,
        evento="permisos.usuario_creado", solo_personas=ALTAS)  # fmt: skip
def crear_usuario(usuario, datos: CrearIn):
    """Da de alta una cuenta activa con su rol. La contraseña queda como temporal: se cambia al entrar. Usuario y correo
    no se repiten sin distinguir mayúsculas.

    Devuelve, como toda acción, la cuenta como datos y no el objeto: {"id", "usuario", "nombre", "correo", "activo",
    "superusuario", "rol"}. Desde Python, el usuario es `User.objects.get(pk=hecho.valor["id"])`, con `hecho` lo que
    devuelve `acciones.ejecutar("permisos.crear_usuario", ...)`."""
    from djangom.web import unicidad

    nombre = User.normalize_username(datos.usuario.strip())
    correo = User._default_manager.normalize_email(datos.correo.strip())
    alias = router.db_for_write(User)
    with transaction.atomic(using=alias):
        # Quien da de alta, releído bajo candado: un administrador pudo quitarle el permiso hace un momento.
        actor = User._default_manager.using(alias).select_for_update(of=("self",)).filter(pk=usuario.pk).first()
        if actor is None or not nucleo.puede(nucleo.recargar(actor), ADMINISTRAR):
            raise ValidationError("Ya no tienes permiso para administrar usuarios.")
        rol = _rol(actor, datos.rol)
        unicidad.formar(alias, usuario=nombre, correo=correo)
        existentes = User._default_manager.using(alias)
        if existentes.filter(**{f"{User.USERNAME_FIELD}__iexact": nombre}).exists():
            raise ValidationError({"usuario": "Ya existe una cuenta con ese usuario."})
        campo_correo = User.get_email_field_name()
        if correo and existentes.filter(**{f"{campo_correo}__iexact": correo}).exists():
            raise ValidationError({"correo": "Otra cuenta ya usa ese correo."})
        cuenta = User(**{User.USERNAME_FIELD: nombre})
        for campo, valor in (("first_name", datos.nombre), ("last_name", datos.apellidos), (campo_correo, correo)):
            if hasattr(cuenta, campo):
                setattr(cuenta, campo, valor)
        try:
            validate_password(datos.contrasena, cuenta)
        except ValidationError as error:
            raise ValidationError({"contrasena": error.messages}) from None
        cuenta.set_password(datos.contrasena)
        cuenta.full_clean(exclude=["password"])
        cuenta.save(using=alias)
        if rol is not None:
            nucleo.asignar_rol(cuenta, rol.clave)
        if apps.is_installed("djangom.web"):
            from djangom.web.contrasena_temporal import marcar_contrasena_temporal

            marcar_contrasena_temporal(cuenta, por=actor)
    return _cuenta(cuenta)


def _activa(usuario, cuenta, activa: bool):
    return _cuenta(cuentas.cambiar_activa(cuenta, activa, por=usuario))


@accion("permisos.activar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CuentaIn, modelo=User,
        evento="permisos.usuario_activado", servicio=cuentas.cambiar_activa,
        solo_personas=ACCESO)  # fmt: skip
def activar(usuario, cuenta, datos: CuentaIn):
    """Deja entrar otra vez a una cuenta desactivada, con el rol que tenía."""
    return _activa(usuario, cuenta, True)


@accion("permisos.desactivar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CuentaIn, modelo=User,
        evento="permisos.usuario_desactivado", servicio=cuentas.cambiar_activa,
        solo_personas=ACCESO)  # fmt: skip
def desactivar(usuario, cuenta, datos: CuentaIn):
    """La cuenta deja de entrar; su historial y lo que tiene a su nombre se conservan."""
    return _activa(usuario, cuenta, False)
