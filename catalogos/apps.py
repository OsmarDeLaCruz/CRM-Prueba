from django.apps import AppConfig


class CatalogosConfig(AppConfig):
    name = "catalogos"

    def ready(self):
        """Pestañas de vistas guardadas de las listas: reproducen filtros que ya existen, y cada contador usa la
        misma función que arma la lista."""
        from djangom import vistas

        from . import vistas_clientes, vistas_productos, vistas_proveedores

        P = vistas.Predefinida
        vistas.registrar(
            "catalogos:clientes",
            [P("Activos"), P("Mis clientes", "vendedor=yo"), P("Cuentas clave", "clave=1"),
             P("Sin vendedor", "vendedor=sin"), P("Inactivos", "estado=inactivos")],
            contar=vistas_clientes.contar, permiso="clientes.ver",
        )  # fmt: skip
        vistas.registrar(
            "catalogos:proveedores", [P("Activos"), P("Inactivos", "estado=inactivos")],
            contar=vistas_proveedores.contar, permiso="proveedores.ver",
        )  # fmt: skip
        vistas.registrar(
            "catalogos:productos",
            [P("Activos"), P("Con existencia", "existencia=con"), P("Sin existencia", "existencia=sin"),
             P("Bajo el mínimo", "existencia=bajo"), P("Inactivos", "estado=inactivos")],
            contar=vistas_productos.contar, permiso="productos.ver",
        )  # fmt: skip
