"""Importación desde Supabase, bloque 10: la bitácora de auditoría de la base anterior."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from djangom.auditoria.models import Registro

from nucleo.importacion_supabase.bloque10 import diferencias
from nucleo.tests.test_importar_supabase_3 import PROD, VEND, u
from nucleo.tests.test_importar_supabase_7 import FILAS as FILAS_7

COT = u(2, 7)


def fila(n, tabla, registro, accion, antes, despues, **extra):
    base = {"id": u(n, 70), "tabla": tabla, "registro_id": registro, "accion": accion, "usuario_id": VEND,
            "datos_antes": antes, "datos_despues": despues, "fecha": f"2026-10-{10 + n:02d}T10:00:00+00:00"}
    return {**base, **extra}


FILAS = {
    **FILAS_7,
    "bitacora": [
        fila(1, "cotizaciones", COT, "UPDATE", {"estado": "enviada", "total": 100.0, "updated_at": "a"},
             {"estado": "aceptada", "total": 100.0, "updated_at": "b"}),
        fila(2, "cotizaciones", COT, "UPDATE", {"estado": "aceptada", "updated_at": "b"}, {"estado": "aceptada", "updated_at": "c"}),  # ruido
        fila(3, "cotizaciones", COT, "INSERT", None, {"estado": "enviada"}),                                                          # alta
        fila(4, "productos", PROD, "UPDATE", {"precio_lista": 150.0, "notas": None}, {"precio_lista": 175.5, "notas": "ajustado"}),
        fila(5, "productos", u(99), "UPDATE", {"precio_lista": 1}, {"precio_lista": 2}),                                              # no existe
        fila(6, "importacion", None, "importar_productos", None, {"n": 3}),
    ],
}


class ImportarBloque10(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)
        self.importar("6", fallar=False)
        self.importar("7", fallar=False)
        self.salida = self.importar("10")

    def importar(self, bloque, fallar=True):
        salida = StringIO()
        try:
            call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        except Exception:
            if fallar:
                raise
        return salida.getvalue()

    def test_solo_pasan_los_cambios_reales_con_su_fecha(self):
        cot = Registro.objects.get(origen="supabase", content_type__model="cotizacion")
        self.assertEqual((cot.cambios, str(cot.fecha.date()), cot.evento), ({"estado": ["enviada", "aceptada"]}, "2026-10-11", "campo"))
        self.assertEqual(cot.objeto_texto, "38601")
        prod = Registro.objects.get(origen="supabase", content_type__model="producto")
        self.assertEqual(prod.cambios, {"precio_lista": [150.0, 175.5], "notas": [None, "ajustado"]})
        self.assertEqual(Registro.objects.filter(origen="supabase").count(), 2)

    def test_lo_que_no_pasa_se_cuenta_en_el_informe(self):
        self.assertIn("no se importan 1 filas: sin cambios reales", self.salida)
        self.assertIn("no se importan 2 filas: altas e importaciones", self.salida)
        self.assertIn("no se importan 1 filas: sin objeto de ahora (productos)", self.salida)

    def test_el_usuario_se_liga_cuando_ya_hay_cuenta(self):
        self.assertIsNone(Registro.objects.get(origen="supabase", content_type__model="producto").usuario)
        vende = get_user_model().objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("9")
        self.assertEqual(set(Registro.objects.filter(origen="supabase").values_list("usuario", flat=True)), {vende.pk})

    def test_se_puede_repetir_sin_duplicar(self):
        antes = Registro.objects.count()
        self.importar("10")
        self.assertEqual(antes, Registro.objects.count())

    def test_diferencias(self):
        self.assertEqual(diferencias({"a": 1, "b": 2, "updated_at": 1}, {"a": 1, "b": 3, "c": 4, "updated_at": 2}), {"b": [2, 3], "c": [None, 4]})
        self.assertEqual(diferencias(None, {"a": 1}), {"a": [None, 1]})
        self.assertEqual(diferencias({"a": 1}, {"a": 1}), {})
