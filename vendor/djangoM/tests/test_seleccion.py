"""djangom.ui: selección múltiple en listas (seleccion.js, seleccion.css, _barra_seleccion.html y el templatetag
barra_seleccion) y el esqueleto de carga. Origen: el cambio masivo de djangom.hoja (Creativo pidió «edición masiva» a
la semana de usar su CRM), llevado a cualquier lista; la barra y el esqueleto, de la maqueta «premium» (2026-11-01).

En Chromium con Playwright y DJANGOM_NAVEGADOR=1: Mayús+clic elige el rango, Esc limpia, la barra aparece con el conteo y su
<form> manda las casillas; el autoenvío de filtros ocupa [data-dm-resultados] con el esqueleto.
"""

import re
from pathlib import Path

from django.template import Context, Template, TemplateSyntaxError
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

import djangom
from djangom.pruebas.navegador import EnNavegador
from tests import seleccion_urls

UI = Path(djangom.__file__).parent / "ui"
JS = (UI / "static/djangom/ui/seleccion.js").read_text(encoding="utf-8")
CSS = (UI / "static/djangom/ui/seleccion.css").read_text(encoding="utf-8")
MASIVO = (Path(djangom.__file__).parent / "hoja/static/djangom/hoja/masivo.js").read_text(encoding="utf-8")
HOJA_HTML = (Path(djangom.__file__).parent / "hoja/templates/djangom/hoja/hoja.html").read_text(encoding="utf-8")


def pintar(fuente: str, **contexto) -> str:
    return Template("{% load djangom_seleccion %}" + fuente).render(Context(contexto))


class BarraTest(SimpleTestCase):
    def test_tag_pinta_un_form_real_con_los_botones(self):
        html = pintar(
            '{% barra_seleccion "sel-x" accion="/hacer/" etiqueta="Con los elegidos" %}'
            '<button class="dm-btn" formaction="/avisar/">Enviar aviso</button>{% endbarra_seleccion %}'
        )
        self.assertIn('data-dm-barra-seleccion="sel-x"', html)
        self.assertRegex(html, r'<form class="dm-barra-seleccion-caja" id="sel-x" method="post" action="/hacer/"')
        self.assertIn('aria-label="Con los elegidos"', html)
        self.assertIn('<button class="dm-btn" formaction="/avisar/">Enviar aviso</button>', html)
        self.assertIn("data-dm-seleccion-conteo", html)
        self.assertRegex(html, r'data-dm-seleccion-limpiar[^>]*aria-label="Quitar la selección \(Esc\)"')
        self.assertIn("<kbd>Esc</kbd>", html)
        self.assertRegex(html, r'role="status" aria-live="polite" data-dm-seleccion-anuncio')

    def test_el_id_sale_de_una_variable_y_se_escapa(self):
        html = pintar("{% barra_seleccion ident %}{% endbarra_seleccion %}", ident='a"b')
        self.assertIn('id="a&quot;b"', html)
        self.assertNotIn(" action=", html)
        self.assertIn('aria-label="Acciones con la selección"', html)

    def test_lleva_el_csrf_del_contexto(self):
        html = render_to_string(
            "djangom/ui/_barra_seleccion.html", {"formulario": "s", "botones": ""}, request=RequestFactory().get("/")
        )
        self.assertIn('name="csrfmiddlewaretoken"', html)

    def test_errores_de_sintaxis(self):
        for fuente in (
            "{% barra_seleccion %}{% endbarra_seleccion %}",
            '{% barra_seleccion "s" otra=1 %}{% endbarra_seleccion %}',
            '{% barra_seleccion "s" suelto %}{% endbarra_seleccion %}',
        ):
            with self.subTest(fuente=fuente), self.assertRaises(TemplateSyntaxError):
                pintar(fuente)


