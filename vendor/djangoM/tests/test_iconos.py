"""djangom.iconos: la etiqueta {% icon %} y el diccionario de íconos (unión de los de Creativo y cimejal)."""

import re

from django.template import Context, Template, TemplateSyntaxError
from django.test import SimpleTestCase, override_settings

from djangom.iconos.svg import ICONOS, iconos


def pintar(plantilla: str, **contexto) -> str:
    return Template("{% load djangom_iconos %}" + plantilla).render(Context(contexto))


class DiccionarioTest(SimpleTestCase):
    def test_union_de_los_dos_origenes(self):
        """cimejal (contraseña visible) usa eye y eye-off; Creativo agregó archive."""
        for nombre in ("eye", "eye-off", "archive", "building", "whatsapp", "phone", "more"):
            self.assertIn(nombre, ICONOS)

    def test_nombres_neutros(self):
        """Por lo que dibujan, no por la pantalla de un cliente."""
        for viejo in ("afiliados", "prospectos", "tramites"):
            self.assertNotIn(viejo, ICONOS)
        for nuevo in ("usuarios", "embudo", "documento"):
            self.assertIn(nuevo, ICONOS)

    def test_cada_icono_es_svg_de_trazo_sin_svg_propio(self):
        for nombre, cuerpo in ICONOS.items():
            with self.subTest(nombre=nombre):
                self.assertRegex(nombre, r"^[a-z][a-z-]*$")
                self.assertTrue(cuerpo.startswith("<") and cuerpo.endswith("/>"))
                self.assertNotIn("<svg", cuerpo)
                self.assertNotIn("<script", cuerpo)

    @override_settings(DJANGOM={"ICONOS_EXTRA": {"propio": '<circle cx="12" cy="12" r="1"/>', "x": "<path/>"}})
    def test_el_proyecto_agrega_y_reemplaza(self):
        self.assertEqual(iconos()["propio"], '<circle cx="12" cy="12" r="1"/>')
        self.assertEqual(iconos()["x"], "<path/>")
        self.assertNotEqual(ICONOS["x"], "<path/>")  # el diccionario de aquí no cambia


class EtiquetaTest(SimpleTestCase):
    def test_svg_oculto_para_lectores_de_pantalla(self):
        """cimejal: los íconos no se leen; el nombre accesible es el aria-label del botón."""
        html = pintar('{% icon "check" %}')
        self.assertTrue(html.startswith('<svg viewBox="0 0 24 24"'))
        self.assertIn('aria-hidden="true"', html)
        self.assertIn('focusable="false"', html)
        self.assertIn('stroke="currentColor"', html)
        self.assertIn(ICONOS["check"], html)
        self.assertNotIn("class=", html)
        self.assertNotIn(' width="', html)

    def test_clase_posicional_como_en_creativo(self):
        self.assertIn('class="ico sm"', pintar('{% icon "check" "ico sm" %}'))

    def test_clase_tamano_y_estilo_por_nombre(self):
        html = pintar('{% icon "alert" clase="ico" tamano=16 estilo="color:var(--ok)" %}')
        self.assertIn('class="ico"', html)
        self.assertIn('width="16" height="16"', html)
        self.assertIn('style="color:var(--ok)"', html)

    def test_atributos_escapados(self):
        html = pintar('{% icon "check" clase=c estilo=e %}', c='"><script>', e='a"b')
        self.assertNotIn("<script>", html)
        self.assertIn('class="&quot;&gt;&lt;script&gt;"', html)
        self.assertIn('style="a&quot;b"', html)

    def test_nombre_desde_variable(self):
        self.assertIn(ICONOS["phone"], pintar("{% icon canal %}", canal="phone"))

    @override_settings(DJANGOM={"ICONOS_CLASE": "ico"})
    def test_clase_por_defecto_del_proyecto(self):
        self.assertIn('class="ico"', pintar('{% icon "check" %}'))
        self.assertNotIn("class=", pintar('{% icon "check" "" %}'))  # vacía a propósito: sin clase

    @override_settings(DJANGOM={"ICONOS_EXTRA": {"sello": '<circle cx="12" cy="12" r="5"/>'}})
    def test_icono_del_proyecto(self):
        self.assertIn('<circle cx="12" cy="12" r="5"/>', pintar('{% icon "sello" %}'))

    @override_settings(DEBUG=False)
    def test_desconocido_en_produccion_no_pinta_nada(self):
        """Creativo y cimejal pintaban «more» en su lugar: un ícono equivocado que nadie notaba."""
        self.assertEqual(pintar('antes{% icon "no-existe" %}despues'), "antesdespues")

    @override_settings(DEBUG=True)
    def test_desconocido_en_debug_es_error_claro(self):
        with self.assertRaisesMessage(TemplateSyntaxError, 'Ícono desconocido: "no-existe"'):
            pintar('{% icon "no-existe" %}')

    def test_un_solo_svg_bien_cerrado(self):
        html = pintar('{% icon "config" %}')
        self.assertEqual(len(re.findall("<svg", html)), 1)
        self.assertTrue(html.endswith("</svg>"))
