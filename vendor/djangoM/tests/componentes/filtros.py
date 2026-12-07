"""Catálogo: filtros de djangom.ui (barra `.dm-filtros`, plegable en el teléfono, «Más filtros» con cuenta de activos,
envío automático de navegacion.js y chips de filtros activos de djangom.vistas), con su página y su prueba en Chromium.

Plantilla en tests/templates/componentes/filtros.html; documentación en docs/componentes/filtros.md.
"""

import os
from urllib.parse import parse_qs, urlparse

from django import forms
from django.shortcuts import render
from django.urls import path

from djangom.ui import peor_caso
from tests.componentes import Pagina
from tests.navegador_util import congelar_reloj, constante_js, movimiento_reducido

TITULO = "Filtros"
RESUMEN = (
    "Barra de filtros que se envía sola, plegable en el teléfono, «Más filtros» con su cuenta y chips para quitar."
)

REGISTROS = [
    {"nombre": "Ferretería La Luz", "estado": "pagado", "vendedor": "ana", "ciudad": "Guadalajara"},
    {"nombre": peor_caso.RAZON_SOCIAL, "estado": "pendiente", "vendedor": "luis", "ciudad": "Zapopan"},
    {"nombre": "Abarrotes Don Chuy", "estado": "vencido", "vendedor": "ana", "ciudad": "Tlaquepaque"},
]


class FiltrosForm(forms.Form):
    q = forms.CharField(label="Buscar", required=False, widget=forms.TextInput(attrs={"type": "search"}))
    estado = forms.ChoiceField(
        label="Estado",
        required=False,
        choices=[("", "Todos"), ("pagado", "Pagado"), ("pendiente", "Pendiente"), ("vencido", "Vencido")],
        widget=forms.Select(attrs={"data-autosubmit": ""}),
    )
    desde = forms.DateField(
        label="Desde", required=False, widget=forms.DateInput(attrs={"type": "date", "data-autosubmit": ""})
    )
    vendedor = forms.ChoiceField(
        label="Vendedor",
        required=False,
        choices=[("", "Cualquiera"), ("ana", "Ana"), ("luis", "Luis"), ("largo", peor_caso.NOMBRE)],
        widget=forms.Select(attrs={"data-autosubmit": ""}),
    )
    ciudad = forms.CharField(label="Ciudad", required=False)
    vencidos = forms.BooleanField(label="Solo con saldo vencido", required=False)


def pagina(request):
    form = FiltrosForm(request.GET or None)
    datos = form.cleaned_data if form.is_valid() else {}
    filas = [
        r
        for r in REGISTROS
        if (not datos.get("estado") or r["estado"] == datos["estado"])
        and (not datos.get("vendedor") or r["vendedor"] == datos["vendedor"])
        and (not datos.get("ciudad") or datos["ciudad"].lower() in r["ciudad"].lower())
        and (not datos.get("q") or datos["q"].lower() in r["nombre"].lower())
        and (not datos.get("vencidos") or r["estado"] == "vencido")
    ]
    return render(
        request,
        "componentes/filtros.html",
        {"titulo": TITULO, "resumen": RESUMEN, "form": form or FiltrosForm(), "filas": filas},
    )


urlpatterns = [path("", pagina, name="filtros")]

ALARGAR = ".dm-filtros-mas > summary::after { transition-duration: 2000ms !important; }"
MARCA = """(sel) => { const c = getComputedStyle(document.querySelector(sel), '::after');
  return {transform: c.transform, duraciones: c.transitionDuration}; }"""


