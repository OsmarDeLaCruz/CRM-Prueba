"""Catálogo: indicador sin conexión y cola (djangom.sinconexion), con su página y su prueba en Chromium.

La página trae el indicador vivo ({% sinconexion_cabecera %}: service worker, cola e indicador fijo abajo) y una
copia quieta de cada estado para verlos juntos. Las rutas de tests/sinconexion_urls.py (la app en `/sinconexion/`, la
captura `/sc/captura/` y el login de prueba) van en `RAIZ`, porque el service worker y la cola piden rutas absolutas.
La cola a fondo (fotos, 400 por corregir, sesión vencida, reenvíos, salir) ya está en tests/test_sinconexion_navegador.py
y no se repite; esto cubre los estados del indicador, el latido, teclado, caso largo y capturas.
Doc: docs/componentes/sinconexion.md.
"""

import os

from django.contrib.auth import get_user_model
from django.shortcuts import render
from django.test import override_settings
from django.urls import path

from tests import sinconexion_urls
from tests.app_prueba.models import Nota
from tests.componentes import Pagina
from tests.navegador_util import movimiento_reducido
from tests.test_sinconexion import AJUSTES

try:
    from playwright.sync_api import expect
except ImportError:  # sin el extra «navegador» las pruebas se saltan antes de usarlo
    expect = None

TITULO = "Indicador sin conexión y cola"
RESUMEN = "Píldora fija que dice si hay señal, cuántos envíos esperan y si alguno hay que corregir; late mientras sube."
ESTADOS = [
    ("bien", "En línea", "En línea y sin pendientes: no se ve (aquí se muestra a la fuerza)"),
    ("sin", "Sin señal · 3 pendientes", "Sin red; los envíos se guardan en la cola"),
    ("aviso", "Entra para subir 2 pendientes", "La sesión venció: al entrar sube lo pendiente"),
    ("error", "1 por corregir", "El servidor rechazó un envío (400)"),
    ("subiendo", "Subiendo…", "Vaciando la cola: el punto late"),
]
LARGO = ("sin", "Sin señal · 128 pendientes", "Caso largo: cifra de tres dígitos")
TEXTO = "[data-dm-sc-indicador] .dm-sc-texto"


def pagina(request):
    contexto = {"titulo": TITULO, "resumen": RESUMEN, "estados": [*ESTADOS, LARGO]}
    return render(request, "componentes/sinconexion.html", contexto)


urlpatterns = [path("", pagina, name="sinconexion")]
RAIZ = sinconexion_urls.urlpatterns

ESTILO = """(sel) => { const p = document.querySelector(sel + ' .dm-sc-punto'), c = getComputedStyle(p);
  return {nombre: c.animationName, curva: c.animationTimingFunction, duracion: c.animationDuration,
          sentido: c.animationDirection, opacidad: c.opacity, fondo: c.backgroundColor}; }"""


