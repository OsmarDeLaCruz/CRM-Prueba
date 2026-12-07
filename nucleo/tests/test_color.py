"""Color por empresa: los tokens del marco salen del color de la razón social y siempre cumplen AA."""

from django.test import SimpleTestCase
from djangom.color import contraste, mezclar

from nucleo.color import declaraciones, tokens, tokens_riel


class Tokens(SimpleTestCase):
    def test_un_color_que_ya_contrasta_se_queda(self):
        t = tokens("#14505F")
        self.assertEqual(t["--dm-primario"], "#14505f")
        self.assertEqual(t["--dm-primario-tinta"], "#ffffff")
        self.assertEqual(t["--dm-activo-fondo"], mezclar("#14505f", "#ffffff", 0.1))

    def test_contraste_aa_con_cualquier_color(self):
        for color in ("#004156", "#00C6AD", "#14505F", "#9A3412", "#1D4ED8", "#FACC15", "#22C55E", "#FFFFFF", "#000000", "#7DD3FC"):
            with self.subTest(color=color):
                t = tokens(color)
                self.assertGreaterEqual(contraste(t["--dm-primario"], t["--dm-primario-tinta"]), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-primario-oscuro"], t["--dm-primario-tinta"]), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-activo-tinta"], t["--dm-activo-fondo"]), 4.5)

    def test_primario_de_coebsa_se_queda_y_el_verde_de_ifb_se_oscurece(self):
        self.assertEqual(tokens("#004156")["--dm-primario"], "#004156")
        self.assertNotEqual(tokens("#00C6AD")["--dm-primario"], "#00c6ad")

    def test_amarillo_se_oscurece(self):
        self.assertNotEqual(tokens("#FACC15")["--dm-primario"], "#facc15")

    def test_hover_mas_oscuro(self):
        t = tokens("#1D4ED8")
        self.assertGreater(contraste(t["--dm-primario-oscuro"], "#ffffff"), contraste(t["--dm-primario"], "#ffffff"))

    def test_declaraciones(self):
        self.assertTrue(declaraciones("#14505F").startswith("--dm-primario: #14505f; --dm-primario-oscuro: "))
        self.assertEqual(declaraciones(""), "")
        self.assertEqual(declaraciones("#14505F</style>"), "")

    def test_riel_con_marca_cumple_aa(self):
        for color in ("#004156", "#00C6AD", "#14505F", "#9A3412", "#FACC15", "#FFFFFF", "#000000", "#7DD3FC"):
            with self.subTest(color=color):
                t = tokens_riel(color)
                self.assertGreaterEqual(contraste(t["--dm-riel-tinta"], t["--dm-riel-fondo"]), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-riel-activo"], t["--dm-riel-fondo"]), 4.5)
                self.assertGreaterEqual(contraste(t["--co-monograma-fondo"], "#ffffff"), 4.5)
        self.assertIn("--dm-riel-fondo: ", declaraciones("#14505F"))


class ModoOscuro(SimpleTestCase):
    """Tarea 25 del 30 de noviembre: la paleta oscura cumple AA y contempla el color de fondo elegido (no el predeterminado)."""

    def valores(self, marca="#004156", elegido=""):
        from nucleo.color import declaraciones_oscuras

        texto = str(declaraciones_oscuras(marca, elegido))
        return {k: v for k, v in (p.rstrip(";").split(": ", 1) for p in texto.split("; ") if ": " in p)}

    def test_la_marca_se_lee_sobre_la_superficie_oscura_con_cualquier_color(self):
        from nucleo.color import SUPERFICIE_OSCURA, tokens_marca_oscura

        for color in ("#004156", "#00C6AD", "#14505F", "#9A3412", "#1D4ED8", "#FACC15", "#22C55E", "#FFFFFF", "#000000"):
            with self.subTest(color=color):
                t = tokens_marca_oscura(color)
                self.assertGreaterEqual(contraste(t["--dm-primario"], SUPERFICIE_OSCURA), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-primario"], t["--dm-primario-tinta"]), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-primario-oscuro"], t["--dm-primario-tinta"]), 4.5)
                self.assertGreaterEqual(contraste(t["--dm-activo-tinta"], t["--dm-activo-fondo"]), 4.5)

    def test_la_tinta_y_los_avisos_se_leen_sobre_fondo_y_superficie(self):
        from nucleo.color import BASE_OSCURA, fondos_oscuros

        for elegido in ("", "#d9a441", "#3b82c4", "#ffffff", "#000000"):
            fondo, superficie = fondos_oscuros(elegido)
            for token in ("--dm-tinta", "--dm-tenue", "--dm-error-tinta", "--dm-aviso-tinta", "--dm-bien-tinta",
                          "--dm-info-tinta"):
                for sobre in (fondo, superficie):
                    with self.subTest(elegido=elegido, token=token, sobre=sobre):
                        self.assertGreaterEqual(contraste(BASE_OSCURA[token], sobre), 4.5)

    def test_sin_color_elegido_el_fondo_es_neutro_y_ni_la_empresa_ni_todas_lo_tiñen(self):
        from nucleo.color import FONDO_OSCURO, SUPERFICIE_OSCURA

        for marca in ("#004156", "#00C6AD", ""):
            v = self.valores(marca)
            self.assertEqual((v["--dm-fondo"], v["--dm-superficie"]), (FONDO_OSCURO, SUPERFICIE_OSCURA))

    def test_con_color_elegido_el_fondo_se_tiñe_de_el_pero_sigue_siendo_oscuro(self):
        from nucleo.color import FONDO_OSCURO

        neutro = self.valores()["--dm-fondo"]
        for elegido in ("#d9a441", "#3b82c4", "#d9608a"):
            fondo = self.valores(elegido=elegido)["--dm-fondo"]
            self.assertNotEqual(fondo, neutro)
            self.assertNotEqual(fondo, FONDO_OSCURO)
            self.assertLess(contraste(fondo, "#000000"), 3)  # sigue siendo oscuro
        self.assertEqual(self.valores(elegido="no-es-color")["--dm-fondo"], neutro)

    def test_declara_el_esquema_oscuro_para_los_controles_del_navegador(self):
        self.assertIn("color-scheme: dark;", str(__import__("nucleo.color", fromlist=["x"]).declaraciones_oscuras("#004156")))
