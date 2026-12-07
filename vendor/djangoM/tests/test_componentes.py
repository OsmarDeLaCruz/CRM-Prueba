"""Contrato del catálogo de componentes (tests/componentes/, docs/componentes/): decisión del usuario del 2026-11-17,
referencia probada de comportamiento que cada CRM copia y viste, nunca interfaz impuesta.

Falla si un componente no tiene su doc, si un doc no tiene componente, si a un doc le falta una sección fija de
docs/componentes/_plantilla.md, o si la página de un componente no responde. Además carga (load_tests) las pruebas en
navegador que cada módulo de tests/componentes/ define, para que corran con la suite sin una lista central.
"""

import re
import unittest
from pathlib import Path

from django.test import TestCase, override_settings

from tests import componentes

DOCS = Path(__file__).resolve().parent.parent / "docs" / "componentes"
NO_SON_COMPONENTE = {"README", "_plantilla"}


def secciones(texto: str) -> list[str]:
    return re.findall(r"^## (.+?)\s*$", texto, re.M)


def load_tests(loader, pruebas, patron):
    for modulo in componentes.modulos().values():
        pruebas.addTests(loader.loadTestsFromModule(modulo))
    return pruebas


@override_settings(ROOT_URLCONF=componentes.URLCONF)
class ContratoTests(TestCase):  # TestCase: la página de un componente con datos consulta la base (vacía)
    def test_hay_componentes_y_plantilla(self):
        self.assertIn("botones", componentes.nombres())
        self.assertGreaterEqual(len(secciones((DOCS / "_plantilla.md").read_text())), 8)

    def test_cada_componente_tiene_su_doc_con_las_secciones_fijas(self):
        fijas = secciones((DOCS / "_plantilla.md").read_text())
        for nombre in componentes.nombres():
            with self.subTest(componente=nombre):
                doc = DOCS / f"{nombre}.md"
                self.assertTrue(doc.exists(), f"falta docs/componentes/{nombre}.md (copiar _plantilla.md)")
                propias = secciones(doc.read_text())
                faltan = [s for s in fijas if s not in propias]
                self.assertEqual(faltan, [], f"docs/componentes/{nombre}.md sin estas secciones")

    def test_cada_doc_tiene_su_componente(self):
        registrados = set(componentes.nombres())
        for doc in DOCS.glob("*.md"):
            if doc.stem in NO_SON_COMPONENTE:
                continue
            with self.subTest(doc=doc.name):
                self.assertIn(doc.stem, registrados, f"{doc.name} sin tests/componentes/{doc.stem}.py")

    def test_cada_modulo_cumple_y_su_pagina_responde(self):
        for nombre, modulo in componentes.modulos().items():
            with self.subTest(componente=nombre):
                self.assertTrue(getattr(modulo, "TITULO", ""), "falta TITULO")
                self.assertTrue(getattr(modulo, "RESUMEN", ""), "falta RESUMEN")
                self.assertTrue(any(str(p.pattern) == "" for p in modulo.urlpatterns), "falta la ruta ''")
                pruebas = [
                    c
                    for c in vars(modulo).values()
                    if isinstance(c, type) and issubclass(c, componentes.Pagina) and c.componente == nombre
                ]
                self.assertTrue(pruebas, f"sin prueba en navegador (una subclase de Pagina con componente={nombre!r})")
                respuesta = self.client.get(componentes.ruta(nombre))
                self.assertEqual(respuesta.status_code, 200)

    def test_el_indice_lista_todos(self):
        html = self.client.get(componentes.PREFIJO).content.decode()
        for nombre in componentes.nombres():
            self.assertIn(f'data-componente="{nombre}"', html)
            self.assertIn(f'href="{componentes.ruta(nombre)}"', html)

    def test_doc_una_oracion_por_linea_y_sin_emojis(self):
        for doc in DOCS.glob("*.md"):
            texto = doc.read_text()
            with self.subTest(doc=doc.name):
                self.assertIsNone(re.search(r"[\U0001F300-\U0001FAFF☀-➿]", texto), "emoji")
                for n, linea in enumerate(texto.splitlines(), 1):
                    if linea.startswith(("|", "#", "```", "    ")):
                        continue
                    self.assertIsNone(re.search(r"[a-záéíóúñ)`]\. [A-ZÁÉÍÓÚÑ¿]", linea), f"línea {n}: dos oraciones")


if __name__ == "__main__":
    unittest.main()
