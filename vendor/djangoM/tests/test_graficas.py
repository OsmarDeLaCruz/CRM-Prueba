"""djangom.graficas: escala modular del eje, gráficas legibles en cada lienzo, accesibles y con el tema neutro.

Portadas de Creativo (crm/tests/test_periodo.py EscalaEjeTest y crm/tests/test_analitica.py ColumnasTest) y de
cimejal (crm/tests/test_tarjetas.py SvgTests y crm/tests/test_e2e_exportes.py FranjaDelSemaforoTests), más las
del tema configurable, el escape de etiquetas y los datos vacíos.
"""

import re
import xml.etree.ElementTree as ET
from itertools import pairwise
from pathlib import Path
from unittest import mock

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, override_settings
from django.utils.safestring import mark_safe

from djangom import graficas
from djangom.graficas import Celda, EstadoSemaforo, Fila, Tema, Tramo, escala_eje
from djangom.graficas import svg as dibujante

NS = "{http://www.w3.org/2000/svg}"
CSS = Path(graficas.__file__).resolve().parent / "static/djangom/graficas/graficas.css"
COLORES_DE_CREATIVO = ("#075788", "#029cbe", "#0e2d66", "#8187ab", "Source Sans")
HTML = '<script>alert("x")</script> & Cía'


def raiz(svg) -> ET.Element:
    return ET.fromstring(str(svg))


def textos(svg, clase: str) -> list[str]:
    return [e.text for e in raiz(svg).iter(f"{NS}text") if e.get("class") == clase]


def pista(svg) -> str:
    """Ancho de la pista gris (el riel) de la primera fila de unas barras."""
    return re.search(rf'<rect x="0" y="[\d.]+" width="([\d.]+)" height="16" rx="8" fill="{Tema().riel}"/>', str(svg))[1]


