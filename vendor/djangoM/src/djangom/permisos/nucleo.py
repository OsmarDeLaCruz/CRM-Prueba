"""Quién es quién (rol), qué puede (módulo y nivel) y qué filas ve (alcance), y la sincronización de grupos."""

from types import MappingProxyType

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.db import models, transaction
from django.db.models import Value
from django.http import Http404
from django.shortcuts import get_object_or_404

from ..conf import ajuste
from . import memoria
from ._registro import (
    NIVELES,
    NIVELES_CON_PERMISO,
    NOMBRE_NIVEL,
    Rol,
    alcance_de,
    codigo_permiso,
    padres_de,
    registro,
    rol_de_grupos,
)
from ._registro import (
    restriccion_de as _restriccion_de,
)
from .models import AjusteDePermisos, ModuloAncla

APP = "djangom_permisos"
_SIN_LEER = object()


# --- Rol --------------------------------------------------------------------------------------------


def _activo(usuario) -> bool:
    return bool(getattr(usuario, "is_authenticated", False) and getattr(usuario, "is_active", False))


def _leer(usuario) -> tuple[set[str], frozenset[str], tuple[tuple[str, str], ...]]:
    """(nombres de sus grupos, codenames de permiso de módulo que tiene, sus ajustes (módulo, nivel)), en una sola
    consulta.

    Los permisos sueltos y los de grupos que no son de rol cuentan siempre. Los de los grupos de rol, solo si tiene
    uno: con dos o más manda el rol combinado (el más restrictivo), y sumar sus permisos daría el nivel más alto.
    """
    texto = models.CharField()
    vacio = Value("", output_field=texto)
    grupos = Group.objects.filter(user=usuario).order_by().values_list(Value("g", output_field=texto), "name", vacio)
    de_modulo = Permission.objects.filter(content_type__app_label=APP).order_by()
    sueltos = de_modulo.filter(user=usuario).values_list(Value("p", output_field=texto), "codename", vacio)
    de_grupo = de_modulo.filter(group__user=usuario).values_list(
        Value("p", output_field=texto), "codename", "group__name"
    )
    ajustes = (
        AjusteDePermisos.objects.filter(usuario=usuario)
        .order_by()
        .values_list(Value("a", output_field=texto), "modulo", "nivel")
    )
    filas = list(grupos.union(sueltos, de_grupo, ajustes, all=True))
    nombres = {nombre for tipo, nombre, _ in filas if tipo == "g"}
    de_rol = {rol.nombre for rol in registro.roles.values() if rol.nombre in nombres}
    ignorar = de_rol if len(de_rol) > 1 else set()
    codigos = frozenset(codigo for tipo, codigo, grupo in filas if tipo == "p" and grupo not in ignorar)
    return nombres, codigos, tuple(sorted((modulo, nivel) for tipo, modulo, nivel in filas if tipo == "a"))


def con_ajustes(rol: Rol | None, ajustes) -> Rol | None:
    """El rol con el nivel de cada módulo ajustado (`ajustes`: pares (módulo, nivel), AjusteDePermisos). Sin rol, con
    un rol `todo` o sin ajustes, el mismo rol: el ajuste corrige un rol, no da uno. Un módulo que ya no se registra no
    cuenta. `partes` siguen siendo los roles registrados, para las reglas propias del proyecto."""
    ajustes = {modulo: nivel for modulo, nivel in ajustes if modulo in registro.modulos and nivel in NIVELES}
    if rol is None or rol.todo or not ajustes:
        return rol
    niveles = {m: rol.nivel(m) for m in registro.modulos} | ajustes
    return Rol(rol.clave, rol.nombre, MappingProxyType(niveles), False, rol.antes, rol.partes)


