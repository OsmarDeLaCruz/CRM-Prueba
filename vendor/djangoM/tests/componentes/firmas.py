"""Catálogo: pad de firma (djangom.firmas, `CampoFirma` y firma.js), con su página y su prueba en Chromium.

La página no usa la base: un formulario con `CampoFirma` que se envía a `enviar/`, que valida como el servidor de
verdad (trazo.py) y responde la misma página. Lo que ya prueba tests/test_firmas_navegador.py (dos dedos y la palma,
redibujo desde otro módulo, error del servidor, teléfono) y tests/test_firmas_sinconexion_navegador.py no se repite;
esto cubre ratón, dedo, teclado, borrar, requerido en cliente y en servidor, caso largo y capturas.
Doc: docs/componentes/firmas.md.
"""

import json
import os

from django import forms
from django.shortcuts import render
from django.urls import path

from djangom.firmas.forms import CampoFirma
from tests.componentes import Pagina

TITULO = "Pad de firma"
RESUMEN = "Lienzo de firma con ratón, dedo o pluma: deshacer, borrar, mínimo de puntos y campo requerido."
LARGO = "Firma de conformidad del representante legal de la empresa que recibe el servicio y sus anexos"
LIENZO = "[data-caso=reposo] canvas[data-dm-firma-lienzo]"
VALOR = "[data-caso=reposo] input[data-dm-firma-valor]"
RECIBIDAS: list = []


class FormFirma(forms.Form):
    nombre = forms.CharField(label="Nombre de quien firma", max_length=160)
    firma = CampoFirma(label="Firma del cliente")


class FormLargo(forms.Form):
    firma_larga = CampoFirma(label=LARGO, help_text=LARGO + ". Al firmar acepta las condiciones de la orden.")


def pagina(request):
    enviado = FormFirma(request.POST) if request.method == "POST" else FormFirma()
    if request.method == "POST" and enviado.is_valid():
        RECIBIDAS.append(enviado.cleaned_data)
        enviado = FormFirma()
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "form": enviado,
        "con_error": FormFirma({"nombre": "Ana Ruiz", "firma": ""}),
        "largo": FormLargo(),
        "recibidas": len(RECIBIDAS),
    }
    return render(request, "componentes/firmas.html", contexto)


urlpatterns = [path("", pagina, name="firmas")]


