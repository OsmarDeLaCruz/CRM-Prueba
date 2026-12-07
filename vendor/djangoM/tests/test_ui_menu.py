"""djangom.ui.menu y el menú de todo CRM (_riel.html, _barra_superior.html, riel.css): sacado de fina (fianzas/menu.py,
base_interna.html, marca.css, menu.js) y Versa (versa.css). Hallazgo de origen: en fina «Documentos por revisar»
(/portal/revisiones/) cuelga de «Cuentas del portal» (/portal/) y las dos quedaban marcadas; gana la más específica.
"""

import re
from pathlib import Path
from types import SimpleNamespace

from django.template import engines
from django.test import RequestFactory, SimpleTestCase, override_settings

import djangom.ui
from djangom.ui.menu import Entrada, Marca, Seccion, marcar_activa

DIR = Path(djangom.ui.__file__).parent / "static" / "djangom" / "ui"

ENTRADAS = [
    Entrada("Inicio", "/", "home"),
    Entrada("Cuentas del portal", "/portal/", "usuarios"),
    Entrada("Documentos por revisar", "/portal/revisiones/", "tareas", atajo="d"),
    Entrada("Clientes", "/clientes/?orden=nombre", "building", atajo="c"),
]


def activas(ruta):
    return [e.nombre for e in marcar_activa(ENTRADAS, ruta) if e.activa]


def pintar(fuente, usuario=None, **contexto):
    request = RequestFactory().get("/")
    if usuario is not None:
        request.user = usuario
    return engines["django"].from_string(fuente).render(contexto, request)


USUARIO = SimpleNamespace(pk=3, is_authenticated=True, get_full_name=lambda: "Ana Ruiz", get_username=lambda: "ana")
RIEL = '{% include "djangom/ui/_riel.html" with menu=menu marca=marca rol=rol salir=salir %}'
RIEL_NUEVO = '{% include "djangom/ui/_riel.html" with menu=menu marca=marca pie=pie usuario=usuario_riel %}'


class MarcarActivaTests(SimpleTestCase):
    def test_gana_la_mas_especifica(self):
        """fina: en /portal/revisiones/ solo «Documentos por revisar», no también «Cuentas del portal»."""
        self.assertEqual(activas("/portal/revisiones/"), ["Documentos por revisar"])
        self.assertEqual(activas("/portal/revisiones/7/"), ["Documentos por revisar"])
        self.assertEqual(activas("/portal/cuentas/3/"), ["Cuentas del portal"])

    def test_inicio_solo_en_la_raiz(self):
        self.assertEqual(activas("/"), ["Inicio"])
        self.assertEqual(activas("/otra/"), [])

    def test_no_confunde_prefijos_ni_cuenta_el_query_string(self):
        self.assertEqual(activas("/clientes/5/"), ["Clientes"])
        self.assertEqual(activas("/clientes-viejos/"), [])

    def test_recorre_las_secciones(self):
        """coebsa: con Seccion la activa se busca adentro y la forma de la lista se conserva."""
        menu = [Entrada("Inicio", "/", "home"), Seccion("Comercial", [Entrada("Clientes", "/clientes/", "building")])]
        marcado = marcar_activa(menu, "/clientes/4/")
        self.assertFalse(marcado[0].activa)
        self.assertEqual(marcado[1].titulo, "Comercial")
        self.assertTrue(marcado[1].entradas[0].activa)

    def test_reemplaza_una_activa_previa_y_no_muta(self):
        marcadas = marcar_activa([Entrada("A", "/a/", "home", activa=True), Entrada("B", "/b/", "home")], "/b/")
        self.assertEqual([e.activa for e in marcadas], [False, True])
        self.assertTrue(ENTRADAS[0].activa is False)