def _sin_ajustados(codigos: frozenset[str], rol: Rol | None, ajustes) -> frozenset[str]:
    """Los permisos sueltos menos los de módulos ajustados: un permiso del admin no devuelve lo que el ajuste quitó
    (coebsa 095fe22). Solo si el ajuste aplicó (ver `con_ajustes`)."""
    if rol is None or rol.todo or not ajustes:
        return codigos
    ajustados = {modulo for modulo, _ in ajustes}
    return frozenset(c for c in codigos if c.partition("_")[2] not in ajustados)


def _cargar(usuario) -> frozenset[str]:
    """Rol y permisos de módulo del usuario: de la caché compartida si está (memoria.py), si no de la base; y una vez
    leídos, guardados en el objeto para el resto de la petición."""
    codigos = getattr(usuario, "_djangom_codigos", None)
    if codigos is None:
        if _activo(usuario):
            version, guardado = memoria.leer(usuario.pk)
            if guardado is None or len(guardado) != 3:  # lo guardado por una versión sin ajustes no vale
                guardado = _leer(usuario)
                memoria.guardar(usuario.pk, version, guardado)
            _poner(usuario, *guardado)
            codigos = usuario._djangom_codigos
        else:
            codigos = frozenset()
            usuario._djangom_codigos = codigos
    return codigos


def _poner(usuario, nombres, codigos, ajustes) -> None:
    rol = rol_de_grupos(nombres)
    usuario._djangom_rol = con_ajustes(rol, ajustes)
    usuario._djangom_codigos = _sin_ajustados(codigos, rol, ajustes)


def recargar(usuario):
    """Rol, ajustes y permisos de `usuario` leídos de la base, sin la caché compartida: para revalidar a quien hace un
    cambio dentro del candado (coebsa ff63f90: un administrador pudo quitárselo hace un momento). Devuelve el mismo
    objeto."""
    olvidar(usuario)
    if _activo(usuario):
        _poner(usuario, *_leer(usuario))
    else:
        usuario._djangom_codigos = frozenset()
    return usuario


def rol_de(usuario) -> Rol | None:
    """El rol del usuario. Sin sesión, inactivo o sin grupo de rol, None. Una consulta por petición, la misma que
    usan `puede` y `nivel_de` (se guarda en el objeto usuario).

    Un usuario lleva un solo rol visible (`asignar_rol` lo asegura); si alguien lo metió a dos grupos de rol desde el
    admin, su rol es la combinación de ambos (`combinar`): el nivel más bajo en cada módulo, `todo` solo si ambos lo
    tienen y la clave «a+b». Falla cerrado: un grupo de más nunca le da algo que su otro rol no le daba.
    """
    if not _activo(usuario):
        return None
    rol = getattr(usuario, "_djangom_rol", _SIN_LEER)
    if rol is _SIN_LEER:
        _cargar(usuario)
        rol = usuario._djangom_rol
    return rol


def rol_de_cuenta(usuario) -> Rol | None:
    """El rol de una cuenta cualquiera por sus grupos, activa o no y sin mirar si es superusuario (para la pantalla
    de usuarios, el responsable de un registro, un correo). `rol_de` es el de quien hace la petición y da None a una
    cuenta inactiva. Lee `usuario.groups.all()`: con `prefetch_related("groups")` no consulta (cimejal)."""
    return rol_de_grupos(grupo.name for grupo in usuario.groups.all())


def rol_vigente_de_cuenta(usuario) -> Rol | None:
    """`rol_de_cuenta` con los ajustes de la cuenta (AjusteDePermisos): lo que de verdad puede, activa o no. Con
    `prefetch_related("groups", "ajustes_de_permisos")` no consulta."""
    ajustes = [(a.modulo, a.nivel) for a in usuario.ajustes_de_permisos.all()]
    return con_ajustes(rol_de_cuenta(usuario), ajustes)


def es_admin(usuario) -> bool:
    """Superusuario activo o rol con `todo=True`: ve todos los módulos y todas las filas (Creativo: el administrador
    general ve todas las líneas; cimejal: la superusuaria entra a Configuración aunque no tenga grupo)."""
    if not _activo(usuario):
        return False
    if usuario.is_superuser:
        return True
    rol = rol_de(usuario)
    return bool(rol and rol.todo)


