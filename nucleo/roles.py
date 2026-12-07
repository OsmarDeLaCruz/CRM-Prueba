"""Matriz de roles de COEBSA: el único lugar donde se decide quién ve, crea y edita cada módulo.

Fuente: docs/especificacion/4-catalogos-finanzas-config.md, sección 2 (copiada del original), con dos cambios
deliberados: Dirección edita inventario y movimientos (en el original solo los veía), y Ventas, con «crear» en
órdenes de trabajo, también captura su formulario (nivel «editar» de djangoM). Además, Ventas solo ve las remisiones, órdenes de trabajo,
órdenes de compra y solicitudes de compra de sus ventas (nucleo.alcance; decisión de 2026-11-19: antes veía las OT y
solicitudes ajenas).
Y otros, pedidos por COEBSA: el 2026-11-06 Almacén ya no ve «Órdenes y solicitudes de compra» (en el original las
veía). Conserva la bandera «recibir_compra», que sin el módulo no alcanza ninguna pantalla: a quien de Almacén deba
recibir compras se le da el módulo en Configuración › Usuarios. El 2026-11-13 tampoco ve cotizaciones ni los reportes
de ventas (reportes.catalogo): conserva apartados, órdenes de trabajo e inventario.

Letras como en la especificación: V ver, C crear, E editar, P solo lo propio. djangom.permisos tiene niveles
acumulativos (ver < editar < administrar): V es «ver» y cualquier C o E es «editar». Lo fino (crear sin editar,
editar sin crear) se pregunta con `puede_accion`; las banderas de la especificación, con `bandera`.
Tras cambiar algo aquí, `migrate` deja los grupos de Django como dice este archivo.

Los módulos que registran los paquetes de djangoM (ventas, contactos, catalogo, embudo, pagos, compras…) no están en
la matriz: solo los ve Dirección (todo) hasta que la fase de dominio los cablee. «inventario» coincide con el de
djangom.inventario: este registro lo reemplaza y su nivel gobierna esas vistas.
"""

from django.contrib.auth import get_user_model
from django.db.models import Q
from djangom import permisos

# (clave, nombre). «portal» no está en el original: es la entrada del rol cliente_portal en esta versión.
MODULOS: tuple[tuple[str, str], ...] = (
    ("cotizaciones", "Cotizaciones"),
    ("crm", "CRM"),
    ("costos", "Costos"),
    ("comisiones", "Comisiones"),
    ("inventario", "Inventario"),
    ("ordenes_trabajo", "Órdenes de trabajo"),
    ("remisiones", "Remisiones"),
    ("ordenes_compra", "Órdenes y solicitudes de compra"),
    ("clientes", "Clientes"),
    ("proveedores", "Proveedores"),
    ("productos", "Productos"),
    ("levantamientos", "Levantamientos"),
    ("equipos", "Equipos"),
    ("movimientos", "Movimientos"),
    ("reportes", "Reportes"),
    ("asistente", "Asistente de análisis"),
    ("configuracion", "Configuración"),
    ("usuarios", "Usuarios"),
    ("portal", "Portal de clientes"),
)
MODULOS_EXTERNOS = frozenset({"portal"})
_INTERNOS = [clave for clave, _ in MODULOS if clave not in MODULOS_EXTERNOS]

TODO = "todo"  # ve y administra todo, también los módulos de djangoM

NOMBRES = {
    "direccion": "Dirección",
    "administracion": "Administración",
    "ventas": "Ventas",
    "compras": "Compras",
    "almacen": "Almacén",
    "taller": "Taller",
    "cliente_portal": "Cliente (portal)",
}