class CargaTest(SimpleTestCase):
    def test_base_carga_css_y_js_en_su_lugar(self):
        html = Template('{% extends "djangom/base.html" %}').render(Context())
        self.assertLess(html.index("djangom/ui/app.css"), html.index("djangom/ui/seleccion.css"))
        self.assertLess(html.index("djangom/ui/autocompletar.js"), html.index("djangom/ui/seleccion.js"))

    def test_la_hoja_la_carga_antes_de_hoja_js(self):
        """Por si la base del proyecto no la trae: la guarda de carga doble la deja en una sola."""
        self.assertLess(HOJA_HTML.index("djangom/ui/seleccion.js"), HOJA_HTML.index("djangom/hoja/hoja.js"))


@override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
class MuestraTest(SimpleTestCase):
    def test_lista_con_seleccion_barra_y_esqueleto(self):
        html = self.client.get("/muestra/").content.decode()
        self.assertIn('table class="dm-tabla" data-dm-seleccion="m-seleccion"', html)
        casillas = re.findall(r'<input type="checkbox" name="ids" value="[^"]+" form="m-seleccion"', html)
        self.assertEqual(len(casillas), 5)
        self.assertIn('id="m-seleccion" method="post"', html)
        for boton in ("Enviar aviso", "Reasignar", "Exportar"):
            self.assertIn(boton, html)
        self.assertIn("data-dm-resultados", html)
        self.assertIn('class="dm-esqueleto"', html)


class ContratoTest(SimpleTestCase):
    def test_tokens_con_respaldo(self):
        self.assertIn("var(--dm-seleccion, rgb(15 23 42 / .07))", CSS)
        self.assertIn("var(--dm-curva, cubic-bezier(.23, 1, .32, 1))", CSS)

    def test_movimiento_de_la_barra_y_reducido(self):
        self.assertIn("transform: translateY(8px)", CSS)
        self.assertRegex(CSS, r"opacity 180ms")
        self.assertRegex(CSS, r"opacity 120ms")
        reducido = re.findall(r"@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}", CSS, re.S)
        self.assertTrue(any("transform: none" in b for b in reducido))
        self.assertTrue(any("animation: none" in b for b in reducido))

    def test_sin_js_la_barra_queda_en_el_flujo(self):
        """Mejora progresiva: solo con scripting la caja flota y se esconde."""
        flotante = re.search(r"@media \(scripting: enabled\) \{(.*?)\n\}", CSS, re.S).group(1)
        self.assertIn("position: fixed", flotante)
        self.assertNotRegex(CSS.split("@media (scripting: enabled)")[0], r"\.dm-barra-seleccion-caja \{[^}]*hidden")

    def test_la_hoja_usa_la_seleccion_comun(self):
        """masivo.js ya no lleva su propio rango ni su casilla de «todas»: registra su tipo en seleccion.js."""
        self.assertIn("ui.seleccion.registrar(", MASIVO)
        self.assertNotIn("indeterminate", MASIVO)
        self.assertNotIn("shiftKey", MASIVO)
        self.assertIn("indeterminate", JS)

    def test_en_el_telefono_un_solo_renglon(self):
        """coebsa: a 390 px el conteo quedaba arriba y los botones abajo. Conteo corto, botones de ícono, sin partir."""
        telefono = CSS[CSS.index("@media screen and (max-width: 640px)") :]
        self.assertIn(".dm-barra-seleccion-caja { flex-wrap: nowrap;", telefono)
        self.assertIn(".dm-barra-seleccion-corto { display: inline; }", telefono)
        self.assertNotIn("grid-template-areas", telefono[: telefono.index("Esqueleto")])
        self.assertIn('plural(n, "elegida", "elegidas")', JS)
        self.assertIn('corto.setAttribute("aria-hidden", "true")', JS)

    def test_sin_marca(self):
        for texto in (JS.split("*/", 1)[1], CSS):
            for marca in ("fianza", "fina", "creativo crm", "cimejal"):
                self.assertNotIn(marca, texto.lower())