class FirmasTests(Pagina):
    """Carga limpia, ratón, dedo, teclado, borrar, requerido, caso largo y capturas."""

    componente = "firmas"

    def setUp(self):
        super().setUp()
        RECIBIDAS.clear()

    def abrir_firmas(self, pagina=None):
        p = self.abrir_pagina(pagina=pagina)
        self.esperar_listo("[data-caso=reposo] [data-dm-firma]", "firmas/firma", pagina=p)
        return p

    def valor(self, p=None):
        texto = (p or self.pagina).locator(VALOR).input_value()
        return json.loads(texto) if texto else None

    def dibujar(self, p, desde=(0.15, 0.5), hasta=(0.85, 0.4)):
        caja = p.locator(LIENZO).bounding_box()
        x0, y0 = caja["x"] + caja["width"] * desde[0], caja["y"] + caja["height"] * desde[1]
        x1, y1 = caja["x"] + caja["width"] * hasta[0], caja["y"] + caja["height"] * hasta[1]
        p.mouse.move(x0, y0)
        p.mouse.down()
        p.mouse.move((x0 + x1) / 2, y0 - 20, steps=12)
        p.mouse.move(x1, y1, steps=12)
        p.mouse.up()

    def estado(self, p=None):
        return (p or self.pagina).locator("[data-caso=reposo] [data-dm-firma-estado]").text_content()

    def test_estados_presentes(self):
        p = self.abrir_firmas()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "error", "largo"):
            self.assertIn(estado, estados)
        self.assertEqual(p.locator("[data-dm-firma]").count(), 3)
        self.assertEqual(p.locator("[data-dm-firma][data-dm-listo~='firmas/firma']").count(), 3)
        botones = p.locator("[data-caso=reposo] .dm-firma-barra button")
        self.assertEqual(
            [b.is_disabled() for b in botones.all()], [True, True], "sin firma, deshacer y borrar apagados"
        )
        self.assertEqual(self.estado(p), "Sin firma.")
        self.assertIn("Falta la firma", p.locator("[data-estado=error] .dm-firma-error").text_content())

    def test_raton_dibuja_deshace_borra_y_envia(self):
        p = self.abrir_firmas()
        self.dibujar(p)
        self.dibujar(p, desde=(0.2, 0.7), hasta=(0.6, 0.75))
        self.assertEqual(len(self.valor(p)["trazos"]), 2)
        self.assertFalse(p.locator("[data-caso=reposo] [data-dm-firma-borrar]").is_disabled())
        p.locator("[data-caso=reposo] [data-dm-firma-deshacer]").click()
        self.assertEqual(len(self.valor(p)["trazos"]), 1)
        p.locator("[data-caso=reposo] [data-dm-firma-borrar]").click()
        self.assertIsNone(self.valor(p))
        self.assertEqual(self.estado(p), "Sin firma.")
        # Requerido en el cliente: sin firma no sale.
        p.fill("[data-caso=reposo] input[name=nombre]", "Ana Ruiz")
        p.locator("[data-caso=enviar]").click()
        self.assertIn("Falta la firma", self.estado(p))
        self.assertEqual(RECIBIDAS, [])
        self.dibujar(p)
        with p.expect_navigation():
            p.locator("[data-caso=enviar]").click()
        self.esperar_arranque(p)
        self.assertEqual(len(RECIBIDAS), 1)
        self.assertEqual(RECIBIDAS[0]["nombre"], "Ana Ruiz")
        self.assertIn("1 firma recibida", p.locator("[data-caso=recibidas]").text_content())

    def test_teclado_foco_y_deshacer(self):
        p = self.abrir_firmas()
        self.dibujar(p)
        p.locator("[data-caso=reposo] input[name=nombre]").focus()
        p.keyboard.press("Tab")
        self.assertTrue(p.locator(LIENZO).evaluate("(c) => c === document.activeElement"), "el lienzo recibe foco")
        contorno = p.locator(LIENZO).evaluate(
            "(c) => getComputedStyle(c).outlineStyle + ' ' + getComputedStyle(c).outlineWidth"
        )
        self.assertEqual(contorno, "solid 2px", "el lienzo con foco de teclado lleva anillo")
        p.keyboard.press("Control+z")
        self.assertIsNone(self.valor(p))
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.tagName"), "BUTTON")

    def test_dedo_dibuja_un_trazo(self):
        self.contexto.close()
        self.contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        self.pagina = self.nueva_pagina()
        p = self.abrir_firmas()
        p.locator(LIENZO).scroll_into_view_if_needed()
        caja = p.locator(LIENZO).bounding_box()
        cdp = self.contexto.new_cdp_session(p)

        def toque(tipo, x=0, y=0):
            puntos = (
                []
                if tipo == "touchEnd"
                else [{"x": caja["x"] + caja["width"] * x, "y": caja["y"] + caja["height"] * y}]
            )
            cdp.send("Input.dispatchTouchEvent", {"type": tipo, "touchPoints": puntos})

        arriba = p.evaluate("() => scrollY")
        toque("touchStart", 0.1, 0.5)
        for paso in range(1, 13):
            toque("touchMove", 0.1 + paso * 0.06, 0.5 - paso * 0.01)
        toque("touchEnd")
        self.assertEqual(len(self.valor(p)["trazos"]), 1)
        self.assertEqual(p.evaluate("() => scrollY"), arriba, "dibujar con el dedo desplazó la página")
        self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0)

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_firmas()
            medida = p.locator("[data-estado=largo] .dm-firma-campo").evaluate(
                """(c) => { const r = c.getBoundingClientRect(), s = c.closest('section').getBoundingClientRect();
                return {derecha: Math.round(r.right - s.right), sobra: c.scrollWidth - c.clientWidth,
                        pagina: document.documentElement.scrollWidth - innerWidth}; }"""
            )
            self.assertLessEqual(medida["derecha"], 0, (ancho, medida))
            self.assertLessEqual(medida["sobra"], 0, (ancho, medida))
            self.assertLessEqual(medida["pagina"], 0, (ancho, medida))

    def test_barra_alineada_en_telefono(self):
        """Catálogo, Límites, 2026-11-26: a 390 px «Borrar firma» caía solo a un segundo renglón, desalineado. Con poco
        ancho el estado ocupa su renglón y los dos botones, el de abajo y llenándolo; en escritorio, todo en una fila."""
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_firmas()
            m = p.locator("[data-caso=reposo] .dm-firma").evaluate(
                """(f) => { const c = (s) => f.querySelector(s).getBoundingClientRect(), m = c('.dm-firma-marco'),
                  e = c('[data-dm-firma-estado]'), d = c('[data-dm-firma-deshacer]'), b = c('[data-dm-firma-borrar]');
                  return {m: [m.left, m.right], e: [e.top, e.left], d: [d.top, d.left, d.right], b: [b.top, b.left, b.right]}; }"""
            )
            self.assertAlmostEqual(m["d"][0], m["b"][0], delta=1, msg=(ancho, "los botones, en un mismo renglón"))
            if ancho <= 390:
                self.assertGreater(m["d"][0], m["e"][0] + 10, (ancho, "el estado va arriba"))
                self.assertAlmostEqual(m["d"][1], m["m"][0], delta=1, msg=ancho)
                self.assertAlmostEqual(m["b"][2], m["m"][1], delta=1, msg=ancho)
            else:
                self.assertAlmostEqual(m["d"][0], m["e"][0], delta=20, msg=(ancho, "todo en una fila"))

    def test_error_del_servidor_pinta_el_marco_hasta_volver_a_firmar(self):
        """Catálogo, Límites, 2026-11-26: con error del servidor solo salía el texto rojo; el marco no cambiaba."""
        p = self.abrir_firmas()
        marco = "[data-estado=error] .dm-firma-marco"
        borde = "(s) => getComputedStyle(document.querySelector(s)).borderTopColor"
        rojo = p.evaluate("() => getComputedStyle(document.querySelector('[data-estado=error] .dm-firma-error')).color")
        self.assertEqual(p.evaluate(borde, marco), rojo)
        self.assertNotEqual(p.evaluate(borde, "[data-caso=reposo] .dm-firma-marco"), rojo)
        caja = p.locator("[data-estado=error] canvas").bounding_box()
        p.mouse.move(caja["x"] + 40, caja["y"] + 60)
        p.mouse.down()
        p.mouse.move(caja["x"] + 200, caja["y"] + 40, steps=10)
        p.mouse.up()
        self.assertNotEqual(p.evaluate(borde, marco), rojo)

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
