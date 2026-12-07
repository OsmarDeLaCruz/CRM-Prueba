"""djangom.graficas.lineas: gráfica de líneas (serie temporal).

T2-09 de la auditoría de CRM (2026-11-08): comedores dibujaba 3 SVG de líneas a mano, hatch-crm su flujo de
efectivo (entradas y salidas, saldo negativo) y cimejal la línea de meta; djangoM no tenía líneas.
"""

import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from itertools import pairwise

from django.test import SimpleTestCase

from djangom import graficas
from djangom.graficas import Serie, escala_eje

NS = "{http://www.w3.org/2000/svg}"
MESES = ["ene", "feb", "mar", "abr", "may", "jun"]
HTML = '<script>alert("x")</script> & Cía'


def raiz(svg) -> ET.Element:
    return ET.fromstring(str(svg))


def textos(svg, clase: str) -> list[str]:
    return [e.text for e in raiz(svg).iter(f"{NS}text") if e.get("class") == clase]


def ticks(svg) -> list[float]:
    return [float(t.replace(",", "")) for t in textos(svg, "eje")]


class LineasTest(SimpleTestCase):
    def test_xml_valido_y_accesible(self):
        svg = graficas.lineas([Serie("Ventas", [3, 5, 8, 2, 9, 4])], MESES, titulo="Por mes")
        nodo = raiz(svg)
        self.assertEqual(nodo.get("role"), "img")
        self.assertEqual(nodo.get("aria-label"), "Por mes: Ventas: ene 3, feb 5, mar 8, abr 2, may 9, jun 4")
        self.assertEqual(len(list(nodo.iter(f"{NS}polyline"))), 1)
        self.assertIn("Ventas, may: 9", [e.text for e in nodo.iter(f"{NS}title")])

    def test_eje_con_escala_eje_del_maximo_visible(self):
        svg = graficas.lineas([("a", [37, 120]), ("b", [5, 80])], ["x", "y"], titulo="Eje")
        paso, intervalos = escala_eje(120)
        self.assertEqual(ticks(svg), [paso * i for i in range(intervalos + 1)])
        con_meta = graficas.lineas([("a", [37, 120])], ["x", "y"], meta=150, titulo="Eje")
        paso, intervalos = escala_eje(150)
        self.assertEqual(ticks(con_meta), [paso * i for i in range(intervalos + 1)])
        self.assertEqual(textos(con_meta, "meta"), ["Meta 150"])

    def test_negativos_bajan_del_cero_de_3_a_6_lineas(self):
        """hatch-crm: el saldo del flujo de efectivo pasa a negativo; el eje baja del 0 con el mismo paso."""
        casos = [(-40, 120), (-1_200_000, 300_000), (-5, 5), (-99, 1), (-3, 0), (-250_000, 2_400_000)]
        for minimo, maximo in casos:
            with self.subTest(minimo=minimo, maximo=maximo):
                eje = ticks(graficas.lineas([("s", [minimo, maximo])], ["a", "b"], titulo="Saldo"))
                self.assertTrue(3 <= len(eje) <= 6, eje)
                self.assertIn(0, eje)
                self.assertLessEqual(eje[0], minimo)
                self.assertGreaterEqual(eje[-1], maximo)
                pasos = {round(b - a, 6) for a, b in pairwise(eje)}
                self.assertEqual(len(pasos), 1, "un solo paso arriba y abajo del 0")
                paso = pasos.pop()
                mantisa = paso / 10 ** (len(str(int(paso))) - 1)
                self.assertIn(mantisa, (1, 2, 2.5, 5), f"paso {paso} fuera de la escalera")

    def test_huecos_cortan_la_linea_y_no_son_cero(self):
        svg = graficas.lineas([Serie("Ventas", [3, None, 8, 9, None, 4])], MESES, titulo="Por mes")
        nodo = raiz(svg)
        self.assertEqual(len(list(nodo.iter(f"{NS}polyline"))), 1, "solo mar-abr forman tramo")
        marcadores = [e for e in nodo.iter() if e.find(f"{NS}title") is not None]
        self.assertEqual(len(marcadores), 4, "ene y jun quedan como puntos sueltos")
        self.assertIn("feb sin dato", nodo.get("aria-label"))
        self.assertNotIn("feb 0", nodo.get("aria-label"))

    def test_varias_series_con_leyenda_y_forma_distinta(self):
        svg = graficas.lineas(
            [Serie("Entradas", [10, 12, 9]), Serie("Salidas", [8, 14, 7]), Serie("Saldo", [2, -2, 2])],
            ["ene", "feb", "mar"],
            titulo="Flujo",
        )
        self.assertEqual(textos(svg, "serie"), ["Entradas", "Salidas", "Saldo"])
        leyendas = [g for g in raiz(svg).iter(f"{NS}g") if g.get("class") == "leyenda"]
        formas = [next(h.tag for h in g if h.tag not in (f"{NS}line", f"{NS}text")) for g in leyendas]
        self.assertEqual(formas, [f"{NS}circle", f"{NS}rect", f"{NS}path"])
        self.assertEqual(len({g.find(f"{NS}line").get("stroke") for g in leyendas}), 3)
        self.assertEqual(sorted(textos(svg, "ultimo")), ["2", "7", "9"])
        una = graficas.lineas([Serie("Ventas", [1, 2])], ["a", "b"], titulo="Sola")
        self.assertEqual(textos(una, "serie"), [], "una sola serie no lleva leyenda")

    def test_meta_punteada(self):
        svg = graficas.lineas([("Ventas", [3, 5])], ["a", "b"], meta=4, texto_meta="Objetivo", titulo="Meta")
        linea = [e for e in raiz(svg).iter(f"{NS}line") if e.get("class") == "meta"]
        self.assertEqual(len(linea), 1)
        self.assertTrue(linea[0].get("stroke-dasharray"))
        self.assertIn("objetivo: 4", raiz(svg).get("aria-label"))

    def test_rotulos_de_la_derecha_no_se_enciman(self):
        svg = graficas.lineas([("a", [10, 100]), ("b", [10, 99]), ("c", [10, 98])], ["x", "y"], meta=97, titulo="T")
        ys = sorted(float(e.get("y")) for e in raiz(svg).iter(f"{NS}text") if e.get("class") in ("ultimo", "meta"))
        self.assertEqual(len(ys), 4)
        for a, b in pairwise(ys):
            self.assertGreaterEqual(b - a, 12.5, ys)

    def test_texto_legible_y_dentro_del_lienzo_en_cada_ancho(self):
        """Mismos lienzos que columnas (familia «anchos»): letra a LETRA_MINIMA o más en el panel más angosto en que
        se muestra, ninguna etiqueta fuera del lienzo y las del eje x sin encimarse."""
        dias = [str(d) for d in range(1, 32)]
        series = [Serie("Entradas", [d * 1000.0 for d in range(31)]), Serie("Salidas", [-d * 700.0 for d in range(31)])]
        for ancho in graficas.LIENZOS_ANCHOS:
            svg = graficas.lineas(series, dias, meta=20_000, titulo="Flujo", ancho=ancho)
            with self.subTest(ancho=ancho):
                tamanos = [float(t) for t in re.findall(r'font-size="([\d.]+)"', svg)]
                panel = graficas.PANEL_MINIMO if ancho == graficas.LIENZO_ANGOSTO else ancho * 0.88
                self.assertGreaterEqual(min(tamanos) * panel / ancho, graficas.LETRA_MINIMA)
                cats = []
                for e in raiz(svg).iter(f"{NS}text"):
                    x, largo = float(e.get("x")), graficas.ancho_texto(e.text, float(e.get("font-size")))
                    izq = {"start": x, "end": x - largo}.get(e.get("text-anchor"), x - largo / 2)
                    self.assertGreaterEqual(izq, -0.5, e.text)
                    self.assertLessEqual(izq + largo, ancho + 0.5, e.text)
                    if e.get("class") == "cat":
                        cats.append((izq, izq + largo))
                for (_, fin), (inicio, _) in pairwise(cats):
                    self.assertLess(fin, inicio, "etiquetas del eje x encimadas")

    def test_adaptable(self):
        variantes = [
            (a, graficas.lineas([("s", [1, 2])], ["a", "b"], titulo="T", ancho=a)) for a in graficas.LIENZOS_ANCHOS
        ]
        self.assertEqual(graficas.adaptable("anchos", variantes).count("<svg"), len(graficas.LIENZOS_ANCHOS))

    def test_vacios_escape_decimal_y_fracciones(self):
        self.assertEqual(graficas.lineas([], MESES, titulo="Nada"), "")
        self.assertEqual(graficas.lineas([("s", [None, None])], ["a", "b"], titulo="Nada"), "")
        self.assertEqual(graficas.lineas([("s", [1])], [], titulo="Nada"), "")
        svg = graficas.lineas([(HTML, [1, 2]), ("b", [2, 1])], [HTML, "b"], titulo=HTML)
        self.assertNotIn("<script>", svg)
        self.assertTrue(raiz(svg).get("aria-label").startswith(HTML))
        self.assertEqual(ticks(graficas.lineas([("s", [0, 0])], ["a", "b"], titulo="Ceros")), [0, 1, 2])
        decimal = graficas.lineas([("s", [Decimal("10.5"), Decimal("-3")])], ["a", "b"], meta=Decimal("8"), titulo="D")
        ET.fromstring(str(decimal))
        fraccion = graficas.lineas([("tasa", [0.12, 0.31])], ["a", "b"], entero=False, titulo="Tasa")
        self.assertLess(ticks(fraccion)[1], 1)