@override_settings(ROOT_URLCONF="tests.seleccion_urls", STATIC_URL="/estaticos/", MEDIA_URL="/media/")
class SeleccionEnNavegadorTests(EnNavegador):
    def test_mayus_clic_barra_envio_y_esqueleto(self):
        seleccion_urls.ESTADO["ids"] = None
        p = self.abrir("/seleccion/")
        casillas = p.locator("tbody input[name=ids]")
        cabeza = p.locator("thead input")
        barra = p.locator("[data-dm-barra-seleccion]")
        caja = barra.locator("form")

        def elegidas():
            return p.evaluate(
                "() => [...document.querySelectorAll('tbody input[name=ids]:checked')].map((c) => c.value)"
            )

        def visibilidad():
            return caja.evaluate("(f) => getComputedStyle(f).visibility")

        self.assertEqual(visibilidad(), "hidden")
        # Mayús+clic: el rango entero, la casilla de «todas» a medias y la fila marcada; la fila enlace no navega.
        casillas.nth(0).click()
        casillas.nth(2).click(modifiers=["Shift"])
        self.assertEqual(elegidas(), ["1", "2", "3"])
        self.assertTrue(cabeza.evaluate("(c) => c.indeterminate"))
        self.assertEqual(p.locator("tbody tr").nth(1).get_attribute("aria-selected"), "true")
        p.wait_for_timeout(100)
        self.assertEqual(p.evaluate("() => location.pathname"), "/seleccion/")
        # Esc limpia y la barra se va.
        p.keyboard.press("Escape")
        self.assertEqual((elegidas(), barra.get_attribute("data-dm-estado")), ([], "oculta"))
        # Clic en la celda y Mayús+clic: dos filas, barra visible con el conteo anunciado y marcada como fija abajo.
        p.locator("tbody tr").nth(1).locator("td.dm-seleccion-marca").click(position={"x": 2, "y": 2})
        casillas.nth(2).click(modifiers=["Shift"])
        self.assertEqual(elegidas(), ["2", "3"])
        self.assertEqual((barra.get_attribute("data-dm-estado"), visibilidad()), ("visible", "visible"))
        conteo = barra.locator("[data-dm-seleccion-conteo]")
        self.assertEqual(conteo.locator(".dm-barra-seleccion-largo").text_content(), "2 seleccionadas")
        self.assertEqual(conteo.locator(".dm-barra-seleccion-corto").text_content(), "2 elegidas")
        anuncio = barra.locator("[data-dm-seleccion-anuncio]")
        p.wait_for_function("(a) => a.textContent === '2 seleccionadas'", arg=anuncio.element_handle())
        self.assertEqual(caja.get_attribute("data-dm-fija"), "abajo")
        # El form de la barra manda las casillas de fuera (form=).
        with p.expect_navigation(url=re.compile(r"enviado=1")):
            p.locator("#reasignar").click()
        self.assertEqual(seleccion_urls.ESTADO["ids"], ["2", "3"])
        # El autoenvío ocupa los resultados con el esqueleto. La página se va enseguida: lo que se ve antes de irse se
        # anota en sessionStorage, que sobrevive a la navegación, y se lee en la página de vuelta.
        p.evaluate("""() => {
          const c = document.querySelector("[data-dm-resultados]");
          new MutationObserver(() => sessionStorage.setItem("prueba:esqueleto", JSON.stringify({
            ocupado: c.getAttribute("aria-busy"), capa: c.querySelectorAll(".dm-esqueleto-capa .dm-esqueleto").length,
          }))).observe(c, { attributes: true, childList: true, subtree: true });
        }""")
        with p.expect_navigation(url=re.compile(r"estado=abierto")):
            p.locator("[data-autosubmit]").select_option("abierto")
        visto = p.evaluate("() => JSON.parse(sessionStorage.getItem('prueba:esqueleto') || '{}')")
        self.assertEqual(visto.get("ocupado"), "true")
        self.assertGreater(visto.get("capa", 0), 0)
