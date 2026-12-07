from djangom import permisos
from djangom.permisos import registro

from nucleo import marco
from nucleo.roles import MATRIZ, MODULOS, NOMBRES, TODO, bandera, es_interno, puede_accion, solo_lo_propio

from .base import Base


class Matriz(Base):
    def nivel(self, rol, modulo):
        return registro.roles[rol].nivel(modulo)

    def test_roles_y_modulos_registrados(self):
        for clave in MATRIZ:
            self.assertEqual(registro.roles[clave].nombre, NOMBRES[clave])
        claves = {c for c, _ in MODULOS}
        self.assertTrue(claves <= set(registro.modulos))
        for _, entrada in marco.entradas():
            self.assertIn(entrada.modulo, claves, entrada.url)

    def test_direccion_todo_incluso_inventario_y_movimientos(self):
        """Cambio deliberado frente al original: Dirección edita inventario y movimientos."""
        self.assertEqual(MATRIZ["direccion"], TODO)
        cuenta = self.usuario("direccion")
        for modulo in ("inventario", "movimientos"):
            self.assertTrue(permisos.puede(cuenta, modulo, "editar"))
            self.assertTrue(puede_accion(cuenta, modulo, "crear"))

    def test_administracion(self):
        cuenta = self.usuario("administracion")
        self.assertEqual(self.nivel("administracion", "inventario"), "editar")
        self.assertTrue(puede_accion(cuenta, "configuracion", "editar"))
        self.assertFalse(puede_accion(cuenta, "configuracion", "crear"))
        self.assertTrue(bandera(cuenta, "es_admin"))
        self.assertFalse(bandera(cuenta, "es_direccion"))
        self.assertEqual(self.nivel("administracion", "portal"), "ninguno")

    def test_ventas(self):
        cuenta = self.usuario("ventas")
        for modulo in ("cotizaciones", "crm", "comisiones", "levantamientos", "reportes"):
            self.assertTrue(solo_lo_propio("ventas", modulo), modulo)
        self.assertFalse(solo_lo_propio("ventas", "clientes"))
        self.assertEqual(self.nivel("ventas", "inventario"), "ver")
        self.assertEqual(self.nivel("ventas", "costos"), "ninguno")
        # Cambio deliberado: con «crear» en órdenes de trabajo también captura el formulario (nivel editar).
        self.assertEqual(self.nivel("ventas", "ordenes_trabajo"), "editar")
        self.assertTrue(puede_accion(cuenta, "ordenes_trabajo", "crear"))
        self.assertFalse(puede_accion(cuenta, "ordenes_trabajo", "editar"))
        self.assertTrue(bandera(cuenta, "solicitar_compra"))
        self.assertFalse(bandera(cuenta, "forecast_completo"))

    def test_compras_almacen_taller_portal(self):
        self.assertEqual(self.nivel("compras", "costos"), "ver")
        self.assertEqual(self.nivel("compras", "comisiones"), "ninguno")
        self.assertEqual(self.nivel("compras", "ordenes_compra"), "editar")
        self.assertEqual(self.nivel("almacen", "productos"), "editar")
        # Pedido de COEBSA (2026-11-06): Almacén ya no entra a Compras. La bandera queda para quien se le dé el módulo.
        self.assertEqual(self.nivel("almacen", "ordenes_compra"), "ninguno")
        self.assertTrue(bandera(self.usuario("almacen"), "recibir_compra"))
        taller = self.usuario("taller")
        self.assertTrue(puede_accion(taller, "ordenes_trabajo", "editar"))
        self.assertFalse(puede_accion(taller, "ordenes_trabajo", "crear"))
        self.assertTrue(bandera(taller, "cerrar_ot"))
        self.assertEqual(dict(registro.roles["cliente_portal"].niveles), {"portal": "ver"})

    def test_interno(self):
        self.assertTrue(es_interno(self.usuario("taller")))
        self.assertFalse(es_interno(self.usuario("cliente_portal")))

    def test_menu_por_rol(self):
        self.entrar("taller")
        menu = self.client.get("/").context["marco"].menu
        nombres = [e.nombre for _, lista, _ in menu["grupos"] for e in lista]
        self.assertEqual(nombres, ["Levantamientos", "Órdenes de trabajo", "Equipos", "Inventario", "Material no inventariado",
                                   "Productos"])
        self.assertIsNone(menu["configuracion"])