def nombre_rol(usuario) -> str:
    """Lo que dice la barra junto al nombre: el rol, «Administración» para un superusuario sin rol, o «Sin rol
    asignado» (Creativo). Los dos textos se cambian con DJANGOM["PERMISOS_NOMBRE_SUPERUSUARIO"] y
    DJANGOM["PERMISOS_SIN_ROL"]."""
    rol = rol_de(usuario)
    if rol is not None:
        return rol.nombre
    if _activo(usuario) and usuario.is_superuser:
        return ajuste("PERMISOS_NOMBRE_SUPERUSUARIO", "Administración")
    return ajuste("PERMISOS_SIN_ROL", "Sin rol asignado")


def olvidar(usuario) -> None:
    """Borra lo que el objeto usuario guardó de su rol y sus permisos (tras cambiarle el grupo en la misma petición)."""
    for atributo in ("_djangom_rol", "_djangom_codigos", "_perm_cache", "_user_perm_cache", "_group_perm_cache"):
        usuario.__dict__.pop(atributo, None)


def asignar_rol(usuario, clave: str | None) -> None:
    """Deja al usuario en un solo rol (o en ninguno con `None`). Conserva los grupos que no son de un rol (cimejal
    `asignar_grupo`). Si el grupo del rol aún no existe, lo crea ya con sus permisos."""
    rol = registro.roles[clave] if clave is not None else None
    with transaction.atomic():
        usuario.groups.remove(*Group.objects.filter(name__in=[r.nombre for r in registro.roles.values()]))
        if rol is not None:
            grupo, creado = Group.objects.get_or_create(name=rol.nombre)
            if creado:
                _sincronizar_rol(rol, grupo, _permisos_declarados(ContentType.objects.get_for_model(ModuloAncla)))
            usuario.groups.add(grupo)
    olvidar(usuario)


# --- Módulo y nivel ---------------------------------------------------------------------------------


def partir(permiso: str, nivel: str | None = None) -> tuple[str, str]:
    """("ventas", "editar") a partir de "ventas.editar" o de ("ventas", "editar"). Un módulo sin registrar o un nivel
    que no existe es un error: una errata no debe negar (ni dar) un permiso en silencio."""
    if nivel is None:
        modulo, _, nivel = str(permiso).partition(".")
    else:
        modulo = permiso
    if modulo not in registro.modulos:
        raise ValueError(f"Módulo sin registrar: {modulo!r}.")
    if nivel not in NIVELES_CON_PERMISO:
        raise ValueError(f"Nivel inválido: {nivel!r} (válidos: {', '.join(NIVELES_CON_PERMISO)}).")
    return modulo, nivel


def nombre_permiso(modulo: str, nivel: str) -> str:
    """ "djangom_permisos.editar_ventas": lo que entiende `usuario.has_perm` y PermissionRequiredMixin."""
    return f"{APP}.{codigo_permiso(modulo, nivel)}"


def puede(usuario, permiso: str, nivel: str | None = None) -> bool:
    """¿El usuario tiene al menos `nivel` en el módulo? `puede(u, "ventas.editar")` o `puede(u, "ventas", "editar")`.

    Responde con el nivel de su rol y, si no alcanza, con los permisos de módulo que el admin le dio a él o a un grupo
    que no es de rol. Una consulta por petición para todo (`_cargar`, cimejal): `has_perm` leía el rol y los permisos
    en tres, y con la base en otro servidor cada página las pagaba. No pasa por los backends de autenticación: lee
    auth.Group y auth.Permission como ModelBackend. Con dos grupos de rol, `has_perm` de Django suma los dos; `puede`
    no (ver `rol_de`).
    """
    modulo, nivel = partir(permiso, nivel)
    if not _activo(usuario):
        return False
    if es_admin(usuario):
        return True
    rol = rol_de(usuario)
    if rol is not None and NIVELES.index(rol.nivel(modulo)) >= NIVELES.index(nivel):
        return True
    return codigo_permiso(modulo, nivel) in _cargar(usuario)


