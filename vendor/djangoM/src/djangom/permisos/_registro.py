"""Lo que el proyecto declara en código: sus módulos, sus roles con el nivel de cada módulo y el alcance por fila.

Se declara una vez, en el `ready()` de una app del proyecto (antes del post_migrate que sincroniza los grupos):

    from djangom import permisos

    class CrmConfig(AppConfig):
        def ready(self):
            permisos.registrar_modulo("ventas", "Ventas", url="ventas")
            permisos.registrar_modulo("reportes", "Reportes", url="reportes")
            permisos.registrar_rol("vendedor", "Vendedor", {"ventas": "editar", "reportes": "ver"})
            permisos.registrar_rol("admin", "Administración general", todo=True)
            permisos.registrar_alcance(Pedido, permisos.solo_lo_mio("vendedor"))
            permisos.heredar_alcance(Partida, "pedido")    # una partida se ve si se ve su pedido
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from django.core.exceptions import ImproperlyConfigured

# Niveles acumulativos: quien edita también ve, quien administra también edita.
NIVELES = ("ninguno", "ver", "editar", "administrar")
NIVELES_CON_PERMISO = NIVELES[1:]
NOMBRE_NIVEL = {"ver": "Ver", "editar": "Editar", "administrar": "Administrar"}

_CLAVE = re.compile(r"[a-z][a-z0-9_]{0,59}")

Alcance = Callable[[object, object], object]  # (usuario, queryset) -> queryset


@dataclass(frozen=True, eq=False)
class Modulo:
    """Una sección del sistema. `url`: nombre de URL de su entrada en el menú (vacío si no lleva).

    `mensaje_sin_permiso` y `plantilla_sin_permiso`: el 403 de este módulo, el mismo para una página, fetch y htmx
    (cimejal: Configuración pintaba su propia página y a fetch le respondía el texto genérico). Vacíos, los de
    DJANGOM["PERMISOS_MENSAJE"] y DJANGOM["PERMISOS_PLANTILLA_403"].
    """

    clave: str
    nombre: str
    url: str = ""
    mensaje_sin_permiso: str = ""
    plantilla_sin_permiso: str = ""


@dataclass(frozen=True, eq=False)
class Rol:
    """Un rol visible: su `nombre` es el `name` del auth.Group que lo guarda.

    `todo`: ve y administra todo (todos los módulos y todas las filas), como el «Administrador general» de Creativo.
    `antes`: nombres que tuvo el grupo; al sincronizar, el primer grupo viejo se renombra y los demás se le juntan
    (usuarios y permisos ajenos a los módulos), en vez de crear otro vacío y dejar a sus usuarios sin rol.
    `combina`: los roles registrados de los que sale un rol combinado (`combinar`); vacío en un rol registrado.
    """

    clave: str
    nombre: str
    niveles: Mapping[str, str] = field(default_factory=dict)
    todo: bool = False
    antes: tuple[str, ...] = ()
    combina: tuple["Rol", ...] = ()

    def nivel(self, modulo: str) -> str:
        return "administrar" if self.todo else self.niveles.get(modulo, "ninguno")

    @property
    def partes(self) -> tuple["Rol", ...]:
        """Los roles registrados que lo forman: él mismo, o los de un rol combinado. Una regla del proyecto que no
        sea un nivel de módulo (qué organizaciones ve, qué líneas) recorre las partes y se queda con lo que todas
        permiten, para fallar cerrado igual que los niveles."""
        return self.combina or (self,)


def codigo_permiso(modulo: str, nivel: str) -> str:
    """codename del auth.Permission de un módulo y nivel: «editar_ventas» (como «change_pedido» de Django)."""
    return f"{nivel}_{modulo}"


class Registro:
    """Módulos, roles y alcances declarados, en el orden en que se registraron (el del menú)."""

    def __init__(self):
        self.modulos: dict[str, Modulo] = {}
        self.roles: dict[str, Rol] = {}
        self.alcances: dict[str, Alcance] = {}
        self.padres: dict[str, tuple[str, ...]] = {}
        self.restricciones: dict[str, Alcance] = {}
        self.modelos: dict[str, str] = {}  # «app_label.modelo» -> clave del módulo que lo administra

    def copia(self) -> tuple:
        """Foto del registro, para que una prueba registre lo suyo y después lo deje como estaba."""
        partes = (self.modulos, self.roles, self.alcances, self.padres, self.restricciones, self.modelos)
        return tuple(dict(parte) for parte in partes)

    def restaurar(self, copia: tuple) -> None:
        partes = [*copia, {}, {}, {}][:6]  # una foto de antes de `padres` trae tres partes
        self.modulos, self.roles, self.alcances, self.padres, self.restricciones, self.modelos = (
            dict(parte) for parte in partes
        )

    def rol_por_grupo(self, nombre: str) -> Rol | None:
        return next((rol for rol in self.roles.values() if rol.nombre == nombre), None)

    def validar(self) -> None:
        """Cada rol habla solo de módulos registrados: una errata («venta» por «ventas») no debe quitar un permiso.
        Un nombre viejo (`antes`) no es el de un rol vigente ni lo reclaman dos roles: la sincronización juntaría (y
        borraría) un grupo que no es el viejo."""
        vigentes = {rol.nombre for rol in self.roles.values()}
        viejos: dict[str, str] = {}
        for rol in self.roles.values():
            sueltos = sorted(set(rol.niveles) - set(self.modulos))
            if sueltos:
                raise ImproperlyConfigured(f"El rol {rol.clave!r} usa módulos sin registrar: {', '.join(sueltos)}.")
            for nombre in rol.antes:
                if nombre in vigentes:
                    raise ImproperlyConfigured(f"El rol {rol.clave!r} tiene en `antes` un rol vigente: {nombre!r}.")
                otro = viejos.setdefault(nombre, rol.clave)
                if otro != rol.clave:
                    raise ImproperlyConfigured(f"Los roles {otro!r} y {rol.clave!r} tienen en `antes` a {nombre!r}.")


registro = Registro()


def _validar_clave(clave: str, que: str) -> None:
    if not isinstance(clave, str) or not _CLAVE.fullmatch(clave):
        raise ImproperlyConfigured(f"Clave de {que} inválida: {clave!r} (minúsculas, dígitos y _, hasta 60).")


def registrar_modulo(
    clave: str,
    nombre: str,
    url: str = "",
    *,
    mensaje_sin_permiso: str = "",
    plantilla_sin_permiso: str = "",
    modelos=(),
) -> Modulo:
    """Declara un módulo. Registrar otra vez la misma clave la reemplaza (conserva su lugar en el menú).

    `modelos`: los modelos que administra (clase o «app_label.modelo»). Lo lee `modulo_del_modelo`: quien cuelga algo
    de un registro ajeno (adjuntos, actividades) pide además el permiso de este módulo (T1-01, coebsa 01e8e2f).
    """
    _validar_clave(clave, "módulo")
    if not nombre or len(nombre) > 200:
        raise ImproperlyConfigured(f"El módulo {clave!r} necesita un nombre de hasta 200 caracteres.")
    modulo = Modulo(clave, nombre, url, mensaje_sin_permiso, plantilla_sin_permiso)
    registro.modulos[clave] = modulo
    declarar_modelos(clave, modelos)
    return modulo


def declarar_modelos(clave: str, modelos) -> None:
    """Los `modelos` (clase o «app_label.modelo») los administra el módulo `clave`, aunque quien lo registre sea otro:
    un módulo de djangoM que se cuelga de una clave del proyecto (CATALOGO_MODULO) sigue diciendo de quién son."""
    for modelo in modelos:
        registro.modelos[_llave_modelo(modelo)] = clave


def modulo_del_modelo(modelo) -> str | None:
    """La clave del módulo que administra `modelo` (clase, instancia o «app_label.modelo»), o None si ninguno lo
    declaró en `registrar_modulo(..., modelos=)`."""
    return registro.modelos.get(_llave_modelo(modelo))


def registrar_rol(
    clave: str,
    nombre: str,
    niveles: Mapping[str, str] | None = None,
    *,
    todo: bool = False,
    antes: tuple[str, ...] | list[str] = (),
) -> Rol:
    """Declara un rol: `niveles` es {módulo: "ninguno" | "ver" | "editar" | "administrar"}; lo que falta es ninguno."""
    _validar_clave(clave, "rol")
    if not nombre or len(nombre) > 150:  # auth.Group.name
        raise ImproperlyConfigured(f"El rol {clave!r} necesita un nombre de hasta 150 caracteres.")
    niveles = dict(niveles or {})
    malos = {m: n for m, n in niveles.items() if n not in NIVELES}
    if malos:
        raise ImproperlyConfigured(f"Niveles inválidos en el rol {clave!r}: {malos} (válidos: {', '.join(NIVELES)}).")
    otro = registro.rol_por_grupo(nombre)
    if otro is not None and otro.clave != clave:
        raise ImproperlyConfigured(f"Los roles {otro.clave!r} y {clave!r} tienen el mismo nombre: {nombre!r}.")
    rol = Rol(clave, nombre, MappingProxyType(niveles), todo, tuple(antes))
    registro.roles[clave] = rol
    return rol


SEPARADOR_ROLES = "+"  # no cabe en una clave de rol: «captura+consulta» no choca con ninguna registrada


def combinar(roles) -> Rol | None:
    """El rol de quien tiene varios: el más restrictivo de todos (cimejal). Ninguno, None; uno, ese mismo.

    Nivel más bajo en cada módulo y `todo` solo si todos lo tienen. Una cuenta lleva un solo rol (`asignar_rol` lo
    asegura), pero desde el admin se le pueden poner dos grupos; mandar el primero registrado le daba a una cuenta
    restringida, con un grupo de más, lo que el otro rol ve (cimejal: una ejecutiva de AFAMJAL veía CIMEJAL).
    """
    roles = tuple(roles)
    if len(roles) <= 1:
        return roles[0] if roles else None
    return Rol(
        clave=SEPARADOR_ROLES.join(r.clave for r in roles),
        nombre=" + ".join(r.nombre for r in roles),
        niveles=MappingProxyType({m: min((r.nivel(m) for r in roles), key=NIVELES.index) for m in registro.modulos}),
        todo=all(r.todo for r in roles),
        combina=roles,
    )


def rol_de_grupos(nombres) -> Rol | None:
    """El rol de quien está en los grupos `nombres` (sin consultar): los de rol, en orden de registro, combinados."""
    nombres = set(nombres)
    return combinar(rol for rol in registro.roles.values() if rol.nombre in nombres)


def _llave_modelo(modelo) -> str:
    if isinstance(modelo, str):
        return modelo.lower()
    return modelo._meta.concrete_model._meta.label_lower


def registrar_alcance(modelo, funcion: Alcance | None = None):
    """Regla por fila de `modelo`: `funcion(usuario, queryset)` devuelve lo que ese usuario puede ver.

    Se aplica en `visibles`, `obtener` y `exigir` a quien no es administrador. Sirve también como decorador:

        @permisos.registrar_alcance(Pedido)
        def pedidos_visibles(usuario, qs):
            return qs.filter(cliente__linea__in=usuario.perfil.lineas.all())
    """
    if funcion is None:
        return lambda f: registrar_alcance(modelo, f)
    registro.alcances[_llave_modelo(modelo)] = funcion
    return funcion


def alcance_de(modelo) -> Alcance | None:
    return registro.alcances.get(_llave_modelo(modelo))


def registrar_restriccion(modelo, funcion: Alcance) -> Alcance:
    """Regla por fila que se suma al alcance de `modelo` en vez de reemplazarlo: «solo mis ventas» y «solo mi
    organización» se aplican las dos, sin importar cuál se registró primero ni si el alcance es heredado. Como el alcance,
    no aplica al administrador."""
    registro.restricciones[_llave_modelo(modelo)] = funcion
    return funcion


def restriccion_de(modelo) -> Alcance | None:
    return registro.restricciones.get(_llave_modelo(modelo))


def heredar_alcance(modelo, *campos: str) -> None:
    """`modelo` se ve solo si se ven sus padres (`campos`, llaves foráneas): una dirección, si se ve su contacto.

    Aplica en `visibles`, `obtener` y `exigir` cuando algún padre tiene alcance, propio o heredado, y se intersecta
    con el alcance propio de `modelo` si lo tiene (desde la auditoría run-1; antes el propio ganaba); si ningún padre
    lo tiene, no agrega consulta. Un padre nulo no restringe."""
    if not campos:
        raise ImproperlyConfigured(f"heredar_alcance({modelo.__name__}): falta el campo del padre.")
    for campo in campos:
        relacion = modelo._meta.get_field(campo)
        if not relacion.many_to_one:
            raise ImproperlyConfigured(f"heredar_alcance({modelo.__name__}): {campo!r} no es una llave foránea.")
    registro.padres[_llave_modelo(modelo)] = tuple(campos)


def padres_de(modelo) -> tuple[str, ...]:
    return registro.padres.get(_llave_modelo(modelo), ())


def solo_lo_mio(campo: str) -> Alcance:
    """Alcance «solo lo mío»: las filas cuyo `campo` (FK al usuario, con lookups: "pedido__vendedor") es el usuario."""
    return lambda usuario, qs: qs.filter(**{campo: usuario})


def solo_de(campo: str, de_usuario: Callable[[object], object]) -> Alcance:
    """Alcance «solo mis líneas»: las filas cuyo `campo` está en `de_usuario(usuario)` (un queryset o una lista).

    permisos.solo_de("cliente__linea", lambda u: u.perfil.lineas.all())
    """
    return lambda usuario, qs: qs.filter(**{f"{campo}__in": de_usuario(usuario)})


def opciones_de_rol(vacia: str = "Elige un rol") -> list[tuple[str, str]]:
    """choices para el select de rol de una pantalla de usuarios: (clave, nombre) en orden de registro, para
    `asignar_rol(usuario, form.cleaned_data["rol"])`.

    Empieza con una opción vacía (cimejal): el rol decide qué ve la cuenta, así que se elige a propósito; con el
    primer rol preseleccionado, una alta descuidada salía con el rol más alto. Con `vacia=""` no lleva esa opción.
    """
    opciones = [(rol.clave, rol.nombre) for rol in registro.roles.values()]
    return [("", vacia), *opciones] if vacia else opciones
