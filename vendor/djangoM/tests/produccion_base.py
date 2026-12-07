"""Base de las pruebas de djangom.produccion: roles, almacenes con existencias, un producto con su lista vigente.

`mesa` lleva 2 de `tabla` (merma 0) y 4 de `tornillo` (merma 10 %) por unidad. Una orden de 10 requiere 20 tablas y 44
tornillos; al costo de referencia de catálogo (50 y 2) su estándar es 1,088.00. Hay 100 tablas a 60 y 200 tornillos a 3.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom import acciones, permisos
from djangom.catalogo.models import Producto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen
from djangom.permisos import registro
from djangom.produccion import servicios
from djangom.produccion.servicios import DatosComponente, DatosConsumo

User = get_user_model()
D = Decimal
AJUSTES = {"VENTAS_INVENTARIO": False, "COMPRAS_INVENTARIO": False, "PERIODO_ANIO_MIN": 2020}


@override_settings(ROOT_URLCONF="tests.produccion_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    """Roles: lector (ver), operador (editar) y jefe (administrar). `otro` es operador también."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        mismos = {"ventas": "ver", "contactos": "ver", "catalogo": "ver", "organizacion": "ver"}
        permisos.registrar_rol("lector", "Lector", {**mismos, "produccion": "ver"})
        permisos.registrar_rol("operador", "Operador", {**mismos, "produccion": "editar"})
        permisos.registrar_rol("jefe", "Jefe", {**mismos, "produccion": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefa = cls.usuario("jefa", "jefe")
        cls.operador = cls.usuario("operador", "operador")
        cls.otro = cls.usuario("otro", "operador")
        cls.lector = cls.usuario("lector", "lector")
        cls.bodega = Almacen.objects.create(nombre="Bodega", clave="BOD", por_defecto=True)
        cls.terminado = Almacen.objects.create(nombre="Terminado", clave="TER")
        cls.mesa = Producto.objects.create(codigo="M-1", nombre="Mesa", precio=D("900"), costo=D("100"))
        cls.tabla = Producto.objects.create(codigo="T-1", nombre="Tabla", precio=D("80"), costo=D("50"))
        cls.tornillo = Producto.objects.create(codigo="R-1", nombre="Tornillo", precio=D("5"), costo=D("2"))
        cls.flete = Producto.objects.create(
            codigo="S-1", nombre="Flete", tipo="servicio", inventariable=False, precio=D("1"), costo=D("1")
        )
        inventario.entrada(cls.tabla, cls.bodega, D("100"), D("60"), usuario=cls.jefa)
        inventario.entrada(cls.tornillo, cls.bodega, D("200"), D("3"), usuario=cls.jefa)
        cls.lista = servicios.crear_lista(cls.jefa, cls.mesa, cls.componentes())
        servicios.publicar_lista(cls.lista, cls.jefa)

    @classmethod
    def componentes(cls):
        return [DatosComponente(cls.tabla, D("2")), DatosComponente(cls.tornillo, D("4"), D("10"))]

    @staticmethod
    def usuario(nombre, rol):
        u = User.objects.create_user(nombre, password="x", first_name=nombre.capitalize())
        permisos.asignar_rol(u, rol)
        return u

    def correr(self, nombre, usuario, datos=None, **kw):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp", **kw)

    def orden(self, cantidad="10", **campos):
        campos.setdefault("almacen_materiales", self.bodega)
        campos.setdefault("almacen_destino", self.terminado)
        return servicios.crear_orden(self.jefa, self.mesa, D(cantidad), **campos)

    def liberada(self, cantidad="10", **campos):
        return servicios.liberar(self.orden(cantidad, **campos), self.jefa)

    def material(self, orden, producto):
        return orden.materiales.get(producto=producto)

    def consumir(self, orden, producto, cantidad, es_merma=False):
        partida = DatosConsumo(self.material(orden, producto), D(cantidad), es_merma)
        return servicios.consumir(orden, self.jefa, [partida])[0]

    def existencia(self, producto, almacen=None):
        return inventario.existencia(producto, almacen)

    def assertLibroCuadra(self):
        self.assertEqual(inventario.recalcular_existencias(), [])