def nivel_de(usuario, modulo: str) -> str:
    """El nivel más alto que tiene el usuario en el módulo ("ninguno" si no lo ve)."""
    partir(modulo, "ver")
    return next((n for n in reversed(NIVELES_CON_PERMISO) if puede(usuario, modulo, n)), "ninguno")


def modulos_visibles(usuario) -> list:
    """Los módulos que el usuario ve, en orden de registro: lo que lleva el menú."""
    return [m for m in registro.modulos.values() if nivel_de(usuario, m.clave) != "ninguno"]


# --- Filas ------------------------------------------------------------------------------------------


def _queryset(consulta) -> models.QuerySet:
    if isinstance(consulta, models.QuerySet):
        return consulta
    if isinstance(consulta, models.Manager):
        return consulta.all()
    return consulta._default_manager.all()  # una clase de modelo


def visibles(usuario, consulta) -> models.QuerySet:
    """Las filas de `consulta` (queryset, manager o modelo) que el usuario puede ver.

    Sin sesión, inactivo o sin rol: ninguna (Creativo: sin rol no hay líneas). Administrador: todas. Con rol: lo que
    dejen a la vez la restricción, el alcance propio y el heredado de los padres (`heredar_alcance`); sin ninguno,
    todas (el modelo no tiene reglas por fila: lo protege el permiso del módulo en la vista). Hasta 0.12.1 el alcance
    propio reemplazaba al heredado y un hijo con regla propia se veía aunque su padre no (auditoría run-1, 2026-11-15).
    """
    qs = _queryset(consulta)
    if not _activo(usuario):
        return qs.none()
    if es_admin(usuario):
        return qs
    if rol_de(usuario) is None:
        return qs.none()
    restriccion = _restriccion_de(qs.model)
    if restriccion is not None:
        qs = restriccion(usuario, qs)
    alcance = alcance_de(qs.model)
    if alcance is not None:
        qs = alcance(usuario, qs)
    for campo in padres_de(qs.model):
        relacion = qs.model._meta.get_field(campo)
        padre = relacion.related_model
        if not _restringido(padre):
            continue
        filtro = models.Q(**{f"{campo}__in": visibles(usuario, padre).values("pk")})
        if relacion.null:
            filtro |= models.Q(**{f"{campo}__isnull": True})
        qs = qs.filter(filtro)
    return qs


def _restringido(modelo, vistos: frozenset = frozenset()) -> bool:
    """Si las filas de `modelo` tienen regla para quien no es administrador: alcance propio o un padre con regla."""
    if alcance_de(modelo) is not None or _restriccion_de(modelo) is not None:
        return True
    llave = modelo._meta.label_lower
    if llave in vistos:
        return False
    return any(_restringido(modelo._meta.get_field(c).related_model, vistos | {llave}) for c in padres_de(modelo))


def _destino(modelo, ruta: str) -> tuple[str, type, bool, bool]:
    """(ruta sin `__` sobrante, modelo al final, si cruza una relación a muchos, si puede quedar en nulo)."""
    partes = [p for p in ruta.split("__") if p]
    if not partes:
        raise ImproperlyConfigured('visibles_por: falta la ruta a la relación (p. ej. "contacto").')
    varios = nulo = False
    for nombre in partes:
        campo = modelo._meta.get_field(nombre)
        if not campo.is_relation:
            raise ImproperlyConfigured(f"visibles_por: {nombre!r} de {modelo.__name__} no es una relación.")
        varios = varios or campo.many_to_many or campo.one_to_many
        nulo = nulo or bool(getattr(campo, "null", False))
        modelo = campo.related_model
    return "__".join(partes), modelo, varios, nulo and not varios