class RielTests(SimpleTestCase):
    def setUp(self):
        self.menu = marcar_activa(ENTRADAS, "/portal/revisiones/")
        self.marca = Marca("AC", "Acme Comercial", "y Asociados", href="/inicio/")

    def test_atributos_para_la_paleta(self):
        html = pintar(RIEL, menu=self.menu)
        enlaces = re.findall(r"<a href=[^>]*>", html)
        self.assertEqual(len(enlaces), len(ENTRADAS))
        self.assertTrue(all("data-dm-ir=" in a for a in enlaces))
        self.assertIn('href="/portal/revisiones/" data-dm-ir="Documentos por revisar" data-dm-atajo="d"', html)
        self.assertIn('href="/clientes/?orden=nombre" data-dm-ir="Clientes" data-dm-atajo="c"', html)
        self.assertNotIn('data-dm-ir="Inicio" data-dm-atajo', html)

    def test_activa_con_aria_current_e_iconos(self):
        html = pintar(RIEL, menu=self.menu)
        self.assertEqual(html.count('aria-current="page"'), 1)
        self.assertRegex(html, r'data-dm-ir="Documentos por revisar"[^>]*aria-current="page"')
        self.assertEqual(html.count('class="dm-riel-ico"'), len(ENTRADAS))

    def test_sin_usuario_ni_menu_ni_marca(self):
        """Sin sesión no hay bloque de usuario; sin menú ni marca igual pinta la barra y el botón."""
        html = pintar(RIEL)
        self.assertIn("data-dm-riel", html)
        self.assertIn("data-dm-riel-boton", html)
        self.assertNotIn("dm-riel-usuario", html)
        self.assertNotIn("<ul>", html)
        self.assertNotIn("dm-riel-marca", html)

    def test_marca(self):
        html = pintar(RIEL, marca=self.marca)
        self.assertIn('href="/inicio/" aria-label="Acme Comercial y Asociados: ir al inicio"', html)
        self.assertIn('<span class="dm-riel-monograma" aria-hidden="true">AC</span>', html)
        self.assertIn("Acme Comercial <span>y Asociados</span>", html)

    def test_usuario_con_rol_y_salir_por_post(self):
        html = pintar(RIEL, usuario=USUARIO, rol="Dirección", salir="/cuenta/salir/")
        self.assertIn("<span>Ana Ruiz</span>", html)
        self.assertIn("<small>Dirección</small>", html)
        self.assertIn('<form method="post" action="/cuenta/salir/">', html)

    def test_sin_url_de_salida_no_hay_boton(self):
        """El include no rompe si el proyecto no tiene la URL «logout»: no pinta el botón."""
        html = pintar(RIEL, usuario=USUARIO)
        self.assertIn("<span>Ana Ruiz</span>", html)
        self.assertNotIn("dm-riel-salir", html)

    @override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
    def test_salir_por_defecto_a_logout(self):
        html = pintar(RIEL, usuario=USUARIO)
        self.assertIn('<form method="post" action="/salir/">', html)

    def test_escapa_los_textos(self):
        html = pintar(RIEL, menu=[Entrada("<b>x</b>", "/x/", "home", atajo='"y')], marca=Marca("<i>", "<s>"))
        self.assertNotIn("<b>x", html)
        self.assertNotIn("<i>", html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)


