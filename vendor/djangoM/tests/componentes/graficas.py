"""Catálogo: gráficas SVG de djangom.graficas (columnas, líneas y barras con escala modular), con su página y su prueba
en Chromium. La plantilla, en tests/templates/componentes/graficas.html; la documentación, en docs/componentes/graficas.md.
tests/test_graficas.py y test_graficas_lineas.py siguen cubriendo el SVG sin navegador.
"""

import os
import re

from django.shortcuts import render
from django.urls import path

from djangom import graficas
from djangom.formato import dinero, dinero_compacto
from djangom.ui import peor_caso
from tests.componentes import Pagina

TITULO = "Gráficas SVG"
RESUMEN = "Columnas, líneas y barras del servidor con escala modular del eje, sin JS e iguales en pantalla y en PDF."

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MILES = [48_500, 62_000, 39_800, 71_250, 80_000, 66_400, 92_300, 88_000, 74_900, 101_200, 35_000, None]
MILLONES = [1_250_000, 2_480_000, 3_900_000, 2_100_000, 4_750_000, 3_300_000, 5_120_000, 4_060_000]
VALORES_LARGOS = [float(peor_caso.CIFRA), 412_000_000, 98_500_000, 7_250_000]


def _adaptable(familia, lienzos, hacer):
    return graficas.adaptable(familia, [(a, hacer(a)) for a in lienzos])


def pagina(request):
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "miles": _adaptable("anchos", graficas.LIENZOS_ANCHOS, lambda a: graficas.columnas(
            list(zip(MESES, MILES, strict=True)), dinero_compacto, titulo="Ventas por mes", ancho=a,
            parciales={10: "del 1 al 17"}, meta=90_000)),
        "millones": _adaptable("anchos", graficas.LIENZOS_ANCHOS, lambda a: graficas.columnas(
            list(zip(MESES[:8], MILLONES, strict=True)), dinero_compacto, titulo="Cobranza por mes", ancho=a)),
        "una_serie": _adaptable("anchos", graficas.LIENZOS_ANCHOS, lambda a: graficas.lineas(
            [graficas.Serie("Pedidos", [12, 18, None, 25, 31, 22])], MESES[:6], titulo="Pedidos por mes", ancho=a)),
        "barras": _adaptable("medios", graficas.LIENZOS_MEDIOS, lambda a: graficas.barras(
            [graficas.Fila(n, v, dinero(v)) for n, v in zip(
                [peor_caso.RAZON_SOCIAL, peor_caso.NOMBRE, "Constructora Álamo", "Ferretería del Centro"],
                VALORES_LARGOS, strict=True)], titulo="Saldo por cliente", ancho=a)),
        "por_venir": _adaptable("anchos", graficas.LIENZOS_ANCHOS, lambda a: graficas.columnas(
            [(m, None) for m in MESES], dinero_compacto, titulo="Ventas del año", ancho=a)),
        "vacia": graficas.columnas([], titulo="Ventas"),
    }  # fmt: skip
    return render(request, "componentes/graficas.html", contexto)


urlpatterns = [path("", pagina, name="graficas")]

# Del lienzo visible de un contenedor: cuántos hay a la vista, sus números del eje y si cabe en su panel.
VISIBLE = """(sel) => { const c = document.querySelector(sel);
  const vis = [...c.querySelectorAll('svg')].filter((s) => s.getClientRects().length);
  const s = vis[0];
  return {visibles: vis.length, eje: [...s.querySelectorAll('text.eje')].map((t) => t.textContent),
          lienzo: s.viewBox.baseVal.width, ancho: s.getBoundingClientRect().width, panel: c.getBoundingClientRect().width,
          etiqueta: s.getAttribute('aria-label'), rol: s.getAttribute('role')}; }"""
ESCALERA = {1, 2.5, 5}


def a_numero(texto: str) -> float:
    """«$2.5 M» → 2_500_000; «$500 mil» → 500_000; «$0» → 0."""
    cifra = float(re.sub(r"[^\d.]", "", texto) or 0)
    return cifra * (1_000_000 if " M" in texto else 1_000 if "mil" in texto else 1)


