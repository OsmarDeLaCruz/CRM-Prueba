"""Tarea 22 del 30 de noviembre: antes de cargar el inventario de IFB se retiran solo los productos incoherentes."""

from decimal import Decimal as D
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from djangom.catalogo.models import Producto

from catalogos.management.commands.limpiar_productos_prueba import motivos
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class LimpiarProductosIncoherentes(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.ifb = fabrica.razon("IFB")
        fabrica.etapas()
        self.cliente = fabrica.cliente()
        self.vendedor = self.usuario("ventas", "v@prueba.mx")
        # Incoherentes: uno libre, uno con existencia (kardex) y uno en una cotización.
        self.libre = self.producto("PRUEBA-1", "Producto de prueba")
        self.con_stock = self.producto("DEMO-STOCK", "Bomba demo", existencia=4)
        self.en_cotizacion = self.producto("XYZ-1", "xx")
        comercial.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": self.en_cotizacion, "cantidad": 1, "precio_unitario": D("10")}])  # fmt: skip
        # Coherentes: se quedan aunque tengan clave parecida a las de prueba.
        self.real = self.producto("BOM-3196", "Bomba centrífuga 3196 1x2-8 Goulds")
        self.real_demo = self.producto("SELLO-DEMOSTRADOR", "Sello mecánico de carburo para bomba ANSI")

    def producto(self, clave, nombre, **extra):
        p = fabrica.producto(clave, precio="10", costo="5", **extra)
        Producto.objects.filter(pk=p.pk).update(nombre=nombre)
        return Producto.objects.get(pk=p.pk)

    def correr(self, *args):
        salida = StringIO()
        call_command("limpiar_productos_prueba", *args, stdout=salida)
        return salida.getvalue()

    def test_que_es_incoherente(self):
        casos = {
            ("A-1", ""): "sin descripción", ("A-1", "A-1"): "es solo la clave", ("A-1", "x"): "sin sentido",
            ("A-1", "123 456"): "sin sentido", ("A-1", "Cople de prueba"): "de prueba", ("TEST-9", "Cople Falk"): "de prueba",
            ("A 1", "Cople Falk"): "caracteres raros", ("A-1", "Cople Falk serie 10"): None,
            ("DEMO-REAL", "Sello mecánico de carburo"): "de prueba",
        }  # fmt: skip
        for (clave, nombre), esperado in casos.items():
            with self.subTest(clave=clave, nombre=nombre):
                p = Producto(codigo=clave, nombre=nombre)
                texto = "; ".join(motivos(p))
                if esperado is None:
                    self.assertEqual(texto, "")
                else:
                    self.assertIn(esperado, texto)

    def test_el_informe_solo_enlista_incoherentes_y_no_cambia_nada(self):
        antes = Producto.objects.count()
        texto = self.correr()
        self.assertIn("Se borrarían (sin historia): 1", texto)
        self.assertIn("Se desactivarían (con kardex o documentos): 2", texto)
        self.assertIn("'PRUEBA-1'", texto)
        self.assertIn("dice que es de prueba", texto)
        self.assertNotIn("BOM-3196", texto)
        self.assertIn("Informe solamente", texto)
        self.assertEqual(Producto.objects.count(), antes)

    @override_settings(DEBUG=True)
    def test_aplicar_toca_solo_los_incoherentes(self):
        texto = self.correr("--aplicar")
        self.assertIn("1 borrados y 2 desactivados", texto)
        self.assertFalse(Producto.objects.filter(codigo="PRUEBA-1").exists())
        for codigo in ("DEMO-STOCK", "XYZ-1"):
            self.assertFalse(Producto.objects.get(codigo=codigo).activo)
        for codigo in ("BOM-3196", "SELLO-DEMOSTRADOR"):  # coherentes: intactos y activos
            self.assertTrue(Producto.objects.get(codigo=codigo).activo)

    @override_settings(DEBUG=True)
    def test_el_prefijo_limita_la_revision(self):
        self.correr("--prefijo", "PRUEBA-", "--aplicar")
        self.assertFalse(Producto.objects.filter(codigo="PRUEBA-1").exists())
        self.assertTrue(Producto.objects.get(codigo="DEMO-STOCK").activo)

    @override_settings(DEBUG=False)
    def test_en_produccion_pide_confirmar(self):
        with self.assertRaises(CommandError):
            self.correr("--aplicar")
        self.assertTrue(Producto.objects.filter(codigo="PRUEBA-1").exists())
        self.correr("--aplicar", "--confirmo")
        self.assertFalse(Producto.objects.filter(codigo="PRUEBA-1").exists())

    @override_settings(DEBUG=True)
    def test_despues_de_limpiar_se_carga_el_inventario_de_ifb_en_su_almacen(self):
        from djangom.inventario.models import Existencia

        from almacen.servicios import almacen_de
        from catalogos.importaciones import ImportarProductos

        self.correr("--aplicar")
        imp = ImportarProductos(usuario=self.vendedor, razon_social=self.ifb)
        fila = {"codigo": "IFB-100", "nombre": "Bomba lobular", "existencia": D("7"), "costo_unitario": D("1500"),
                "moneda_costo": "MXN"}  # fmt: skip
        imp.revisar(fila, None)
        imp.guardar(fila, None)
        producto = Producto.objects.get(codigo="IFB-100")
        self.assertEqual(Existencia.objects.get(producto=producto).almacen, almacen_de(self.ifb))
        self.assertEqual(Existencia.objects.get(producto=producto).cantidad, D("7"))
