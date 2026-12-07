"""djangom.candados: `bloquear(qs)` y la regla de no mezclar `select_for_update()` sin `of` con `select_related`.

T3-02 (coebsa 26c54b3, Creativo ad94c75): FOR UPDATE sin `of` sobre un `select_related` de FK nula revienta en
Postgres y en SQLite pasa, así que la suite local no lo ve.
"""

import ast
from pathlib import Path

from django.db import connection
from django.test import TestCase

from djangom.candados import bloquear
from djangom.pagos.models import Pago

SRC = Path(__file__).resolve().parents[1] / "src" / "djangom"


def _cadena(nodo: ast.AST) -> list[ast.Call]:
    """Las llamadas a método encadenadas de una expresión `a.b(...).c(...)`, de afuera hacia adentro."""
    llamadas = []
    while isinstance(nodo, ast.Call | ast.Attribute):
        if isinstance(nodo, ast.Call):
            if isinstance(nodo.func, ast.Attribute):
                llamadas.append(nodo)
            nodo = nodo.func
        else:
            nodo = nodo.value
    return llamadas


def peligrosas(fuente: str) -> list[int]:
    """Renglones con `select_for_update(...)` sin `of=` en la misma cadena que un `select_related(...)`."""
    vistos, malas = set(), []
    for nodo in ast.walk(ast.parse(fuente)):
        if not isinstance(nodo, ast.Call) or id(nodo) in vistos:
            continue
        cadena = _cadena(nodo)
        vistos.update(id(c) for c in cadena)
        metodos = {c.func.attr for c in cadena}
        if "select_related" not in metodos:
            continue
        for llamada in cadena:
            if llamada.func.attr == "select_for_update" and not any(k.arg == "of" for k in llamada.keywords):
                malas.append(llamada.lineno)
    return malas


class ReglaTests(TestCase):
    def test_detector(self):
        self.assertEqual(peligrosas("X.objects.select_for_update().select_related('a').get(pk=1)"), [1])
        self.assertEqual(peligrosas("X.objects.select_related('a').filter(b=1).select_for_update().first()"), [1])
        self.assertEqual(peligrosas("X.objects.select_for_update(of=('self',)).select_related('a').get()"), [])
        self.assertEqual(peligrosas("X.objects.select_for_update().get(pk=1)"), [])
        self.assertEqual(peligrosas("bloquear(X.objects.select_related('a')).get(pk=1)"), [])

    def test_src_sin_select_for_update_sin_of_junto_a_select_related(self):
        """Cada hallazgo se cambia por `bloquear(qs)`: ver djangom.candados."""
        hallazgos = [
            f"{ruta.relative_to(SRC.parent)}:{renglon}"
            for ruta in sorted(SRC.rglob("*.py"))
            for renglon in peligrosas(ruta.read_text(encoding="utf-8"))
        ]
        self.assertEqual(hallazgos, [], "select_for_update() sin of= junto a select_related: usa bloquear(qs)")


class BloquearTests(TestCase):
    def test_pone_of_self_donde_la_base_lo_admite(self):
        qs = bloquear(Pago.objects.select_related("contacto"))
        self.assertTrue(qs.query.select_for_update)
        esperado = ("self",) if connection.features.has_select_for_update_of else ()
        self.assertEqual(qs.query.select_for_update_of, esperado)

    def test_pasa_opciones(self):
        self.assertTrue(bloquear(Pago.objects.all(), skip_locked=True).query.select_for_update_skip_locked)

    def test_fk_nula_en_select_related_no_revienta(self):
        """En Postgres, el FOR UPDATE sin `of` sobre el outer join de `contacto` (nulo) lanzaba NotSupportedError."""
        from django.db import transaction

        with transaction.atomic():
            self.assertIsNone(bloquear(Pago.objects.select_related("contacto")).first())

    def test_tambien_suma_relaciones_al_of(self):
        qs = bloquear(Pago.objects.select_related("contacto"), "contacto")
        esperado = ("self", "contacto") if connection.features.has_select_for_update_of else ()
        self.assertEqual(qs.query.select_for_update_of, esperado)


class SerializanPorLaRelacionadaTests(TestCase):
    """Revisión de concurrencia de T3-02: tres sitios dependían de bloquear la fila relacionada.

    - `contactos.actualizar_direccion` y `actualizar_persona`: `_ordenar_principal` apaga a los hermanos del mismo
      contacto; sin el candado del contacto, dos ediciones con `principal` dejan dos principales o chocan.
    - `canal_correo.ligar_conversacion`: dos conversaciones sin autenticar comparten identidad; sin su candado, dos
      personas ligan la misma dirección a contactos distintos y la respuesta le llega a otro.
    """

    def test_los_tres_sitios_bloquean_tambien_la_relacionada(self):
        import inspect

        from djangom.canal_correo import servicios as correo
        from djangom.contactos import servicios as contactos

        self.assertIn('"identidad"), "identidad")', inspect.getsource(correo.ligar_conversacion))
        self.assertIn('"contacto"), "contacto")', inspect.getsource(contactos.actualizar_direccion))
        self.assertIn('"contacto"), "contacto")', inspect.getsource(contactos.actualizar_persona))