class GraficasTests(Pagina):
    """Sin JS: escala modular a la vista, un solo lienzo por panel a 320/390/1200, accesibilidad, caso largo, vacío y
    capturas."""

    componente = "graficas"

    def escalera(self, eje):
        valores = [a_numero(t) for t in eje]
        pasos = {round(b - a, 6) for a, b in zip(valores, valores[1:], strict=False)}
        self.assertEqual(len(pasos), 1, eje)
        paso = pasos.pop()
        mantisa = paso / 10 ** len(str(int(paso))[1:])
        self.assertIn(mantisa, ESCALERA, (eje, paso))
        self.assertTrue(3 <= len(valores) <= 6, eje)
        self.assertEqual(valores[0], 0)
        return paso

    def test_escala_modular_en_miles_y_millones(self):
        p = self.abrir_pagina()
        miles = p.evaluate(VISIBLE, "[data-caso=miles]")
        self.assertEqual(self.escalera(miles["eje"]), 25_000)
        millones = p.evaluate(VISIBLE, "[data-caso=millones]")
        self.assertEqual(self.escalera(millones["eje"]), 2_500_000)  # máximo 5.12 M: 0, 2.5, 5 y 7.5 M
        self.assertTrue(all(t.endswith(" M") or t == "$0" for t in millones["eje"]), millones["eje"])

    def test_un_lienzo_por_panel_y_sin_desborde(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            for caso in ("miles", "millones", "una-serie", "barras", "por-venir"):
                v = p.evaluate(VISIBLE, f"[data-caso={caso}]")
                self.assertEqual(v["visibles"], 1, (ancho, caso))
                self.assertLessEqual(v["ancho"], v["panel"] + 0.5, (ancho, caso, v))
                # Encoge a lo más a 0.88 del lienzo en el panel más ancho que lo muestra: la letra sigue legible.
                self.assertGreaterEqual(v["ancho"] / v["lienzo"], 0.8 if v["lienzo"] > 320 else 0.75, (ancho, caso, v))
            self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0, ancho)

    def test_accesible_con_todos_los_valores(self):
        p = self.abrir_pagina()
        v = p.evaluate(VISIBLE, "[data-caso=miles]")
        self.assertEqual(v["rol"], "img")
        self.assertIn("Ventas por mes", v["etiqueta"])
        self.assertIn("dic: por venir", v["etiqueta"])
        self.assertIn("nov (del 1 al 17)", v["etiqueta"])
        una = p.evaluate(VISIBLE, "[data-caso=una-serie]")
        self.assertIn("sin dato", una["etiqueta"])

    def test_sin_datos_y_por_venir(self):
        p = self.abrir_pagina()
        self.assertEqual(p.locator("[data-caso=vacio] svg").count(), 0)
        self.assertEqual(p.inner_text("[data-caso=vacio] .dm-vacio h3"), "Sin ventas en el periodo")
        v = p.evaluate(VISIBLE, "[data-caso=por-venir]")
        self.assertEqual(v["eje"], [], "sin un solo dato no se inventa un eje")
        self.assertIn("Por venir", p.text_content("[data-caso=por-venir] svg:visible"))
        self.assertGreaterEqual(p.locator("[data-caso=por-venir] svg:visible text.cat").count(), 3)
        self.assertEqual(p.locator("[data-caso=por-venir] svg:visible rect.por-venir").count(), 1)

    def test_caso_largo_barras(self):
        """El ancho de los rótulos es una estimación: con Verdana (medida: hasta 1.2 veces lo estimado, como DejaVu Sans
        en un Linux sin Inter) los rótulos recortados tampoco se salen del lienzo (el CI de Linux falló en 320 px)."""
        for ancho, fuente in [(320, None), (1200, None), (320, "Verdana"), (1200, "Verdana")]:
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            if fuente:
                p.add_style_tag(content=f"svg text {{ font-family: {fuente} !important; }}")
            v = p.evaluate(VISIBLE, "[data-caso=barras]")
            self.assertIn(dinero(peor_caso.CIFRA), v["etiqueta"])
            # Ningún texto del SVG se sale de su lienzo.
            fuera = p.locator("[data-caso=barras] svg:visible").evaluate(
                """(s) => { const r = s.getBoundingClientRect();
                return [...s.querySelectorAll('text')].filter((t) => { const b = t.getBoundingClientRect();
                  return b.width && (b.left < r.left - 1 || b.right > r.right + 1); }).map((t) => t.textContent); }"""
            )
            self.assertEqual(fuera, [], (ancho, fuente))

    def test_sin_movimiento(self):
        p = self.abrir_pagina()
        self.assertEqual(p.locator("[data-caso=miles] svg:visible rect").first.evaluate(
            "(r) => getComputedStyle(r).transitionDuration + ' ' + getComputedStyle(r).animationName"), "0s none")  # fmt: skip

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas(alto=1400)), 3)
