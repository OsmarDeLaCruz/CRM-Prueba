"""Importación desde Supabase, bloque 1: empresas, catálogos, productos e inventario separado por empresa."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command
from django.test import TestCase
from djangom.catalogo.models import Producto
from djangom.inventario.models import Existencia

from almacen.models import FichaProducto, Marca
from nucleo.models import EquivalenciaSupabase, Familia, RazonSocial

COE, IFB, FAM, FAM2 = (f"00000000-0000-0000-0000-00000000000{n}" for n in (1, 2, 3, 4))


def producto(n, **extra):
    base = {
        "id": f"10000000-0000-0000-0000-{n:012d}", "clave": f"P-{n}", "descripcion": f"Pieza {n}", "activo": True,
        "costo_ultimo": 100.0, "costo_ultimo_fecha": "2026-10-06", "moneda_costo": "MXN", "moneda_precio": "MXN",
        "precio_lista": 150.0, "existencia": 0.0, "existencia_minima": 0.0, "es_equipo": False, "es_servicio": False,
        "inventariable": True, "unidad": "PZA", "marca": None, "familia": "otro", "familia_catalogo_id": FAM,
        "razon_social_id": COE, "margen_sugerido": 0.0, "ubicacion": None, "created_at": "2026-10-06T03:46:24+00:00",
    }
    return {**base, **extra}


FILAS = {
    "razones_sociales": [
        {"id": COE, "nombre": "Conexiones, Equipos y Bombas, S.A. de C.V.", "nombre_corto": "COEBSA", "prefijo_folio": "COE",
         "rfc": "CEB010402LW9", "direccion": "Calle 8-A No. 1580", "colonia": "Ferrocarril", "ciudad": "Guadalajara",
         "estado": "Jalisco", "cp": "44440", "activo": True},
        {"id": IFB, "nombre": "IFB", "nombre_corto": "IFB", "prefijo_folio": "IFB", "rfc": "XXX", "cp": "123", "activo": True},
    ],
    "marcas": [{"id": "20000000-0000-0000-0000-000000000001", "nombre": "ABB", "activa": True}],
    "familias_productos": [{"id": FAM, "nombre": "Sellos", "activo": True}, {"id": FAM2, "nombre": "Otros", "activo": True}],
    "productos": [
        producto(1, existencia=10.0, marca="ABB", existencia_minima=3.0),
        producto(2, existencia=4.0, razon_social_id=IFB, costo_ultimo=50.0),
        producto(3, existencia=-2.0),
        producto(4, moneda_costo="USD", costo_ultimo=10.0, es_equipo=True, ubicacion="Anaquel 2\npiso 4"),
        producto(5, inventariable=False, existencia=0.0, marca="NUEVA", familia_catalogo_id=None, familia="otros"),
    ],
}


class ImportarBloque1(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")

    def importar(self, *args):
        salida = StringIO()
        call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", "1", *args, stdout=salida)
        return salida.getvalue()

    def test_empresas_catalogos_y_productos(self):
        self.importar()
        self.assertEqual(RazonSocial.objects.count(), 2)
        coe = RazonSocial.objects.get(prefijo_folios="COE")
        self.assertEqual(coe.rfc, "CEB010402LW9")
        self.assertEqual(coe.codigo_postal, "44440")
        self.assertIn("Ferrocarril", coe.direccion)
        self.assertEqual(RazonSocial.objects.get(prefijo_folios="IFB").rfc, "")  # RFC y CP inválidos: se vacían
        self.assertEqual(Marca.objects.filter(nombre__in=["ABB", "NUEVA"]).count(), 2)
        self.assertEqual(Familia.objects.filter(nombre__in=["Sellos", "Otros"]).count(), 2)  # sin duplicar las sembradas
        self.assertEqual(Producto.objects.count(), 5)
        p1 = Producto.objects.get(codigo="P-1")
        self.assertEqual(p1.precio, Decimal("150"))
        self.assertEqual(p1.costo, Decimal("100"))
        self.assertEqual(p1.extra["inventario_minimo"], "3")
        self.assertEqual(p1.ficha.marca.nombre, "ABB")
        self.assertEqual(p1.ficha.familia, Familia.objects.get(nombre="Sellos").clave)
        p4 = Producto.objects.get(codigo="P-4")
        self.assertIsNone(p4.costo)  # el costo en dólares queda en la ficha, no como costo en pesos
        self.assertEqual((p4.ficha.costo_ultimo, p4.ficha.moneda_costo), (Decimal("10"), "USD"))
        self.assertEqual(p4.ficha.nota_ubicacion, "Anaquel 2 piso 4")
        self.assertEqual(FichaProducto.objects.get(producto__codigo="P-5").familia, Familia.objects.get(nombre="Otros").clave)

    def test_cada_empresa_tiene_su_inventario(self):
        self.importar()
        p1, p2 = Producto.objects.get(codigo="P-1"), Producto.objects.get(codigo="P-2")
        coe, ifb = RazonSocial.objects.get(prefijo_folios="COE"), RazonSocial.objects.get(prefijo_folios="IFB")
        self.assertNotEqual(coe.almacen_id, ifb.almacen_id)
        self.assertEqual(Existencia.objects.get(producto=p1, almacen=coe.almacen).cantidad, Decimal("10"))
        self.assertEqual(Existencia.objects.get(producto=p2, almacen=ifb.almacen).cantidad, Decimal("4"))
        self.assertFalse(Existencia.objects.filter(producto=p2, almacen=coe.almacen).exists())
        self.assertEqual(Existencia.objects.get(producto=p2).costo_promedio, Decimal("50"))

    def test_la_existencia_negativa_no_entra_y_se_avisa(self):
        salida = self.importar()
        self.assertFalse(Existencia.objects.filter(producto__codigo="P-3", cantidad__lt=0).exists())
        self.assertIn("existencia negativa", salida)

    def test_se_puede_repetir_sin_duplicar(self):
        self.importar()
        antes = (Producto.objects.count(), Existencia.objects.count(), EquivalenciaSupabase.objects.count())
        salida = self.importar()
        self.assertEqual((Producto.objects.count(), Existencia.objects.count(), EquivalenciaSupabase.objects.count()), antes)
        self.assertIn("productos: 5 ya estaban", salida)

    def test_simular_no_guarda_nada(self):
        salida = self.importar("--simular")
        self.assertIn("por crear", salida)
        self.assertEqual(Producto.objects.count(), 0)
        self.assertEqual(EquivalenciaSupabase.objects.count(), 0)

    def test_una_empresa_que_ya_existe_se_empareja_por_prefijo(self):
        existente = RazonSocial.objects.create(nombre="COEBSA", nombre_corto="COEBSA", prefijo_folios="COE")
        self.importar()
        self.assertEqual(RazonSocial.objects.filter(prefijo_folios="COE").count(), 1)
        existente.refresh_from_db()
        self.assertEqual(existente.rfc, "CEB010402LW9")  # llena lo vacío
        self.assertEqual(existente.nombre, "COEBSA")  # y no pisa lo que ya tenía

    def test_un_producto_malo_se_reporta_y_los_demas_entran(self):
        filas = FILAS["productos"] + [producto(9, clave="P-1")]  # clave repetida
        (self.carpeta / "productos.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "1 filas no se pudieron importar"):
            self.importar()
        self.assertEqual(Producto.objects.count(), 5)  # el malo no entra y no frena a los demás

    def test_carpeta_inexistente(self):
        with self.assertRaises(CommandError):
            call_command("importar_supabase", "--origen", str(self.carpeta / "no-existe"), stdout=StringIO())
