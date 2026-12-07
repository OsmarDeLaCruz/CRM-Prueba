from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from djangom.auditoria import historial
from djangom.contactos.models import Contacto

from almacen.models import Equivalencia
from catalogos import servicios as s
from comercial.models import FichaCliente
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class ServiciosCatalogos(Base):
    def setUp(self):
        self.u = self.usuario("direccion")

    def test_cliente_con_codigo_consecutivo_y_persona(self):
        uno = s.crear_cliente(self.u, {"nombre": "Lácteos"}, {"dias_credito": 30}, ["Mayoreo"],
                              {"nombre": "Ana Ruiz", "telefono": "", "correo": ""})
        dos = s.crear_cliente(self.u, {"nombre": "Bebidas"})
        self.assertEqual(uno.ficha_cliente.codigo, "C0001")
        self.assertEqual(FichaCliente.objects.get(contacto=dos).codigo, "C0002")
        self.assertTrue(uno.personas.get().principal)
        self.assertTrue(historial(uno).exists())

    def test_codigo_sigue_despues_del_existente(self):
        viejo = fabrica.cliente("Viejo")
        FichaCliente.objects.create(contacto=viejo, codigo="C0041")
        nuevo = s.crear_cliente(self.u, {"nombre": "Nuevo"})
        self.assertEqual(nuevo.ficha_cliente.codigo, "C0042")

    def test_codigo_repetido(self):
        a = s.crear_cliente(self.u, {"nombre": "A"})
        b = s.crear_cliente(self.u, {"nombre": "B"})
        with self.assertRaises(ValidationError):
            s.guardar_ficha_cliente(b, self.u, {"codigo": a.ficha_cliente.codigo})

    def test_ficha_de_cliente_exige_cliente(self):
        with self.assertRaises(ValidationError):
            s.guardar_ficha_cliente(fabrica.proveedor(), self.u, {})

    def test_proveedor_con_marcas(self):
        goulds = s.marca_por_nombre("Goulds")
        self.assertEqual(s.marca_por_nombre("GOULDS"), goulds)
        p = s.crear_proveedor(self.u, {"nombre": "Hidráulica"}, {"tiempo_entrega_dias": 8}, [goulds])
        self.assertTrue(p.es_proveedor)
        self.assertFalse(p.es_cliente)
        self.assertEqual(list(p.ficha_proveedor.marcas.all()), [goulds])

    def test_pieza_especial_con_clave_de_serie(self):
        p = s.crear_producto(self.u, {"codigo": "", "nombre": "Sello especial"}, {}, especial=True)
        q = s.crear_producto(self.u, {"codigo": "", "nombre": "Otro"}, {}, especial=True)
        self.assertEqual((p.codigo, q.codigo), ("ESP-0001", "ESP-0002"))
        self.assertFalse(p.inventariable)

    def test_producto_limpia_descripcion_y_clave_unica(self):
        p = s.crear_producto(self.u, {"codigo": "0.2248.223", "nombre": "0.2248.223 - SELLO"},
                             {"costo_ultimo": Decimal("12.5")}, minimo=3)
        self.assertEqual(p.nombre, "SELLO")
        self.assertIsNotNone(p.ficha.costo_ultimo_fecha)
        self.assertEqual(Decimal(p.extra["inventario_minimo"]), 3)
        with self.assertRaises(ValidationError):
            s.crear_producto(self.u, {"codigo": "0.2248.223", "nombre": "X"})

    def test_actualizar_producto_y_clave(self):
        p = s.crear_producto(self.u, {"codigo": "A1", "nombre": "Bomba"})
        s.crear_producto(self.u, {"codigo": "B2", "nombre": "Otra"})
        with self.assertRaises(PermissionDenied):
            s.actualizar_producto(p, self.usuario("administracion", "adm@prueba.mx"), {"codigo": "B"}, {})
        with self.assertRaises(ValidationError):
            s.actualizar_producto(p, self.u, {"codigo": "b2"}, {})
        p = s.actualizar_producto(p, self.u, {"codigo": " a1-n "}, {})
        self.assertEqual(p.codigo, "A1-N")
        p = s.actualizar_producto(p, self.u, {"nombre": "Bomba 2"}, {"linea": "GOULDS"}, minimo=0)
        self.assertEqual(p.nombre, "Bomba 2")
        self.assertEqual(p.ficha.linea, "GOULDS")

    def test_equivalencias(self):
        p = s.crear_producto(self.u, {"codigo": "A1", "nombre": "Bomba"})
        e = s.agregar_equivalencia(p, self.u, "X-99", "fabricante")
        with self.assertRaises(ValidationError):
            s.agregar_equivalencia(p, self.u, "x-99")
        s.quitar_equivalencia(e, self.u)
        self.assertFalse(Equivalencia.objects.exists())
        self.assertFalse(Contacto.objects.exists())