# Rol -> {módulo: letras}. Lo que no aparece es nada. «adjuntos» es el módulo de djangom.adjuntos (documentos de
# clientes y proveedores); qué objeto se puede ver lo decide además el permiso del módulo dueño (nucleo.adjuntos).
MATRIZ: dict[str, dict[str, str] | str] = {
    "direccion": TODO,
    "administracion": {**dict.fromkeys(_INTERNOS, "VCE"), "configuracion": "VE", "adjuntos": "VCE"},
    "ventas": {
        "cotizaciones": "VCEP", "crm": "VCEP", "comisiones": "VCEP", "inventario": "V", "ordenes_trabajo": "VCP",
        "remisiones": "VCP", "ordenes_compra": "VP", "clientes": "VCE", "productos": "V", "levantamientos": "VCEP",
        "equipos": "VCE", "reportes": "VP", "asistente": "VE", "adjuntos": "VCE",
    },
    "compras": {
        "cotizaciones": "V", "costos": "V", "inventario": "VCE", "ordenes_trabajo": "V", "ordenes_compra": "VCE",
        "proveedores": "VCE", "productos": "V", "equipos": "V", "movimientos": "VCE", "reportes": "V", "asistente": "VE",
        "adjuntos": "VCE",
    },
    "almacen": {
        "inventario": "VCE", "ordenes_trabajo": "V", "remisiones": "VC", "productos": "VCE", "equipos": "V",
        "movimientos": "VCE", "reportes": "V", "asistente": "VE", "adjuntos": "VCE",
    },
    "taller": {
        "inventario": "V", "ordenes_trabajo": "VE", "productos": "V", "levantamientos": "V", "equipos": "VCE", "adjuntos": "VCE",
    },
    "cliente_portal": {"portal": "V"},
}

# «clave_producto»: cambiar la clave de un producto ya dado de alta (decisión del cliente: solo Dirección y Almacén).
BANDERAS = ("ejecutar_ot", "recibir_compra", "solicitar_compra", "autorizar_compra", "cerrar_ot",
            "ver_forecast", "forecast_completo", "es_direccion", "es_admin", "clave_producto")
# Las que se ajustan por cuenta. «es_direccion» y «es_admin» son el rol mismo: se cambian cambiando el rol.
BANDERAS_AJUSTABLES = {
    "ver_forecast": "Ve el forecast",
    "forecast_completo": "Forecast de todos los vendedores",
    "solicitar_compra": "Solicita compras",
    "autorizar_compra": "Autoriza compras",
    "recibir_compra": "Recibe compras",
    "ejecutar_ot": "Ejecuta órdenes de trabajo",
    "cerrar_ot": "Cierra órdenes de trabajo",
    "clave_producto": "Cambia la clave de un producto",
}
# Rol -> banderas verdaderas. «es_interno» no va aquí: sale de `es_interno` (tener algún módulo interno).
BANDERAS_DE: dict[str, frozenset[str]] = {
    "direccion": frozenset(BANDERAS),
    "administracion": frozenset(BANDERAS) - {"es_direccion", "clave_producto"},
    "ventas": frozenset({"solicitar_compra", "ver_forecast"}),
    "compras": frozenset({"recibir_compra", "solicitar_compra", "autorizar_compra"}),
    "almacen": frozenset({"recibir_compra", "clave_producto"}),
    "taller": frozenset({"ejecutar_ot", "solicitar_compra", "cerrar_ot"}),
    "cliente_portal": frozenset(),
}

_ACCION = {"ver": "V", "crear": "C", "editar": "E"}


def nivel(letras: str) -> str:
    if "C" in letras or "E" in letras:
        return "editar"
    return "ver" if "V" in letras else "ninguno"


def letras(clave_rol: str, modulo: str) -> str:
    matriz = MATRIZ.get(clave_rol, {})
    return "VCE" if matriz == TODO else matriz.get(modulo, "")


def solo_lo_propio(clave_rol: str, modulo: str) -> bool:
    """«P»: el rol solo ve sus filas. Se aplica con `permisos.registrar_alcance` cuando existan los modelos."""
    return "P" in letras(clave_rol, modulo)


def registrar() -> None:
    """Declara módulos y roles en djangom.permisos. Lo llama NucleoConfig.ready()."""
    for clave, nombre in MODULOS:
        permisos.registrar_modulo(clave, nombre)
    for clave, matriz in MATRIZ.items():
        if matriz == TODO:
            permisos.registrar_rol(clave, NOMBRES[clave], todo=True)
        else:
            permisos.registrar_rol(clave, NOMBRES[clave], {m: nivel(letra) for m, letra in matriz.items()})


def _partes(usuario):
    rol = permisos.rol_de(usuario)
    return rol.partes if rol else ()