def filtro_por(usuario, modelo, ruta: str) -> models.Q:
    """Q sobre `modelo` que deja solo lo que el usuario ve al otro lado de `ruta`, con el alcance de aquel modelo.

    Para agregados y filtros que cruzan un JOIN: el ORM no pasa por `visibles` del modelo relacionado, así que
    `Count("fichas")` contaba también las ajenas (cimejal b64be83, bc513e5: un rol con Eventos contaba y borraba
    empresas de módulos que no ve). Uso: `Count("fichas", filter=permisos.filtro_por(u, Linea, "fichas"))`.
    Q() si el usuario ve todo de aquel lado; una llave foránea nula no restringe (como `heredar_alcance`).
    """
    ruta, destino, _, nulo = _destino(modelo, ruta)
    if es_admin(usuario) or (_activo(usuario) and rol_de(usuario) is not None and not _restringido(destino)):
        return models.Q()
    filtro = models.Q(**{f"{ruta}__in": visibles(usuario, destino).values("pk")})
    if nulo:
        filtro |= models.Q(**{f"{ruta}__isnull": True})
    return filtro


def visibles_por(usuario, consulta, ruta: str) -> models.QuerySet:
    """Las filas de `consulta` cuyo relacionado en `ruta` ("contacto", "pedido__cliente") ve el usuario.

    No aplica el alcance del modelo de `consulta`: para los dos, `visibles_por(u, visibles(u, Evento), "empresa")`.
    Por una relación a muchos quedan las filas con al menos un relacionado visible, sin repetirse.
    """
    qs = _queryset(consulta)
    filtro = filtro_por(usuario, qs.model, ruta)
    if not filtro:
        return qs
    if _destino(qs.model, ruta)[2]:
        return qs.filter(pk__in=qs.model._base_manager.filter(filtro).values("pk"))
    return qs.filter(filtro)


def obtener(usuario, consulta, **filtros):
    """`get_object_or_404` sobre `visibles`: un registro ajeno responde 404, no 403, para no confirmar que existe
    (Creativo `get_object_or_404(clientes_de(user), pk=pk)`)."""
    return get_object_or_404(visibles(usuario, consulta), **filtros)


def exigir(usuario, objeto):
    """Devuelve `objeto` si el usuario lo ve; si no, Http404 (no 403: no se confirma que exista). Para un objeto que
    ya se tiene en la mano (llegó por otra relación); para buscar por id, `obtener` ahorra una consulta."""
    modelo = type(objeto)
    if not visibles(usuario, modelo._default_manager.filter(pk=objeto.pk)).exists():
        raise Http404(f"{modelo._meta.verbose_name} no encontrado")
    return objeto


# --- Sincronización ---------------------------------------------------------------------------------


def _permisos_declarados(tipo: ContentType, usando: str = "default") -> dict[str, Permission]:
    """{codename: Permission} de los módulos registrados, creados si faltan y con su nombre al día."""
    existentes = {p.codename: p for p in Permission.objects.using(usando).filter(content_type=tipo)}
    declarados = {}
    for modulo in registro.modulos.values():
        for nivel in NIVELES_CON_PERMISO:
            codigo = codigo_permiso(modulo.clave, nivel)
            nombre = f"{NOMBRE_NIVEL[nivel]} {modulo.nombre}"
            permiso = existentes.get(codigo)
            if permiso is None:
                permiso = Permission.objects.using(usando).create(content_type=tipo, codename=codigo, name=nombre)
            elif permiso.name != nombre:
                permiso.name = nombre
                permiso.save(using=usando, update_fields=["name"])
            declarados[codigo] = permiso
    return declarados