@override_settings(DJANGOM=AJUSTES, LOGIN_URL="/entrar/")
class SinConexionTests(Pagina):
    """Carga limpia, estados quietos, indicador vivo sin red y de vuelta, teclado, latido, caso largo y capturas."""

    componente = "sinconexion"
    # Sin red, Chromium anota cada recurso que no pudo pedir: es lo que se prueba.
    tolerar = (r"ERR_INTERNET_DISCONNECTED", r"Failed to load resource", r"ERR_FAILED")

    def setUp(self):
        super().setUp()
        self.ana = get_user_model().objects.create_user("ana", password="x")

    def instalar(self):
        p = self.abrir_pagina(usuario=self.ana)
        p.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
        return p

    def test_estados_quietos(self):
        p = self.abrir_pagina()
        fondos = {}
        for estado, texto, _ in ESTADOS:
            sel = f"[data-caso={estado}]"
            self.assertEqual(p.locator(f"{sel} .dm-sc-texto").text_content(), texto)
            fondos[estado] = p.evaluate(ESTILO, sel)["fondo"]
        self.assertEqual(len(set(fondos.values())), 5, f"cada estado con su color de punto: {fondos}")
        # El de «bien» se oculta en la página real: aquí se fuerza para verlo, y la regla sigue en pie.
        self.assertEqual(p.locator("[data-caso=bien-real] a").evaluate("(a) => getComputedStyle(a).display"), "none")

    def test_vivo_sin_red_cola_y_de_vuelta(self):
        p = self.instalar()
        enlace = p.locator("[data-dm-sc-indicador] a")
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=15000)
        expect(enlace).to_be_hidden()
        self.contexto.set_offline(True)
        expect(p.locator(TEXTO)).to_have_text("Sin señal")
        expect(enlace).to_be_visible()
        self.assertEqual(p.locator("[data-dm-sc-indicador]").get_attribute("data-estado"), "sin")
        p.fill("[data-caso=captura] input[name=titulo]", "Desde el catálogo")
        p.click("[data-caso=captura] button[type=submit]")
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        # Teclado: el indicador visible es un enlace con foco visible.
        p.locator("[data-caso=captura] button[type=submit]").focus()
        for _ in range(6):
            p.keyboard.press("Tab")
            if enlace.evaluate("(a) => a === document.activeElement"):
                break
        self.assertTrue(enlace.evaluate("(a) => a === document.activeElement"), "Tab no llega al indicador")
        self.assertEqual(enlace.evaluate("(a) => getComputedStyle(a).outlineStyle"), "solid")
        # La cola sube al volver la red; con la suite entera tarda. La base solo se lee cuando el servidor ya respondió
        # el envío: leerla antes coincide con su escritura y la caché compartida de SQLite da «table is locked».
        # A nivel de contexto: el envío lo puede hacer la página o el service worker (Background Sync, sw.js
        # `subirSinVentana`), y las peticiones del service worker solo las ve el contexto (Chromium), no la página.
        with self.contexto.expect_event(
            "response", lambda r: r.url.endswith("/sc/captura/") and r.request.method == "POST" and r.ok, timeout=15000
        ):
            self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=15000)
        expect(enlace).to_be_hidden()
        self.assertEqual(Nota.objects.get().texto, "Desde el catálogo")

    def test_movimiento_del_latido(self):
        """`dm-sc-latido`: el punto de «subiendo» baja de opacidad 1 a .35 y vuelve, en bucle. Se muestrea a lo largo
        de un ciclo: pasa por valores intermedios y la píldora no se mueve ni cambia de ancho; con movimiento reducido
        no late."""
        p = self.abrir_pagina()
        sel = "[data-caso=subiendo]"
        estilo = p.evaluate(ESTILO, sel)
        self.assertEqual(
            [estilo["nombre"], estilo["curva"], estilo["duracion"], estilo["sentido"]],
            ["dm-sc-latido", "ease-in-out", "1s", "alternate"],
        )
        caja = self.caja(f"{sel} a")
        muestras = []
        for _ in range(12):
            muestras.append(float(p.evaluate(ESTILO, sel)["opacidad"]))
            p.wait_for_timeout(90)
        self.assertEqual(caja, self.caja(f"{sel} a"), "la píldora se movió mientras latía")
        intermedias = [m for m in muestras if 0.36 < m < 0.99]
        self.assertTrue(intermedias, f"sin valores intermedios: {muestras}")
        self.assertGreaterEqual(min(muestras), 0.34)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator("[data-estado=estados]").screenshot(path=os.path.join(carpeta, "sinconexion-latido-medio.png"))
        movimiento_reducido(p, "reduce")
        quieto = p.evaluate(ESTILO, sel)
        self.assertEqual((quieto["nombre"], quieto["opacidad"]), ("none", "1"), "con movimiento reducido no late")

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            medida = p.locator("[data-caso=largo] a").evaluate(
                """(a) => ({derecha: Math.round(a.getBoundingClientRect().right - innerWidth),
                    pagina: document.documentElement.scrollWidth - innerWidth, texto: a.textContent.trim()})"""
            )
            self.assertEqual(medida, {"derecha": medida["derecha"], "pagina": 0, "texto": LARGO[1]}, ancho)
            self.assertLess(medida["derecha"], 0, (ancho, "la píldora se sale"))

    def test_texto_propio_muy_largo_se_parte_y_no_se_sale(self):
        """Catálogo, Límites, 2026-11-26: la píldora era white-space: nowrap y un texto propio largo se salía a 320 px."""
        propio = (
            "Sin señal desde las 9:41, con 128 pendientes de sincronizar de la sucursal Monterrey Centro y Asociados"
        )
        for ancho in (320, 390):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            medida = p.locator("[data-caso=largo] a").evaluate(
                """(a, t) => { a.querySelector('.dm-sc-texto').textContent = t; const r = a.getBoundingClientRect();
                return {izq: Math.round(r.left), der: Math.round(innerWidth - r.right),
                        pagina: document.documentElement.scrollWidth - innerWidth, alto: Math.round(r.height)}; }""",
                propio,
            )
            self.assertGreaterEqual(medida["izq"], 0, (ancho, medida))
            self.assertGreaterEqual(medida["der"], 0, (ancho, "la píldora se sale", medida))
            self.assertEqual(medida["pagina"], 0, (ancho, "la página gana scroll horizontal", medida))
            self.assertGreater(medida["alto"], 32, (ancho, "no se partió en renglones", medida))

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