def ajustes_de(usuario) -> tuple[dict, dict]:
    """({módulo: letras}, {bandera: bool}) ajustados a esta cuenta encima de su rol (nucleo.models.AjustePermisos).
    Una consulta por objeto usuario; Dirección y el superusuario no llevan ajustes y no consultan."""
    guardado = getattr(usuario, "_coebsa_ajustes", None)
    if guardado is None:
        guardado = ({}, {})
        rol = permisos.rol_de(usuario)
        if rol is not None and not rol.todo and not usuario.is_superuser:
            from .models import AjustePermisos

            fila = AjustePermisos.objects.filter(usuario_id=usuario.pk).values_list("modulos", "banderas").first()
            if fila:
                guardado = (dict(fila[0] or {}), dict(fila[1] or {}))
        usuario._coebsa_ajustes = guardado
    return guardado


def olvidar_ajustes(usuario) -> None:
    usuario.__dict__.pop("_coebsa_ajustes", None)


def letras_de_rol(usuario, modulo: str) -> str:
    """Las letras que le da su rol (las que todas las partes tienen, si son dos roles)."""
    partes = _partes(usuario)
    if not partes:
        return ""
    return "".join(letra for letra in "VCEP" if all(letra in letras(r.clave, modulo) for r in partes))


def letras_de(usuario, modulo: str) -> str:
    """Las letras vigentes: las del rol o, si se le ajustó el módulo, las del ajuste. «P» (solo lo propio) es del rol
    y no se ajusta."""
    base = letras_de_rol(usuario, modulo)
    ajuste = ajustes_de(usuario)[0].get(modulo)
    if ajuste is None:
        return base
    return ajuste + ("P" if "P" in base else "")


def puede_accion(usuario, modulo: str, accion: str) -> bool:
    """«ver», «crear» o «editar» según las letras de la matriz (el más restrictivo si hay dos roles) y el ajuste de
    la cuenta. El superusuario puede todo."""
    if not getattr(usuario, "is_active", False):
        return False
    if usuario.is_superuser:
        return True
    return _ACCION[accion] in letras_de(usuario, modulo)


def bandera_de_rol(usuario, nombre: str) -> bool:
    partes = _partes(usuario)
    return bool(partes) and all(nombre in BANDERAS_DE.get(r.clave, frozenset()) for r in partes)


def bandera(usuario, nombre: str) -> bool:
    if nombre not in BANDERAS:
        raise ValueError(f"Bandera desconocida: {nombre!r}")
    if not getattr(usuario, "is_active", False):
        return False
    if usuario.is_superuser:
        return True
    if not _partes(usuario):
        return False
    ajuste = ajustes_de(usuario)[1].get(nombre) if nombre in BANDERAS_AJUSTABLES else None
    return bandera_de_rol(usuario, nombre) if ajuste is None else bool(ajuste)


def es_interno(usuario) -> bool:
    """¿Tiene algún módulo interno? Quien solo tiene el portal (o nada) no entra al marco interno."""
    if not getattr(usuario, "is_authenticated", False):
        return False
    return any(permisos.puede(usuario, clave, "ver") for clave in _INTERNOS)


def usuarios_que_venden(conservar=()):
    """Las opciones de una lista de «Vendedor»: quien está activo y puede crear cotizaciones. `conservar` son los pk que
    van aunque ya no vendan, para que editar un registro no le borre al vendedor que tiene."""
    modelo = get_user_model()
    venden = [u.pk for u in modelo.objects.filter(is_active=True) if puede_accion(u, "cotizaciones", "crear")]
    return modelo.objects.filter(Q(pk__in=venden) | Q(pk__in=conservar)).order_by("first_name", "last_name", "username")


# Roles que dan control total (TODO): solo un administrador los asigna o gestiona cuentas que los tienen.
ROLES_DE_ADMINISTRADOR = frozenset(clave for clave, valor in MATRIZ.items() if valor == TODO)


def es_cuenta_de_administrador(cuenta) -> bool:
    rol = permisos.rol_de_cuenta(cuenta)
    return bool(cuenta.is_superuser or (rol and rol.clave in ROLES_DE_ADMINISTRADOR))


def puede_gestionar(por, cuenta) -> bool:
    """¿Puede `por` editar, desactivar o restablecer la contraseña de `cuenta`? Quien edita usuarios sin ser
    administrador no toca cuentas de Dirección ni del superusuario: restablecer la contraseña de una y verla en pantalla
    era tomar el control total (consejo 2026-11-03)."""
    return permisos.es_admin(por) or not es_cuenta_de_administrador(cuenta)