def consulta(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class FiltrosTests(Pagina):
    """Plegable por ancho, cuenta de activos, envío automático (select y fecha), chips, teclado, toque, caso largo,
    movimiento de la marca y capturas."""

    componente = "filtros"

    def marcas(self, p):
        return p.eval_on_selector_all("[data-filtros-activos]", "(s) => s.map((e) => e.textContent)")

    def test_estados_presentes_y_cuenta_de_activos(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "vacio", "largo"):
            self.assertIn(estado, estados)
        self.assertEqual(self.marcas(p), ["", ""], "sin filtros no hay cuenta")
        self.assertEqual(p.locator(".dm-chip-filtro").count(), 0)
        p = self.abrir_pagina("?estado=pagado&vendedor=ana&ciudad=Gua")
        self.assertEqual(self.marcas(p), [" (3 activos)", " (2)"])
        self.assertEqual(p.locator("[data-estado=reposo] .dm-chip-filtro").count(), 3)
        # Escribir cuenta al momento, sin enviar.
        p.locator("[data-caso=mas] > summary").click()
        p.fill("#id_ciudad", "")
        self.assertEqual(self.marcas(p), [" (2 activos)", " (1)"])
        p.check("#id_vencidos")
        self.assertEqual(self.marcas(p), [" (3 activos)", " (2)"])

    def test_plegable_por_ancho(self):
        p = self.abrir_pagina()
        plegable = p.locator("[data-caso=plegable]")
        self.assertTrue(plegable.evaluate("(d) => d.open"), "en escritorio el plegable abre solo")
        self.assertEqual(plegable.locator("> summary").evaluate("(s) => getComputedStyle(s).display"), "none")
        p.set_viewport_size({"width": 390, "height": 844})
        p.wait_for_function("() => !document.querySelector('[data-caso=plegable]').open")
        resumen = self.caja("[data-caso=plegable] > summary")
        self.assertGreaterEqual(resumen["height"], 44, "el botón de filtros en el teléfono mide 44 px")
        p.set_viewport_size({"width": 1200, "height": 900})
        p.wait_for_function("() => document.querySelector('[data-caso=plegable]').open")

    def test_envio_automatico_del_select(self):
        p = self.abrir_pagina()
        with p.expect_navigation():
            p.select_option("#id_estado", "vencido")
        self.assertEqual(consulta(p.url).get("estado"), "vencido")
        self.assertEqual(p.locator("[data-caso=fila]").count(), 1)
        # El chip quita su filtro y se queda lo demás.
        with p.expect_navigation():
            p.locator(".dm-chip-filtro-quitar").first.click()
        self.assertNotIn("estado", consulta(p.url))

    def test_fecha_solo_completa_y_tras_la_pausa(self):
        p = self.abrir_pagina()
        url = p.url
        pausa = constante_js("ui/static/djangom/ui/navegacion.js", "PAUSA_FECHA_MS")
        congelar_reloj(p)
        # Año a medias (Chrome lanza change con cada dígito): no se envía, ni pasada la pausa.
        p.evaluate(
            """() => { const f = document.querySelector('#id_desde'); f.value = '0002-03-01';
            f.dispatchEvent(new Event('change', {bubbles: true})); }"""
        )
        p.clock.run_for(pausa + 300)
        self.assertEqual(p.evaluate("() => window.__envios"), 0, "una fecha a medias envió el filtro")
        self.assertEqual(p.url, url)
        p.fill("#id_desde", "2026-11-05")
        p.clock.run_for(pausa - 1)
        self.assertEqual(p.evaluate("() => window.__envios"), 0, "la fecha se envió antes de la pausa")
        with p.expect_navigation():  # cumplida la pausa, el timer envía el formulario
            p.clock.run_for(1)
        p.wait_for_url("**desde=2026-11-05**")

    def test_teclado_en_el_telefono(self):
        p = self.pagina
        p.set_viewport_size({"width": 390, "height": 844})
        p = self.abrir_pagina()
        plegable = p.locator("[data-caso=plegable]")
        self.assertFalse(plegable.evaluate("(d) => d.open"))
        plegable.locator("> summary").focus()
        self.assertEqual(
            plegable.locator("> summary").evaluate("(s) => getComputedStyle(s).outlineStyle"), "solid", "foco visible"
        )
        p.keyboard.press("Enter")
        self.assertTrue(plegable.evaluate("(d) => d.open"))
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.id"), "id_q")
        p.keyboard.type("luz")
        with p.expect_navigation():
            p.keyboard.press("Enter")
        self.assertEqual(consulta(p.url).get("q"), "luz")
        self.assertEqual(self.marcas(p)[0], " (1 activo)")

    def test_toque_abre_el_plegable(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/filtros/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator("[data-caso=plegable] > summary").tap()
            self.assertTrue(p.locator("[data-caso=plegable]").evaluate("(d) => d.open"))
            p.locator("[data-caso=mas] > summary").tap()
            self.assertTrue(p.locator("[data-caso=mas]").evaluate("(d) => d.open"))
            self.assertGreaterEqual(self.caja("#id_vendedor", p)["height"], 36)
        finally:
            contexto.close()

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina(f"?vendedor=largo&ciudad={peor_caso.DIRECCION[:60]}&q=Comercializadora")
            p.evaluate("() => document.querySelectorAll('details').forEach((d) => { d.open = true; })")
            medida = p.evaluate(
                """() => ({pagina: document.documentElement.scrollWidth - innerWidth,
                chips: Math.max(...[...document.querySelectorAll('.dm-chip-filtro')].map((c) =>
                  c.getBoundingClientRect().right - c.parentElement.getBoundingClientRect().right)),
                quitar: Math.max(...[...document.querySelectorAll('.dm-chip-filtro-quitar')].map((q) =>
                  q.getBoundingClientRect().right - q.parentElement.getBoundingClientRect().right))})"""
            )
            # El valor largo se corta con «…» dentro del chip y la × queda adentro.
            self.assertLessEqual(medida["quitar"], 0.5, (ancho, "la × del chip queda fuera del chip"))
            self.assertLessEqual(medida["pagina"], 0, (ancho, "la página se desborda a lo ancho"))
            self.assertLessEqual(medida["chips"], 0.5, (ancho, "un chip se sale de su renglón"))

    def test_movimiento_de_la_marca_y_nada_brinca(self):
        """«Más filtros» con la marca alargada a 2 s: a media transición la marca gira entre reposo y destino; el
        summary y el botón «Filtrar» no se mueven al abrir en escritorio."""
        p = self.abrir_pagina()
        sel = "[data-caso=mas] > summary"
        reposo = p.evaluate(MARCA, sel)
        self.assertEqual(reposo["duraciones"], "0.22s")
        antes = (self.caja(sel), self.caja("[data-caso=filtrar]"))
        alargado = p.add_style_tag(content=ALARGAR)
        p.locator(sel).click()
        p.wait_for_timeout(300)
        medio = p.evaluate(MARCA, sel)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator("[data-estado=reposo]").screenshot(path=os.path.join(carpeta, "filtros-marca-medio.png"))
        p.wait_for_timeout(2000)
        destino = p.evaluate(MARCA, sel)
        self.assertNotIn(medio["transform"], (reposo["transform"], destino["transform"]), "la marca no gira")
        self.assertEqual(antes, (self.caja(sel), self.caja("[data-caso=filtrar]")), "abrir «Más filtros» movió algo")
        alargado.evaluate("(e) => e.remove()")
        movimiento_reducido(p, "reduce")
        self.assertEqual(p.evaluate(MARCA, sel)["duraciones"], "0s")
        p.locator(sel).click()
        self.assertEqual(p.evaluate(MARCA, sel)["transform"], reposo["transform"], "con reducido la marca va directo")

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)

        def abrir(p):
            p.evaluate("() => document.querySelectorAll('details').forEach((d) => { d.open = true; })")

        self.assertEqual(len(self.capturas("?estado=pagado&vendedor=largo&ciudad=Gua", preparar=abrir)), 3)