def _sincronizar_rol(rol: Rol, grupo: Group, declarados: dict[str, Permission]) -> bool:
    """Deja en el grupo exactamente los permisos de módulo del rol; los de otros modelos no se tocan. True si cambió."""
    quiere = set()
    for modulo in registro.modulos.values():
        alcanza = NIVELES.index(rol.nivel(modulo.clave))
        quiere.update(declarados[codigo_permiso(modulo.clave, n)].pk for n in NIVELES_CON_PERMISO[:alcanza])
    tipo_ids = {p.content_type_id for p in declarados.values()}
    tiene = set(grupo.permissions.filter(content_type_id__in=tipo_ids).values_list("pk", flat=True))
    if quiere == tiene:
        return False
    grupo.permissions.remove(*(tiene - quiere))
    grupo.permissions.add(*(quiere - tiene))
    return True


def _juntar(viejo: Group, grupo: Group, tipo: ContentType) -> None:
    """Pasa a `grupo` los usuarios de `viejo` y sus permisos ajenos a los módulos (los de módulo los pone el rol), y
    borra `viejo`. cimejal juntó Prospección y Atención a afiliados en un rol: renombrar solo el primero dejaba a las
    usuarias del segundo sin rol."""
    grupo.user_set.add(*viejo.user_set.all())
    grupo.permissions.add(*viejo.permissions.exclude(content_type=tipo))
    viejo.delete()


def sincronizar(usando: str = "default", podar: bool = False) -> dict[str, int]:
    """Crea o pone al día los auth.Permission de cada módulo y el auth.Group de cada rol. Idempotente: la segunda vez
    no cambia nada. Corre sola en cada `migrate` (post_migrate) y con `manage.py sincronizar_permisos`.

    El código manda: un permiso de módulo que se le dio a un grupo de rol desde el admin se quita aquí. Los permisos
    de otros modelos de ese grupo, los grupos que no son de un rol y los permisos directos de un usuario no se tocan.
    Un rol que se quitó del código conserva su grupo (sus usuarios no se quedan sin nada sin que alguien lo decida).
    Los grupos con un nombre viejo del rol (`antes`) se le juntan: el primero se renombra si el del rol no existe, y
    el resto pasa sus usuarios y permisos ajenos al del rol y se borra.

    `podar=True` borra los permisos de módulos que ya no se registran (con lo que cada grupo y usuario tenía de ellos).
    Devuelve un resumen con lo que hizo.
    """
    registro.validar()
    resumen = {"grupos_creados": 0, "grupos_renombrados": 0, "grupos_cambiados": 0, "permisos_podados": 0}
    with transaction.atomic(using=usando):
        tipo = ContentType.objects.db_manager(usando).get_for_model(ModuloAncla)
        ya_estaban = set(Permission.objects.using(usando).filter(content_type=tipo).values_list("codename", flat=True))
        declarados = _permisos_declarados(tipo, usando)
        resumen["permisos_creados"] = len(set(declarados) - ya_estaban)
        if podar:
            sobran = Permission.objects.using(usando).filter(content_type=tipo).exclude(codename__in=declarados)
            resumen["permisos_podados"] = sobran.delete()[1].get("auth.Permission", 0)
        grupos = Group.objects.using(usando)
        resumen["grupos_unidos"] = 0
        for rol in registro.roles.values():
            grupo = grupos.filter(name=rol.nombre).first()
            viejos = list(grupos.filter(name__in=rol.antes).order_by("pk")) if rol.antes else []
            if grupo is None:
                if viejos:
                    grupo = viejos.pop(0)
                    grupo.name = rol.nombre
                    grupo.save(using=usando, update_fields=["name"])
                    resumen["grupos_renombrados"] += 1
                else:
                    grupo = grupos.create(name=rol.nombre)
                    resumen["grupos_creados"] += 1
            for viejo in viejos:
                _juntar(viejo, grupo, tipo)
                resumen["grupos_unidos"] += 1
            if _sincronizar_rol(rol, grupo, declarados):
                resumen["grupos_cambiados"] += 1
    return resumen