class RielSeccionesPieTests(SimpleTestCase):
    """Hallazgo de coebsa (21 entradas en 6 áreas): secciones, pie anclado, sin bloque de usuario y logo en la marca."""

    MENU = [
        Entrada("Inicio", "/", "home", atajo="i"),
        Seccion(
            "Comercial", [Entrada("Clientes", "/clientes/", "building", atajo="c"), Entrada("Pedidos", "/p/", "list")]
        ),
        Seccion("Almacén", [Entrada("Existencias", "/e/", "archive")]),
    ]
    PIE = [Entrada("Configuración", "/ajustes/", "config", atajo="a")]

    def test_secciones_con_rotulo_y_lista_etiquetada(self):
        html = pintar(RIEL_NUEVO, menu=marcar_activa(self.MENU, "/e/"))
        self.assertEqual(html.count('class="dm-riel-seccion"'), 2)
        self.assertIn('<span class="dm-riel-seccion-titulo" id="dm-riel-seccion-2">Comercial</span>', html)
        self.assertIn('<ul aria-labelledby="dm-riel-seccion-3">', html)
        self.assertRegex(html, r'data-dm-ir="Existencias"[^>]*aria-current="page"')
        self.assertIn('data-dm-ir="Clientes" data-dm-atajo="c"', html)
        self.assertEqual(len(re.findall(r"<a href=", html)), 4)
        self.assertNotRegex(html, r"dm-riel-seccion-titulo[^>]*tabindex", "las secciones no roban Tab")

    def test_pie_fuera_de_la_lista(self):
        html = pintar(RIEL_NUEVO, menu=self.MENU, pie=marcar_activa(self.PIE, "/ajustes/"))
        pie = html.index('<ul class="dm-riel-pie">')
        self.assertGreater(pie, html.index('data-dm-ir="Existencias"'))
        self.assertGreater(html.index('data-dm-ir="Configuración" data-dm-atajo="a"'), pie)
        self.assertRegex(html, r'data-dm-ir="Configuración"[^>]*aria-current="page"')
        self.assertNotIn("dm-riel-pie", pintar(RIEL_NUEVO, menu=self.MENU))

    def test_usuario_false_omite_el_bloque(self):
        self.assertNotIn("dm-riel-usuario", pintar(RIEL_NUEVO, usuario=USUARIO, usuario_riel=False))
        self.assertIn("dm-riel-usuario", pintar(RIEL_NUEVO, usuario=USUARIO))
        self.assertIn("dm-riel-usuario", pintar(RIEL_NUEVO, usuario=USUARIO, usuario_riel="ana"))

    def test_marca_con_imagen(self):
        marca = Marca("AC", "Acme <Comercial>", imagen="/static/logo.svg")
        html = pintar(RIEL_NUEVO, marca=marca)
        self.assertIn('<img class="dm-riel-marca-imagen" src="/static/logo.svg" alt="Acme &lt;Comercial&gt;">', html)
        self.assertNotIn("dm-riel-monograma", html)

    def test_sin_parametros_nuevos_igual_que_antes(self):
        """fina y los demás: menú plano, monograma y usuario como siempre, sin secciones ni pie."""
        html = pintar(RIEL, menu=marcar_activa(ENTRADAS, "/"), marca=Marca("AC", "Acme"), usuario=USUARIO)
        self.assertNotIn("dm-riel-seccion", html)
        self.assertNotIn("dm-riel-pie", html)
        self.assertNotIn("<img", html)
        self.assertEqual(html.count("<ul>"), 1)
        self.assertEqual(html.count("<li><a href="), len(ENTRADAS))
        self.assertIn('<span class="dm-riel-monograma" aria-hidden="true">AC</span>', html)
        self.assertIn("dm-riel-usuario", html)

    def test_css_lista_desplazable_y_compacta(self):
        css = (DIR / "riel.css").read_text(encoding="utf-8")
        self.assertIn(".dm-riel:has(.dm-riel-seccion) li a { height: 32px; }", css)
        self.assertIn("overflow: hidden auto", css)
        # Movimiento reducido: sin animar el recorte pero con su pausa (tests/componentes/riel.py lo prueba en Chromium).
        self.assertIn(".dm-riel { transition-duration: 0s; }", css)


