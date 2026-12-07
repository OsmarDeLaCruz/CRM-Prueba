"""Roles configurables por proyecto: permiso por módulo (ninguno, ver, editar, administrar) y reglas por fila.

App de Django (`djangom.permisos`, label `djangom_permisos`). El proyecto declara en código sus módulos, sus roles y
el alcance por fila de cada modelo (ver `registro`); cada `migrate` sincroniza los grupos y permisos de Django.

    INSTALLED_APPS = [..., "djangom.permisos"]
    TEMPLATES[0]["OPTIONS"]["context_processors"] += ["djangom.permisos.contexto.permisos"]

    @permisos.requiere("ventas.ver", editar="ventas.editar")  # GET con ver; POST y demás con editar
    def pedido(request, pk):
        pedido = permisos.obtener(request.user, Pedido, pk=pk)  # ajeno: 404, no 403
        pedidos = permisos.visibles(request.user, Pedido.objects.filter(abierto=True))
        # Lo que cruza un JOIN no pasa por el alcance del otro modelo: filtro_por / visibles_por (T2-10).
        lineas = Linea.objects.annotate(n=Count("pedidos", filter=permisos.filtro_por(request.user, Linea, "pedidos")))

    {% load djangom_permisos %}{% if user|puede:"ventas.editar" %}…{% endif %}

Origen: Creativo (`crm/permisos.py`: rol en `Perfil.rol`, `clientes_de`/`pedidos_de`, 404 sobre otra línea) y cimejal
(grupos de Django fijos en código: Dirección, Prospección, Atención; `puede_configurar`, `solo_direccion`).

Por qué auth.Group y no el `Perfil.rol` de Creativo
---------------------------------------------------
El rol es un auth.Group y cada nivel de cada módulo un auth.Permission («editar_ventas», acumulativos: quien edita
también tiene «ver_ventas»). Así:

- `user.has_perm("djangom_permisos.editar_ventas")`, `PermissionRequiredMixin` y cualquier librería que pregunte a
  Django dan la misma respuesta que `puede`. Con `Perfil.rol`, Django no sabía nada del rol y cada permiso era una
  función a mano (`puede_facturar`, `puede_ver_analitica`) que había que copiar y renombrar en cada CRM.
- El admin y la pantalla de usuarios asignan el rol con el modelo que ya existe (cimejal lo hacía así); un permiso
  suelto a una persona («esta vendedora sí ve reportes») se da en el admin sin inventar un rol nuevo.
- Lo que queda del Perfil es lo que no es un permiso: las líneas que atiende, su firma. El alcance por fila lo lee.

Lo que Creativo resolvió y se conserva: un usuario lleva un solo rol visible (`asignar_rol` lo asegura), el administrador ve todo (superusuario o rol con `todo=True`: todos los
módulos y todas las filas, sin depender de que alguien sincronice) y sin rol no se ve ninguna fila. Lo que cimejal
resolvió: los grupos ajenos a los roles se conservan, el select de rol empieza vacío y la superusuaria entra aunque no
tenga grupo. El costo frente a `Perfil.rol` es que el código manda sobre los permisos de los grupos de rol: lo que se
les cambie a mano en el admin vuelve a lo declarado en el siguiente `migrate`.

Lo que cimejal resolvió en uso real (0.2.0): `puede` lee rol y permisos en una consulta por petición, sin `has_perm`;
con dos grupos de rol manda el más restrictivo (`combinar`; `Rol.partes` para las reglas propias del proyecto);
`rol_de_cuenta` da el rol de cualquier cuenta, activa o no; `requiere(..., editar=)` distingue leer de cambiar; cada
módulo puede traer su 403; y `antes` junta varios grupos viejos en un rol.

Ajuste por cuenta (T2-02, coebsa 095fe22): los roles siguen en código; a una cuenta se le da o quita un nivel por
módulo sobre su rol (AjusteDePermisos), que `puede` lee en su misma consulta. Se gestiona solo por `cuentas`
(`cambiar_rol`, `guardar_ajustes`): candado, nadie gestiona a quien tiene más, nadie se ajusta a sí mismo, solo
personas, con bitácora. Un CRM no escribe `_djangom_rol` ni `_djangom_codigos`.

Ajustes (`DJANGOM`): PERMISOS_MENSAJE, PERMISOS_PLANTILLA_403, PERMISOS_SIN_ROL, PERMISOS_NOMBRE_SUPERUSUARIO.
"""

from ._registro import (
    NIVELES,
    SEPARADOR_ROLES,
    Modulo,
    Rol,
    alcance_de,
    combinar,
    declarar_modelos,
    heredar_alcance,
    modulo_del_modelo,
    opciones_de_rol,
    registrar_alcance,
    registrar_modulo,
    registrar_restriccion,
    registrar_rol,
    registro,
    rol_de_grupos,
    solo_de,
    solo_lo_mio,
)

# Lo que toca modelos se importa al usarse: Django importa este paquete antes de tener listas las apps.
_PEREZOSOS = {
    "asignar_rol": "nucleo",
    "ajustes_de": "cuentas",
    "cambiar_rol": "cuentas",
    "guardar_ajustes": "cuentas",
    "es_admin": "nucleo",
    "exigir": "nucleo",
    "filtro_por": "nucleo",
    "modulos_visibles": "nucleo",
    "nivel_de": "nucleo",
    "nombre_rol": "nucleo",
    "obtener": "nucleo",
    "olvidar": "nucleo",
    "puede": "nucleo",
    "rol_de": "nucleo",
    "rol_de_cuenta": "nucleo",
    "sincronizar": "nucleo",
    "visibles": "nucleo",
    "visibles_por": "nucleo",
    "CamposPorPermiso": "formularios",
    "RequierePermiso": "vistas",
    "requiere": "vistas",
    "sin_permiso": "vistas",
}

__all__ = [
    "NIVELES",
    "SEPARADOR_ROLES",
    "Modulo",
    "Rol",
    "alcance_de",
    "combinar",
    "declarar_modelos",
    "heredar_alcance",
    "modulo_del_modelo",
    "opciones_de_rol",
    "registrar_alcance",
    "registrar_restriccion",
    "registrar_modulo",
    "registrar_rol",
    "registro",
    "rol_de_grupos",
    "solo_de",
    "solo_lo_mio",
    *_PEREZOSOS,
]


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