def contraste(color: str, fondo: str = "#ffffff") -> float:
    """Razón de contraste WCAG 2 entre dos colores #rrggbb."""

    def luminancia(h: str) -> float:
        canales = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in canales)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    claro, oscuro = sorted((luminancia(color), luminancia(fondo)), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def todas(etiqueta: str = "Norte", tema: Tema | None = None) -> dict[str, str]:
    """Una gráfica de cada tipo, con `etiqueta` en su primera categoría."""
    return {
        "columnas": graficas.columnas([(etiqueta, 12), ("Sur", 30)], titulo="Por zona", meta=20, tema=tema),
        "barras": graficas.barras([(etiqueta, 12, "12"), ("Sur", 30, "30")], titulo="Por zona", tema=tema),
        "embudo": graficas.embudo([(etiqueta, 120), ("Sur", 30)], titulo="Por zona", tema=tema),
        "divergente": graficas.divergente(
            [(etiqueta, 7, 3), ("Sur", 2, 5)], titulo="Por zona", series=("altas", "bajas"), tema=tema
        ),
        "apilada": graficas.apilada([(etiqueta, 12), ("Sur", 30)], titulo="Por zona", tema=tema),
        "semaforo": graficas.semaforo(
            [Celda(etiqueta, 3, "cumplida", del_periodo=True), Celda("Sur", 1, "no_cumplida")],
            titulo="Por zona",
            tramos=[Tramo("Meta 3", 0, 1), Tramo("Meta 4", 1, 1, "nueva")],
            tema=tema,
        ),
    }


class EscalaEjeTest(SimpleTestCase):
    def test_entre_3_y_6_lineas_en_escalera_modular(self):
        """Un máximo de 28,365 y uno de 13,273 dibujaban 7 líneas: la del 0 no se contaba."""
        casos = [
            (164_600, 50_000),
            (1_250_000, 250_000),
            (42, 10),
            (7, 2),
            (3_500_000, 1_000_000),
            (28_365, 10_000),
            (13_273, 5_000),
        ]
        for maximo, paso in casos:
            with self.subTest(maximo=maximo):
                obtenido, intervalos = escala_eje(maximo)
                self.assertEqual(obtenido, paso)
                self.assertTrue(3 <= intervalos + 1 <= 6, "líneas dibujadas, contando la del 0")
                self.assertGreaterEqual(obtenido * intervalos, maximo)

    def test_maximos_diminutos_en_modo_entero(self):
        """H169: un máximo de $0.05 dejaba sin pasos el modo entero y la página respondía 500 (IndexError)."""
        for maximo in (0.01, 0.05, 0.09, 0.1, 0.5):
            with self.subTest(maximo=maximo):
                paso, intervalos = escala_eje(maximo)
                self.assertEqual((paso, intervalos), (1, 2), "$0, $1 y $2")

    def test_ningun_maximo_sale_de_3_a_6_lineas(self):
        for maximo in [1, 3, 9, 11, 99, 101, 2_400, 9_999, 10_001, 61_000, 249_999, 3_000_001]:
            with self.subTest(maximo=maximo):
                paso, intervalos = escala_eje(maximo)
                self.assertTrue(3 <= intervalos + 1 <= 6)
                self.assertGreaterEqual(paso * intervalos, maximo)

    def test_sin_maximo_dibuja_el_minimo_de_lineas(self):
        self.assertEqual(escala_eje(0), (1, 2))
        self.assertEqual(escala_eje(-5, lineas_min=2, lineas_max=4), (1, 1))

    def test_modo_no_entero_baja_de_1(self):
        paso, intervalos = escala_eje(0.42, entero=False)
        self.assertEqual(paso, 0.1)
        self.assertTrue(3 <= intervalos + 1 <= 6)


class ColumnasTest(SimpleTestCase):
    def test_por_venir_sin_barra_ni_cero(self):
        svg = graficas.columnas([("1", 10.0), ("2", None)], formato=lambda v: f"${v:,.0f}", titulo="Ventas", ancho=600)
        self.assertIn("2: por venir", svg)
        self.assertNotIn("2: $0", svg)
        self.assertIn('class="por-venir"', svg)
        self.assertEqual(svg.count("<rect"), 2, "la barra del 1 y la franja de lo que falta, sin barra para el 2")

    def test_todo_por_venir_sin_eje_inventado(self):
        """Catálogo, Límites, 2026-11-26: sin un solo dato el eje decía «$0, $1, $2»; ahora es una franja sin eje."""
        meses = [(m, None) for m in ("ene", "feb", "mar")]
        svg = graficas.columnas(meses, formato=lambda v: f"${v:,.0f}", titulo="Ventas", ancho=600)
        self.assertEqual(textos(svg, "eje"), [])
        self.assertEqual(textos(svg, "cat"), ["ene", "feb", "mar"])
        self.assertIn("Por venir", svg)
        self.assertIn("ene: por venir; feb: por venir; mar: por venir", raiz(svg).get("aria-label"))
        self.assertEqual(svg.count('class="por-venir"'), 1)
        self.assertNotIn("<title>", svg)

    def test_con_datos_o_meta_el_eje_no_cambia(self):
        con_cero = graficas.columnas([("a", 0), ("b", None)], titulo="Ventas")
        self.assertEqual(textos(con_cero, "eje"), ["0", "1", "2"])
        con_meta = graficas.columnas([("a", None)], titulo="Ventas", meta=100)
        self.assertGreater(len(textos(con_meta, "eje")), 2)

    def test_centavos_no_truenan(self):
        """H169: con un máximo de centavos la gráfica se dibuja con $0, $1 y $2 en vez de responder 500."""
        svg = graficas.columnas([("a", 0.05), ("b", 0.02)], formato=lambda v: f"${v:,.2f}", titulo="Cobros")
        self.assertEqual(textos(svg, "eje"), ["$0.00", "$1.00", "$2.00"])

    def test_parciales_en_el_segundo_color_y_dichos(self):
        svg = graficas.columnas([("ene", 10), ("feb", 4)], titulo="Ventas", parciales={1: "1 al 9"})
        self.assertIn("feb (1 al 9): 4", raiz(svg).get("aria-label"))
        self.assertIn(f'fill="{Tema().serie[1]}"><title>feb (1 al 9): 4</title>', svg)

    def test_texto_legible_en_cada_lienzo(self):
        """H110 y N30: cada lienzo se muestra desde el ancho de panel que dice graficas.css; ahí su texto no
        baja de 11 px. Los umbrales se leen del CSS, así que un cambio en uno de los dos lados no pasa callado."""
        css = CSS.read_text()
        reglas = re.findall(
            r"@container \(width < (\d+)px\) \{ \.adaptable\.(\w+) > \.l(\d+) \{ display: none; \} \.adaptable\.\2 > \.l(\d+)",
            css,
        )
        desde = {}  # (familia, lienzo) → ancho de panel más angosto en que se ve
        for umbral, familia, oculto, visible in reglas:
            desde[(familia, int(oculto))] = int(umbral)
            desde.setdefault((familia, int(visible)), graficas.PANEL_MINIMO)
        lienzos = {"anchos": graficas.LIENZOS_ANCHOS, "medios": graficas.LIENZOS_MEDIOS}
        for familia, anchos in lienzos.items():
            self.assertEqual(
                sorted(a for f, a in desde if f == familia),
                sorted(anchos),
                f"{familia}: CSS y svg.py dicen otros lienzos",
            )

        dias = [(str(d), float(d * 100)) for d in range(1, 32)]
        pasos = [("Visitas", 120), ("Registros", 80), ("Solicitudes", 30), ("Compras", 28), ("Entregas", 20)]
        filas = [("Cuenta principal", 101567.23, "$101,567.23 · 84%"), ("Otra cuenta", 18781.03, "$18,781.03 · 16%")]
        casos = [
            ("columnas", "anchos", lambda a: graficas.columnas(dias, formato=str, titulo="Ventas", ancho=a)),
            ("embudo", "anchos", lambda a: graficas.embudo(pasos, titulo="Embudo", ancho=a)),
            ("barras", "medios", lambda a: graficas.barras(filas, titulo="Quién paga", ancho=a)),
        ]
        for nombre, familia, dibujar in casos:
            for ancho in lienzos[familia]:
                svg = dibujar(ancho)
                tamanos = [float(t) for t in re.findall(r'font-size="([\d.]+)"', svg)]
                with self.subTest(grafica=nombre, ancho=ancho):
                    self.assertTrue(tamanos)
                    self.assertGreaterEqual(min(tamanos) * desde[(familia, ancho)] / ancho, graficas.LETRA_MINIMA)

    def test_doce_meses_con_cifras_a_1280(self):
        """N30: a 1280 px el panel a todo el ancho mide 926 px. Ahí tiene que verse el lienzo de 1040, el que trae
        las cifras sobre las barras (con el de 600 se perdían y quedaba un tercio del panel en blanco)."""
        umbral = int(
            re.search(
                r"@container \(width < (\d+)px\) \{ \.adaptable\.anchos > \.l1040 \{ display: none;", CSS.read_text()
            )[1]
        )
        self.assertLessEqual(umbral, 926)
        meses = [(f"m{i}", 118_900.0 + i * 1000) for i in range(12)]
        svg = graficas.columnas(meses, formato=lambda v: f"${v / 1000:,.1f} mil", titulo="Ventas", ancho=1040)
        self.assertIn("$129.9 mil</text>", svg)

    def test_pistas_de_paneles_distintos_acaban_en_el_mismo_x(self):
        """F37: con los paneles uno bajo otro, la pista gris acababa en un x distinto en cada uno, según lo que
        midiera su cifra. Con la columna común las dos acaban igual; si esa columna dejara la pista en menos de la
        mitad del lienzo (el de teléfono), cada panel conserva la suya."""
        largo = "64 · 22% con respuesta"
        uno = graficas.barras([("Correo", 64, largo)], titulo="Por medio", ancho=720, columna=largo)
        otro = graficas.barras([("Tipo A", 19, "19 piezas")], titulo="Por tipo", ancho=720, columna=largo)
        self.assertEqual(pista(uno), pista(otro))
        telefono = graficas.barras([("Tipo A", 19, "19 piezas")], titulo="Por tipo", ancho=320, columna=largo)
        self.assertEqual(
            pista(telefono), pista(graficas.barras([("Tipo A", 19, "19 piezas")], titulo="Por tipo", ancho=320))
        )

    def test_barras_con_maximo_llenan_respecto_a_el(self):
        """Con porcentajes, un 33 % se veía lleno porque la barra más alta llenaba el riel (comedores)."""
        relleno = re.compile(r'<rect x="0" y="[^"]+" width="([^"]+)" height="16" rx="8" fill="[^"]+"><title>')
        riel = re.compile(r'<rect x="0" y="[^"]+" width="([^"]+)" height="16" rx="8" fill="[^"]+"/>')
        sin = graficas.barras([("Hot grill", 33, "33 %")], titulo="Cumplimiento", ancho=520)
        con = graficas.barras([("Hot grill", 33, "33 %")], titulo="Cumplimiento", ancho=520, maximo=100)
        self.assertEqual(relleno.findall(sin), riel.findall(sin))
        self.assertAlmostEqual(float(relleno.findall(con)[0]), float(riel.findall(con)[0]) * 0.33, delta=1)
        # El que pasa del máximo llena el riel sin cambiar la escala de los demás.
        filas = [("A", 150, "150"), ("B", 50, "50")]
        excedido = graficas.barras(filas, titulo="Sobre el máximo", ancho=520, maximo=100)
        anchos, total = [float(x) for x in relleno.findall(excedido)], float(riel.findall(excedido)[0])
        self.assertEqual(anchos[0], total)
        self.assertAlmostEqual(anchos[1], total * 0.5, delta=1)
        # Un Decimal de un agregado de Django con valores float, y un máximo inválido que se ignora.
        from decimal import Decimal as D

        decimal = graficas.barras([("A", 33.0, "33 %")], titulo="Decimal", ancho=520, maximo=D("100"))
        self.assertAlmostEqual(float(relleno.findall(decimal)[0]), float(riel.findall(decimal)[0]) * 0.33, delta=1)
        for malo in (0, -5):
            invalido = graficas.barras([("A", 33, "33 %")], titulo="Inválido", ancho=520, maximo=malo)
            self.assertEqual(relleno.findall(invalido), riel.findall(invalido))

    def test_panel_a_todo_el_ancho_con_lienzo_que_lo_llena(self):
        """F50: el panel de barras a todo el ancho (último, en lugar impar) tenía como lienzo mayor el de 720: a 1280
        y 1440 (paneles de 926 y 1086 px) quedaba un dibujo chico con 100-180 px de hueco a cada lado.
        El lienzo que se ve ahí (según graficas.css) llena al menos el 90 % del panel."""
        ocultos = {
            int(lienzo): int(u)
            for u, lienzo in re.findall(
                r"@container \(width < (\d+)px\) \{ \.adaptable\.medios > \.l(\d+) \{ display: none;", CSS.read_text()
            )
        }
        for panel in (926, 1086):
            visible = max(a for a in graficas.LIENZOS_MEDIOS if ocultos.get(a, 0) <= panel)
            with self.subTest(panel=panel):
                self.assertGreaterEqual(min(visible, panel) / panel, 0.9)

    def test_adaptable_trae_una_version_por_lienzo(self):
        html = graficas.adaptable(
            "anchos",
            [(1040, mark_safe("<svg>a</svg>")), (680, mark_safe("<svg>b</svg>")), (320, mark_safe("<svg>c</svg>"))],
        )
        self.assertIn('class="adaptable anchos"', html)
        self.assertIn('<div class="l680"><svg>b</svg></div>', html)
        self.assertEqual(html.count("<svg>"), 3)
        self.assertEqual(graficas.adaptable("anchos", [(1040, graficas.columnas([], titulo="Nada"))]), "")

    def test_css_se_encuentra_como_estatico(self):
        self.assertEqual(Path(finders.find("djangom/graficas/graficas.css")), CSS)


class SvgTest(SimpleTestCase):
    def test_todo_svg_es_xml_valido_y_accesible(self):
        for tipo, svg in todas().items():
            with self.subTest(tipo=tipo):
                nodo = raiz(svg)
                self.assertEqual(nodo.tag, f"{NS}svg")
                self.assertEqual(nodo.get("role"), "img")
                etiqueta = nodo.get("aria-label")
                self.assertTrue(etiqueta.startswith("Por zona: "))
                for categoria in ("Norte", "Sur"):
                    self.assertIn(categoria, etiqueta)
                self.assertIsNotNone(nodo.get("viewBox"))
                # Sin recursos externos: nada de href a otra cosa que una ruta del sitio.
                for hijo in nodo.iter():
                    for attr in ("href", "{http://www.w3.org/1999/xlink}href", "src"):
                        self.assertFalse((hijo.get(attr) or "/").startswith(("http", "data:", "file:")))
        ET.fromstring(str(graficas.glifo("cumplida")))

    def test_todo_eje_usa_escala_eje(self):
        datos = [("a", 37), ("b", 120)]
        ticks = [float(t.replace(",", "")) for t in textos(graficas.columnas(datos, titulo="Eje"), "eje")]
        paso, intervalos = escala_eje(120)
        self.assertEqual(ticks, [paso * i for i in range(intervalos + 1)])
        lados = [("a", 37, 12), ("b", 9, 61)]
        ticks = [float(t.replace(",", "")) for t in textos(graficas.divergente(lados, titulo="Eje"), "eje")]
        paso, intervalos = escala_eje(61, lineas_min=2, lineas_max=4)
        self.assertEqual(ticks, [abs(paso * i) for i in range(-intervalos, intervalos + 1)])
        self.assertGreaterEqual(paso * intervalos, 61)
        # Y el dibujante pasa por escala_eje con el máximo visible, la meta incluida.
        with mock.patch.object(dibujante, "escala_eje", wraps=escala_eje) as espia:
            graficas.columnas(datos, titulo="Eje", meta=150)
        espia.assert_called_once_with(150, entero=True)

    def test_valores_impresos(self):
        svg = graficas.columnas([("jul", 3), ("ago", 0), ("sep", 12)], titulo="Por mes", meta=5)
        self.assertEqual(textos(svg, "valor"), ["3", "12"], "un cero no lleva cifra encima")
        self.assertEqual(textos(svg, "meta"), ["Meta 5"])
        self.assertIn("meta: 5", raiz(svg).get("aria-label"))

    def test_semaforo_con_glifo_por_estado(self):
        estados = ["cumplida", "no_cumplida", "en_curso", "futuro", "sin_meta"]
        celdas = [
            Celda(f"m{i}", i, e, del_periodo=e in ("no_cumplida", "en_curso"), actual=e == "en_curso")
            for i, e in enumerate(estados)
        ]
        nodo = raiz(graficas.semaforo(celdas, titulo="Meta"))
        grupos = [g for g in nodo.iter(f"{NS}g") if (g.get("class") or "").startswith("celda ")]
        self.assertEqual([g.get("class") for g in grupos], [f"celda {e}" for e in estados])
        con_glifo = [bool(list(g.iter(f"{NS}path")) or list(g.iter(f"{NS}circle"))) for g in grupos]
        self.assertEqual(con_glifo, [True, True, True, False, True])
        etiqueta = nodo.get("aria-label")
        for texto in (
            "m0 0, cumplida",
            "m1 1, no cumplida, del periodo",
            "m2 2, en curso, del periodo",
            "m3 sin dato, por venir",
            "m4 4, sin meta",
        ):
            self.assertIn(texto, etiqueta)
        # Toda la fila del periodo: el marco no se dibuja ni se dice.
        anio = graficas.semaforo([Celda(f"m{i}", 1, "cumplida", del_periodo=True) for i in range(12)], titulo="Meta")
        self.assertNotIn(f'stroke="{Tema().tinta}"', anio)
        self.assertNotIn("del periodo", raiz(anio).get("aria-label"))
        self.assertEqual(graficas.glifo("futuro"), "", "un estado sin glifo no dibuja nada")

    def test_estado_desconocido_truena(self):
        with self.assertRaisesMessage(ValueError, "Estado de semáforo desconocido: verde"):
            graficas.semaforo([Celda("m0", 1, "verde")], titulo="Meta")

    def test_riel_con_enlaces_es_un_grupo_con_enlaces(self):
        filas = [Fila("Norte", 5, url="/lista/?zona=norte"), Fila("Sur", 2, url="/lista/?zona=sur"), Fila("Este", 1)]
        nodo = raiz(graficas.barras(filas, titulo="Por zona"))
        self.assertEqual(nodo.get("role"), "group")
        enlaces = list(nodo.iter(f"{NS}a"))
        self.assertEqual([a.get("href") for a in enlaces], ["/lista/?zona=norte", "/lista/?zona=sur"])
        self.assertEqual(enlaces[0].get("aria-label"), "Norte: 5. Ver el detalle")
        self.assertEqual(raiz(graficas.barras([Fila("Este", 1)], titulo="Por zona")).get("role"), "img")

    def test_etiquetas_largas_se_recortan_con_titulo_completo(self):
        largo = "Constancia de situación fiscal y opinión de cumplimiento de obligaciones"
        # Barras: la etiqueta, en negrita, arriba de su riel a todo el lienzo. Divergente: en la banda de su columna
        # (lienzo de 520 menos el eje de 34 y el margen de 8, entre dos columnas).
        for svg, tam, negrita, ancho in (
            (graficas.barras([(largo, 4, "4")], titulo="Servicios", ancho=320), 14, True, 320),
            (
                graficas.divergente([(largo, 4, 1), ("b", 1, 1)], titulo="Servicios"),
                dibujante.TAM_EJE,
                False,
                (520 - 34 - 8) / 2,
            ),
        ):
            with self.subTest(svg=svg[:60]):
                recortada = textos(svg, "cat")[0]
                self.assertTrue(recortada.endswith("…"))
                self.assertLess(graficas.ancho_texto(recortada, tam, negrita), ancho)
                self.assertIn(largo, svg)  # en el <title> y en el aria-label


class FranjaDelSemaforoTest(SimpleTestCase):
    """Hallazgo E2E 39 de cimejal: la etiqueta de un tramo de una celda en la orilla se salía del lienzo, y WeasyPrint
    recorta lo que pasa del borde del SVG."""

    ANCHOS = (340, 355, 368, 414, 428, 452, 500, 520, 570, 936)
    TEXTO = re.compile(
        r'<g class="franja [^"]*" aria-hidden="true">.*?<text x="([\d.]+)" [^>]*text-anchor="(start|middle|end)"[^>]*>([^<]*)</text>'
    )

    def dibujar(self, tramos, ancho: int) -> str:
        meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
        return str(
            graficas.semaforo(
                [Celda(m, 1, "cumplida") for m in meses], titulo="Meta mensual", ancho=ancho, tramos=tramos
            )
        )

    def cajas(self, svg: str) -> list[tuple[str, float, float]]:
        """(etiqueta, izquierda, derecha) de cada etiqueta de la franja, con el ancho que estima el dibujante."""
        cajas = []
        for x, ancla, etiqueta in self.TEXTO.findall(svg):
            x, ancho = float(x), graficas.ancho_texto(etiqueta, 10, negrita=True)
            izquierda = {"start": x, "middle": x - ancho / 2, "end": x - ancho}[ancla]
            cajas.append((etiqueta, izquierda, izquierda + ancho))
        return cajas

    def assertDentroYSinEncimarse(self, tramos):
        for ancho in self.ANCHOS:
            with self.subTest(ancho=ancho, tramos=[t[0] for t in tramos]):
                cajas = self.cajas(self.dibujar(tramos, ancho))
                self.assertEqual([c[0] for c in cajas], [t[0] for t in tramos])
                for etiqueta, izquierda, derecha in cajas:
                    self.assertGreaterEqual(izquierda, 0, etiqueta)
                    self.assertLessEqual(derecha, ancho, etiqueta)
                for (_, _, derecha), (etiqueta, izquierda, _) in pairwise(cajas):
                    self.assertLessEqual(derecha, izquierda, etiqueta)

    def test_el_ultimo_tramo_de_una_celda_no_sale_por_la_derecha(self):
        self.assertDentroYSinEncimarse([("Meta 5", 0, 9, ""), ("Meta 6", 9, 2, "nueva"), ("Sin meta", 11, 1, "sin")])

    def test_dos_tramos_de_una_celda_al_final(self):
        self.assertDentroYSinEncimarse([("Meta 5", 0, 10, ""), ("Meta 6", 10, 1, "nueva"), ("Sin meta", 11, 1, "sin")])

    def test_el_primer_tramo_de_una_celda_no_sale_por_la_izquierda(self):
        self.assertDentroYSinEncimarse([("Sin meta", 0, 1, "sin"), ("Meta 5", 1, 9, ""), ("Meta 6", 10, 2, "nueva")])

    def test_una_etiqueta_que_cabe_va_centrada_en_su_tramo(self):
        """Solo se mueve la que no cabe: «Meta 5» de enero a septiembre sigue al centro de su corchete."""
        svg = self.dibujar([("Meta 5", 0, 9, ""), ("Meta 6", 9, 2, "nueva"), ("Sin meta", 11, 1, "sin")], 500)
        x, ancla, _ = self.TEXTO.findall(svg)[0]
        n, hueco, margen = 12, 6, 1.5
        celda = (500 - 2 * margen - hueco * (n - 1)) / n
        x1, x2 = margen + 1, margen + 8 * (celda + hueco) + celda - 1
        self.assertEqual(ancla, "middle")
        self.assertAlmostEqual(float(x), (x1 + x2) / 2, delta=0.1)


class TemaTest(SimpleTestCase):
    def test_tema_por_defecto_sin_colores_de_un_cliente(self):
        for tipo, svg in todas().items():
            with self.subTest(tipo=tipo):
                for marca in COLORES_DE_CREATIVO:
                    self.assertNotIn(marca.lower(), svg.lower())
                self.assertIn(Tema().serie[0] if tipo != "embudo" else Tema().embudo[0], svg)

    def test_barras_del_tema_neutro_a_3_a_1_sobre_blanco(self):
        """WCAG 1.4.11: un objeto gráfico necesita 3:1 contra lo que lo rodea; el texto chico, 4.5:1."""
        tema = Tema()
        for color in (*tema.serie, *tema.embudo):
            with self.subTest(color=color):
                self.assertGreaterEqual(contraste(color), 3)
        for color in (tema.texto, tema.tinta, *(e.tinta for e in tema.semaforo.values())):
            with self.subTest(color=color):
                self.assertGreaterEqual(contraste(color), 4.5)
        for estado in tema.semaforo.values():
            with self.subTest(estado=estado.etiqueta):
                self.assertGreaterEqual(contraste(estado.tinta, estado.fondo), 4.5)

    @override_settings(DJANGOM={"GRAFICAS_TEMA": Tema(serie=("#123456", "#654321"), fuente="Mi Fuente, sans-serif")})
    def test_tema_de_los_settings(self):
        for tipo, svg in todas().items():
            if tipo == "embudo":
                continue
            with self.subTest(tipo=tipo):
                self.assertIn("#123456", svg)
                self.assertIn('font-family="Mi Fuente, sans-serif"', svg)
                self.assertNotIn(Tema().serie[0], svg)

    @override_settings(
        DJANGOM={
            "GRAFICAS_TEMA": {
                "serie": ["#123456"],
                "embudo": ["#abcdef"],
                "semaforo": {"cumplida": EstadoSemaforo("#eeeeee", "#222222", "check", "Lograda")},
            }
        }
    )
    def test_tema_de_los_settings_como_dict_cambia_solo_lo_que_trae(self):
        tema = graficas.tema_actual()
        self.assertEqual((tema.serie, tema.embudo, tema.rejilla), (("#123456",), ("#abcdef",), Tema().rejilla))
        self.assertEqual(tema.semaforo["cumplida"].etiqueta, "Lograda")
        self.assertEqual(tema.semaforo["no_cumplida"], Tema().semaforo["no_cumplida"], "los demás estados siguen")
        self.assertIn('fill="#abcdef"', graficas.embudo([("a", 3), ("b", 1)], titulo="Embudo"))
        self.assertIn(
            "m0 1, lograda", raiz(graficas.semaforo([Celda("m0", 1, "cumplida")], titulo="Meta")).get("aria-label")
        )

    @override_settings(DJANGOM={"GRAFICAS_TEMA": {"colorz": ["#123456"]}})
    def test_campo_desconocido_en_los_settings_truena(self):
        with self.assertRaisesMessage(TypeError, "colorz"):
            graficas.columnas([("a", 1)], titulo="Errata")

    @override_settings(DJANGOM={"GRAFICAS_TEMA": Tema(serie=("#123456",))})
    def test_el_argumento_gana_a_los_settings(self):
        propio = Tema(serie=("#0a0b0c", "#0d0e0f"), embudo=("#0a0b0c",), riel="#fafafa", tinta="#010203")
        for tipo, svg in todas(tema=propio).items():
            with self.subTest(tipo=tipo):
                self.assertIn("#0a0b0c", svg)
                self.assertNotIn("#123456", svg)
        self.assertIn(
            'stroke="#010203"',
            graficas.glifo(
                "cumplida", tema=Tema(semaforo={"cumplida": EstadoSemaforo("#fff", "#010203", "check", "Sí")})
            ),
        )


class EntradasTest(SimpleTestCase):
    def test_etiquetas_con_html_se_escapan(self):
        for tipo, svg in todas(HTML).items():
            with self.subTest(tipo=tipo):
                nodo = raiz(svg)  # XML válido aunque la etiqueta traiga < > & y comillas
                self.assertNotIn("<script>", svg)
                self.assertIn("&lt;script&gt;", svg)
                self.assertIn(HTML, nodo.get("aria-label"))
        titulo = graficas.columnas([("a", 1)], titulo=HTML)
        self.assertTrue(raiz(titulo).get("aria-label").startswith(HTML))
        enlace = graficas.barras([Fila("a", 1, url='/x/?a=1&b="2"')], titulo="Enlace")
        self.assertEqual(next(raiz(enlace).iter(f"{NS}a")).get("href"), '/x/?a=1&b="2"')

    def test_datos_vacios_no_dibujan_nada(self):
        vacios = {
            "columnas": graficas.columnas([], titulo="Nada"),
            "barras": graficas.barras([], titulo="Nada"),
            "embudo": graficas.embudo([], titulo="Nada"),
            "embudo sin entradas": graficas.embudo([("a", 0), ("b", 0)], titulo="Nada"),
            "divergente": graficas.divergente([], titulo="Nada"),
            "apilada": graficas.apilada([], titulo="Nada"),
            "apilada en ceros": graficas.apilada([("a", 0), ("b", 0)], titulo="Nada"),
            "semaforo": graficas.semaforo([], titulo="Nada"),
        }
        for tipo, svg in vacios.items():
            with self.subTest(tipo=tipo):
                self.assertEqual(svg, "")

    def test_todo_en_cero_dibuja_eje_minimo(self):
        """Ceros no son «sin datos»: el eje se dibuja con 0, 1 y 2 y ninguna cifra encima."""
        self.assertEqual(textos(graficas.columnas([("a", 0), ("b", 0)], titulo="Ceros"), "eje"), ["0", "1", "2"])
        self.assertEqual(textos(graficas.columnas([("a", 0)], titulo="Ceros"), "valor"), [])
        self.assertEqual(textos(graficas.divergente([("a", 0, 0)], titulo="Ceros"), "eje"), ["1", "0", "1"])
        self.assertEqual(len(textos(graficas.barras([("a", 0, "0")], titulo="Ceros"), "valor")), 1)

    def test_tuplas_y_dataclasses_dan_lo_mismo(self):
        self.assertEqual(
            graficas.barras([("a", 3, "3 piezas")], titulo="T"), graficas.barras([Fila("a", 3, "3 piezas")], titulo="T")
        )
        self.assertEqual(
            graficas.apilada([("a", 3), ("b", 1)], titulo="T"),
            graficas.apilada([Fila("a", 3), Fila("b", 1)], titulo="T"),
        )
        self.assertEqual(
            graficas.semaforo([("m0", 1, "cumplida")], titulo="T", tramos=[("Meta", 0, 1)]),
            graficas.semaforo([Celda("m0", 1, "cumplida")], titulo="T", tramos=[Tramo("Meta", 0, 1)]),
        )


class DecimalTest(SimpleTestCase):
    """Revisión del lote 1: Sum y Avg sobre un DecimalField dan Decimal, y las gráficas lo mezclaban con float."""

    def test_cada_grafica_acepta_decimal(self):
        from decimal import Decimal as D

        casos = {
            "columnas": lambda: graficas.columnas([("ene", D("10.5")), ("feb", D("3"))], titulo="x", meta=D("8")),
            "barras": lambda: graficas.barras([("a", D("3"), "3"), ("b", D("1.5"), "1.5")], titulo="x"),
            "embudo": lambda: graficas.embudo([("a", D("20")), ("b", D("5"))], titulo="x"),
            "divergente": lambda: graficas.divergente([("a", D("2"), D("1.5"))], titulo="x"),
            "apilada": lambda: graficas.apilada([("a", D("2")), ("b", D("0.5"))], titulo="x"),
        }
        for nombre, dibujar in casos.items():
            with self.subTest(grafica=nombre):
                ET.fromstring(str(dibujar()))

    def test_embudo_de_decimal_entero_se_lee_como_conteo(self):
        from decimal import Decimal as D

        self.assertIn(">20<", str(graficas.embudo([("a", D("20")), ("b", D("5"))], titulo="x")))

    def test_numero_no_redondea_un_decimal(self):
        from decimal import Decimal as D

        self.assertEqual(graficas.numero(D("12.5")), "12.5")
        self.assertEqual(graficas.numero(D("1234.56")), "1,234.6")
        self.assertEqual(graficas.numero(D("100.00")), "100")
