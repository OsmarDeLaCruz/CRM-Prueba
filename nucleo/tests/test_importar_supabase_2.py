"""Importación desde Supabase, bloque 2: clientes, proveedores, personas de contacto y piezas del portal."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from djangom.contactos.models import Contacto

from abasto.models import FichaProveedor
from almacen.models import Marca
from comercial.models import FichaCliente, PiezaPortal

C1, C2, C3, P1, VEND, PROD = (f"00000000-0000-0000-0000-00000000000{n}" for n in (1, 2, 3, 4, 5, 6))
BASE = {"activo": True, "codigo": 1002, "razon_social": "Bombas del Bajío", "nombre_comercial": "Bajío", "rfc": None,
        "email": "compras@bajio.mx", "telefonos": "3312345678", "sitio_web": None, "notas": "Contacto: Juan",
        "direccion": None, "colonia": None, "cp": None, "ciudad": None, "estado": None, "dias_credito": 15,
        "limite_credito": 0.0, "moneda_default": "USD", "condiciones_pago": "Contado", "etiquetas": ["VIP"],
        "es_cuenta_clave": True, "portal_activo": True, "portal_mostrar_cantidad": False, "vendedor_id": VEND}


def cliente(id_, **extra):
    return {"id": id_, **BASE, **extra}


FILAS = {
    "profiles": [{"id": VEND, "email": "Vende@Prueba.mx", "nombre_completo": "Vendedor Uno", "rol": "ventas"}],
    "productos": [{"id": PROD, "clave": "P-1", "descripcion": "Pieza", "activo": True, "razon_social_id": None,
                   "unidad": "PZA", "familia_catalogo_id": None}],
    "clientes": [
        cliente(C1, direccion="Calle 8-A 1580", colonia="Ferrocarril", cp="44440", ciudad="Guadalajara", estado="Jalisco"),
        cliente(C2, codigo=1003, razon_social="Teléfono Roto", telefonos="123", cp="x", direccion="Av. Sin CP 5",
                rfc="BAD", vendedor_id=None, etiquetas=[]),
        cliente(C3, codigo=1004, razon_social="Taller Pérez", rfc="PEPJ800101AB1", vendedor_id=None, etiquetas=[]),
    ],
    "cliente_contactos": [
        {"id": "20000000-0000-0000-0000-000000000001", "cliente_id": C1, "nombre": "Ana", "puesto": "Compras",
         "email": "ana@bajio.mx", "telefono": None, "celular": "3312345678", "es_principal": True,
         "es_contacto_tecnico": True, "notas": "Prefiere WhatsApp"},
        {"id": "20000000-0000-0000-0000-000000000002", "cliente_id": C1, "nombre": "Beto", "puesto": None,
         "email": None, "telefono": "12", "celular": None, "es_principal": False, "es_contacto_tecnico": False,
         "notas": None},
        {"id": "20000000-0000-0000-0000-000000000003", "cliente_id": C3, "nombre": "Chema", "puesto": "Dueño",
         "email": None, "telefono": "3312345678", "celular": None, "es_principal": True,
         "es_contacto_tecnico": False, "notas": None},
    ],
    "cliente_productos_portal": [
        {"id": "30000000-0000-0000-0000-000000000001", "cliente_id": C1, "producto_id": PROD, "activo": True,
         "alias_cliente": "Pieza del cliente", "equipo_relacionado": None, "consumo_estimado_mensual": 3.0,
         "notas": None},
    ],
    "proveedores": [
        {"id": P1, "razon_social": "Refacciones SA", "rfc": "SAME0101012A3", "email": None, "telefonos": None,
         "contacto": "Luis", "notas": None, "direccion": None, "cp": None, "ciudad": None, "estado": None,
         "moneda_default": "MXN", "dias_credito": 30, "tiempo_entrega_dias_default": 10, "descuento_fijo_pct": 5.0,
         "marcas": ["ABB", "NUEVA"], "activo": True},
    ],
}


class ImportarBloque2(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        Marca.objects.create(nombre="ABB")

    def importar(self, *bloques):
        salida = StringIO()
        for b in bloques or ("1", "2"):
            call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", b, stdout=salida)
        return salida.getvalue()

    def prueba_base(self):
        # El bloque 1 trae productos de FILAS["productos"]; sin empresa ni existencia no necesita más.
        self.importar("1")

    def test_cliente_completo(self):
        self.prueba_base()
        self.importar("2")
        c = Contacto.objects.get(nombre="Bombas del Bajío")
        self.assertTrue(c.es_cliente)
        self.assertEqual((c.nombre_comercial, c.correo, c.telefono), ("Bajío", "compras@bajio.mx", "523312345678"))  # el sistema guarda la lada del país
        self.assertEqual([e.nombre for e in c.etiquetas.all()], ["VIP"])
        d = c.direcciones.get()
        self.assertEqual((d.calle, d.cp, d.estado, d.principal), ("Calle 8-A 1580", "44440", "JAL", True))
        f = c.ficha_cliente
        self.assertEqual((f.codigo, f.dias_credito, f.moneda, f.condiciones_pago), ("C1002", 15, "USD", "Contado"))
        self.assertTrue(f.es_cuenta_clave and f.portal_activo)
        self.assertIsNone(f.limite_credito)  # 0 en el origen es «sin límite»

    def test_lo_que_no_pasa_la_validacion_se_conserva_aparte(self):
        self.prueba_base()
        self.importar("2")
        c = Contacto.objects.get(nombre="Teléfono Roto")
        self.assertEqual(c.telefono, "")
        self.assertEqual(c.extra["telefono_anterior"], "123")
        self.assertEqual(c.extra["rfc_anterior"], "BAD")
        self.assertEqual(c.direcciones.count(), 0)
        self.assertIn("Av. Sin CP 5", c.notas)  # la dirección sin CP válido no se pierde
        p = Contacto.objects.get(nombre="Taller Pérez")  # RFC válido sin régimen ni CP fiscal: la factura lo exige
        self.assertEqual(p.rfc, "")
        self.assertEqual(p.extra["rfc_anterior"], "PEPJ800101AB1")

    def test_personas_de_contacto(self):
        self.prueba_base()
        self.importar("2")
        c = Contacto.objects.get(nombre="Bombas del Bajío")
        ana, beto = c.personas.get(nombre="Ana"), c.personas.get(nombre="Beto")
        self.assertEqual((ana.puesto, ana.telefono, ana.principal), ("Compras (contacto técnico)", "523312345678", True))
        self.assertIn("Ana: Prefiere WhatsApp", c.notas)
        self.assertEqual(beto.telefono, "")
        self.assertIn("telefono anterior: 12", c.notas)
        # Un cliente que es persona física no admite personas de contacto: sus datos van a las notas.
        taller = Contacto.objects.get(nombre="Taller Pérez")
        self.assertEqual(taller.personas.count(), 0)
        self.assertIn("Chema", taller.notas)

    def test_vendedor_por_correo_y_sin_cuenta_no_se_pierde(self):
        self.prueba_base()
        self.importar("2")
        self.assertIsNone(Contacto.objects.get(nombre="Bombas del Bajío").responsable)
        self.assertEqual(Contacto.objects.get(nombre="Bombas del Bajío").extra["vendedor_anterior"], "Vendedor Uno")
        usuario = get_user_model().objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("2")  # el paso de responsables se repite cuando ya existe la cuenta
        c = Contacto.objects.get(nombre="Bombas del Bajío")
        self.assertEqual(c.responsable, usuario)
        self.assertNotIn("vendedor_anterior", c.extra)

    def test_proveedor_con_marcas(self):
        self.prueba_base()
        self.importar("2")
        p = Contacto.objects.get(nombre="Refacciones SA")
        self.assertTrue(p.es_proveedor and not p.es_cliente)
        f = FichaProveedor.objects.get(contacto=p)
        self.assertEqual((f.moneda, f.dias_credito, f.tiempo_entrega_dias, str(f.descuento_fijo)), ("MXN", 30, 10, "5.00"))
        self.assertEqual(sorted(m.nombre for m in f.marcas.all()), ["ABB", "NUEVA"])
        self.assertIn("Contacto: Luis", p.notas)

    def test_piezas_del_portal(self):
        self.prueba_base()
        self.importar("2")
        pieza = PiezaPortal.objects.get()
        self.assertEqual((pieza.cliente.nombre, pieza.producto.codigo, pieza.alias_cliente),
                         ("Bombas del Bajío", "P-1", "Pieza del cliente"))

    def test_se_puede_repetir_sin_duplicar(self):
        self.prueba_base()
        self.importar("2")
        antes = (Contacto.objects.count(), PiezaPortal.objects.count(), FichaCliente.objects.count())
        salida = self.importar("2")
        self.assertEqual((Contacto.objects.count(), PiezaPortal.objects.count(), FichaCliente.objects.count()), antes)
        self.assertIn("clientes: 3 ya estaban", salida)