class BarraSuperiorTests(SimpleTestCase):
    MIGAS = [("Clientes", "/clientes/"), ("Sección", None), ("Ana Ruiz", "/clientes/3/")]

    def test_migas_con_la_ultima_actual(self):
        html = pintar('{% include "djangom/ui/_barra_superior.html" with migas=migas %}', migas=self.MIGAS)
        self.assertIn('<li><a href="/clientes/">Clientes</a></li>', html)
        self.assertIn("<li><span>Sección</span></li>", html)
        self.assertIn('<li><span aria-current="page">Ana Ruiz</span></li>', html)
        self.assertNotIn('href="/clientes/3/"', html)
        self.assertNotIn("dm-barra-extremo", html)

    def test_tag_con_bloque_a_la_derecha_escapado(self):
        fuente = "{% load djangom_menu %}{% barra_superior migas %}<button>{{ texto }}</button>{% endbarra_superior %}"
        html = pintar(fuente, migas=self.MIGAS, texto="<x>")
        self.assertIn('<div class="dm-barra-extremo"><button>&lt;x&gt;</button></div>', html)
        self.assertIn('aria-current="page">Ana Ruiz', html)

    def test_tag_sin_migas(self):
        html = pintar("{% load djangom_menu %}{% barra_superior %}<b>ok</b>{% endbarra_superior %}")
        self.assertIn('<header class="dm-barra-superior">', html)
        self.assertNotIn("dm-migas", html)
        self.assertIn("<b>ok</b>", html)


@override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
class MuestraRielTests(SimpleTestCase):
    def test_muestra_con_riel_y_barra(self):
        html = self.client.get("/muestra/riel/").content.decode()
        self.assertIn('class="dm-riel" data-dm-riel', html)
        self.assertIn('class="dm-barra-superior"', html)
        self.assertLess(html.index("data-dm-riel"), html.index('class="dm-pagina"'))
        self.assertRegex(html, r'data-dm-ir="Contactos"[^>]*aria-current="page"')
        self.assertIn("Ana Ruiz Salgado", html)

    def test_muestra_con_secciones_pie_y_logo(self):
        html = self.client.get("/muestra/riel/").content.decode()
        self.assertEqual(html.count('class="dm-riel-seccion"'), 6)
        self.assertEqual(html.count("data-dm-ir="), 21)
        self.assertIn('<ul class="dm-riel-pie">', html)
        self.assertIn('class="dm-riel-marca-imagen"', html)
        plano = self.client.get("/muestra/riel/?plano=1").content.decode()
        self.assertNotIn("dm-riel-seccion", plano)
        self.assertIn("dm-riel-monograma", plano)

    def test_muestra_sin_usuario(self):
        html = self.client.get("/muestra/riel/?anonimo=1").content.decode()
        self.assertNotIn("dm-riel-usuario", html)


class CargaTests(SimpleTestCase):
    def test_base_carga_riel_css_y_js(self):
        html = pintar('{% extends "djangom/base.html" %}')
        self.assertLess(html.index("djangom/ui/app.css"), html.index("djangom/ui/riel.css"))
        self.assertLess(html.index("djangom/ui/autocompletar.js"), html.index("djangom/ui/riel.js"))
        self.assertNotIn("data-dm-riel", html, "el riel lo incluye el proyecto, no la base")

    def test_css_sin_marca_con_tokens_y_movimiento_reducido(self):
        css = (DIR / "riel.css").read_text(encoding="utf-8")
        for token in ("--dm-riel-fondo", "--dm-riel-tinta", "--dm-riel-activo"):
            self.assertIn(f"{token}:", css)
        self.assertIn(":where(:root)", css)
        self.assertIn("clip-path", css)
        self.assertIn(":has(:focus-visible)", css)
        self.assertNotIn(":focus-within", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
        self.assertIn("prefers-reduced-motion: reduce", css)
        self.assertIn("scripting: enabled", css)
        codigo = re.sub(r"/\*.*?\*/", "", css, flags=re.S).lower()
        for marca in ("1b365d", "13243d", "fangie", "fm-", "vs-"):
            self.assertNotIn(marca, codigo)

    def test_sin_script_en_linea(self):
        """CSP estricta: ni la base ni el riel ponen <script> sin src."""
        html = pintar('{% extends "djangom/base.html" %}{% block navegacion %}' + RIEL + "{% endblock %}")
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html), [])
