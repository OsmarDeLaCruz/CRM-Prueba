"""Catálogo: selección masiva (casillas, barra flotante) y esqueleto de carga de djangom.ui, con su página y su prueba
en Chromium. La plantilla, en tests/templates/componentes/seleccion.html; la documentación, en
docs/componentes/seleccion.md. tests/test_seleccion.py sigue cubriendo el templatetag y el CSS sin navegador.
"""

import os

from django.shortcuts import redirect, render
from django.urls import path
from django.views.decorators.http import require_POST

from djangom.ui import peor_caso
from tests.componentes import Pagina
from tests.navegador_util import congelar_en, movimiento_reducido

TITULO = "Selección masiva y esqueleto"
RESUMEN = "Casillas con rango y «todas», barra flotante de acciones y esqueleto mientras llegan resultados."

FILAS = [
    {"folio": "F-1042", "nombre": "Ferretería del Centro", "importe": "$48,500.00"},
    {"folio": "F-1043", "nombre": "Constructora Álamo", "importe": "$120,000.00"},
    {"folio": "F-1044", "nombre": "Servicios Integrales Lerma", "importe": "$9,800.00"},
    {"folio": "F-1045", "nombre": "Transportes Pino", "importe": "$36,250.00"},
    {"folio": "F-1046", "nombre": "Distribuidora Ocote", "importe": "$72,000.00"},
]
ESTADO: dict = {"ids": None}


def pagina(request):
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "filas": FILAS,
        "muchas": range(1, 121),
        "largo": peor_caso.RAZON_SOCIAL,
        "enviados": request.session.pop("cat_enviados", None),
    }
    return render(request, "componentes/seleccion.html", contexto)


@require_POST
def enviar(request):
    ESTADO["ids"] = request.POST.getlist("ids")
    request.session["cat_enviados"] = ESTADO["ids"]
    return redirect("seleccion")


urlpatterns = [path("", pagina, name="seleccion"), path("enviar/", enviar, name="seleccion_enviar")]

CAJA = ".dm-barra-seleccion[data-dm-barra-seleccion=cat-sel] .dm-barra-seleccion-caja"
CASILLAS = "[data-caso=lista] tbody input[type=checkbox]"
ESTILO = """(sel) => { const c = getComputedStyle(document.querySelector(sel));
  return {opacidad: parseFloat(c.opacity), transform: c.transform, visibilidad: c.visibility,
          duraciones: c.transitionDuration, animacion: c.animationName}; }"""
ALARGAR = ".dm-barra-seleccion-caja { transition-duration: 2000ms, 2000ms, 0s !important; }"


class SeleccionTests(Pagina):
    """Ratón, teclado, toque, envío, barra con movimiento verificado, esqueleto, caso largo y capturas."""

    componente = "seleccion"

    def setUp(self):
        super().setUp()
        ESTADO["ids"] = None

    def casilla(self, i):
        return self.pagina.locator(CASILLAS).nth(i)

    def seleccionadas(self):
        return self.pagina.eval_on_selector_all(
            "[data-caso=lista] tbody tr", "(fs) => fs.map((f) => f.getAttribute('aria-selected'))"
        )

    def test_arranque_y_barra_oculta(self):
        p = self.abrir_pagina()
        self.assertIn("ui/seleccion", p.get_attribute("html", "data-dm-listo"))
        self.assertEqual(p.get_attribute("[data-dm-barra-seleccion=cat-sel]", "data-dm-estado"), "oculta")
        self.assertEqual(p.evaluate(ESTILO, CAJA)["visibilidad"], "hidden")
        self.assertEqual(self.seleccionadas(), ["false"] * 5)

    def test_raton_rango_todas_y_esc(self):
        p = self.abrir_pagina()
        self.casilla(0).click()
        self.casilla(3).click(modifiers=["Shift"])
        self.assertEqual(self.seleccionadas(), ["true"] * 4 + ["false"])
        self.assertEqual(p.locator(f"{CAJA} [data-dm-seleccion-conteo]").inner_text().strip(), "4 seleccionadas")
        todas = p.locator("[data-caso=todas]")
        self.assertTrue(todas.evaluate("(e) => e.indeterminate"))
        # Clic en la celda de la casilla (fuera de ella) también marca y no abre la fila enlace.
        p.locator("[data-caso=lista] tbody tr").nth(4).locator(".dm-seleccion-marca").click(position={"x": 4, "y": 4})
        self.assertTrue(p.url.endswith("/muestra/c/seleccion/"))
        self.assertTrue(todas.is_checked())
        self.assertFalse(todas.evaluate("(e) => e.indeterminate"))
        todas.click()
        self.assertEqual(self.seleccionadas(), ["false"] * 5)
        self.casilla(1).click()
        p.keyboard.press("Escape")
        self.assertEqual(self.seleccionadas(), ["false"] * 5)
        self.assertEqual(p.get_attribute("[data-dm-barra-seleccion=cat-sel]", "data-dm-estado"), "oculta")
        self.assertEqual(
            p.locator("[data-dm-barra-seleccion=cat-sel] [data-dm-seleccion-anuncio]").inner_text(), "Sin selección"
        )

    def test_teclado_espacio_rango_y_foco_de_vuelta(self):
        p = self.abrir_pagina()
        self.casilla(0).focus()
        p.keyboard.press("Space")
        self.casilla(2).focus()
        p.keyboard.press("Shift+Space")
        self.assertEqual(self.seleccionadas(), ["true"] * 3 + ["false"] * 2)
        # Tab llega a la barra; al quitar la selección desde ahí el foco vuelve a la última casilla tocada, no a la de
        # «todas» ni al <body> (catálogo, Límites, 2026-11-26).
        p.locator(f"{CAJA} [data-dm-seleccion-limpiar]").focus()
        p.keyboard.press("Enter")
        self.assertEqual(self.seleccionadas(), ["false"] * 5)
        self.assertEqual(p.evaluate("() => document.activeElement.value"), "F-1044")
        self.assertEqual(p.evaluate("() => document.activeElement.name"), "ids")
        # Y la última se olvidó: un Mayús+clic ya no traza un rango desde ella.
        self.casilla(0).click(modifiers=["Shift"])
        self.assertEqual(self.seleccionadas(), ["true"] + ["false"] * 4)

    def test_todas_salta_las_deshabilitadas(self):
        """Catálogo, Límites, 2026-11-26: «todas» no marca una casilla disabled, y ni el conteo ni el estado a medias
        la cuentan."""
        p = self.abrir_pagina()
        todas, bloqueada = p.locator("[data-caso=todas-bloqueada]"), p.locator("[data-caso=bloqueada]")
        filas = "[data-caso=lista-bloqueada] tbody tr"
        todas.click()
        self.assertFalse(bloqueada.is_checked())
        self.assertEqual(
            p.eval_on_selector_all(filas, "(fs) => fs.map((f) => f.getAttribute('aria-selected'))"),
            ["true", None, "true"],
        )
        self.assertTrue(todas.is_checked(), "las dos habilitadas están marcadas: «todas» queda completa")
        self.assertFalse(todas.evaluate("(e) => e.indeterminate"))
        barra = "[data-dm-barra-seleccion=cat-sel-bloq]"
        self.assertEqual(
            p.locator(f"{barra} [data-dm-seleccion-conteo] .dm-barra-seleccion-largo").inner_text(), "2 seleccionadas"
        )
        # Un rango por encima de la deshabilitada tampoco la marca.
        todas.click()
        p.locator("[data-caso=lista-bloqueada] tbody input").nth(0).click()
        p.locator("[data-caso=lista-bloqueada] tbody input").nth(2).click(modifiers=["Shift"])
        self.assertFalse(bloqueada.is_checked())
        self.assertEqual(
            p.locator(f"{barra} [data-dm-seleccion-conteo] .dm-barra-seleccion-largo").inner_text(), "2 seleccionadas"
        )

    def test_envio_manda_las_marcadas(self):
        p = self.abrir_pagina()
        self.casilla(1).click()
        self.casilla(2).click()
        p.locator("[data-caso=reasignar]").click()
        p.locator("[data-caso=enviados]").wait_for()
        self.assertEqual(ESTADO["ids"], ["F-1043", "F-1044"])

    def test_movimiento_de_la_barra(self):
        """Entrada alargada a 2 s: a media transición opacidad y desplazamiento intermedios, x y ancho sin cambio;
        con movimiento reducido entra solo con opacidad."""
        p = self.abrir_pagina()
        reposo = p.evaluate(ESTILO, CAJA)
        self.assertEqual((reposo["opacidad"], reposo["transform"]), (0, "matrix(1, 0, 0, 1, 0, 8)"))
        p.add_style_tag(content=ALARGAR)
        self.casilla(0).click()
        p.wait_for_timeout(300)
        medio, caja_medio = p.evaluate(ESTILO, CAJA), self.caja(CAJA)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.screenshot(path=os.path.join(carpeta, "seleccion-barra-medio.png"))
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        desplazamiento = float(medio["transform"].rstrip(")").split(",")[-1])
        self.assertTrue(0 < desplazamiento < 8, medio)
        p.wait_for_timeout(2100)
        destino = p.evaluate(ESTILO, CAJA)
        self.assertEqual((destino["opacidad"], destino["transform"]), (1, "none"))
        despues = self.caja(CAJA)
        # Solo se mueve en y (lo que falta de los 8 px de la entrada); x y ancho no cambian a media transición.
        self.assertEqual((caja_medio["x"], caja_medio["width"]), (despues["x"], despues["width"]))
        self.assertTrue(0 < caja_medio["y"] - despues["y"] < 8, (caja_medio, despues))
        # Al cambiar el conteo (1 → 2 → 1) la caja no brinca: el texto usa números tabulares.
        self.casilla(1).click()
        self.casilla(1).click()
        self.assertEqual(self.caja(CAJA), despues)
        # Reducido: sin desplazamiento, solo opacidad.
        p.keyboard.press("Escape")
        p.wait_for_timeout(2100)  # que termine de salir (la salida también va alargada)
        movimiento_reducido(p, "reduce")
        p.wait_for_timeout(2100)  # el cambio de preferencia también transiciona el transform de la caja oculta
        self.casilla(0).click()
        for espera in (100, 300, 600):  # durante toda la entrada, ni un px de desplazamiento
            p.wait_for_timeout(espera)
            self.assertEqual(p.evaluate(ESTILO, CAJA)["transform"], "none")
        self.assertTrue(0 < p.evaluate(ESTILO, CAJA)["opacidad"] < 1, "con reducido debe quedar el fundido")

    def test_esqueleto_mientras_carga(self):
        """Con los eventos de htmx (los mismos que da una petición real): la capa entra tras 120 ms con opacidad, pulsa,
        no cambia el alto y se va al terminar. Con un GET de filtros la página se va enseguida y Playwright no puede
        leerla mientras: ese camino lo prueba tests/test_seleccion.py con un MutationObserver."""
        p = self.abrir_pagina()
        resultados = "[data-caso=resultados]"
        alto = self.caja(resultados)["height"]
        evento = """([sel, nombre]) => { const c = document.querySelector(sel), elt = c.querySelector('table');
          c.dispatchEvent(new CustomEvent(nombre, {bubbles: true, detail: {target: c, elt}})); }"""
        # La capa entra con un fundido de 150 ms tras 120 ms de retraso. Se congela en el mismo cuadro en que nace y se
        # lee en tres instantes de su propia línea de tiempo: no depende de lo que tarde el runner entre muestras.
        capa = f"{resultados} > .dm-esqueleto-capa"
        p.evaluate(evento, [resultados, "htmx:beforeRequest"])
        self.assertEqual(congelar_en(p, capa, 0), 1, "la capa no trae su fundido de entrada")
        self.assertEqual(p.get_attribute(resultados, "aria-busy"), "true")

        def en(ms):
            congelar_en(p, capa, ms)
            return p.evaluate(ESTILO, capa)

        temprano = en(100)["opacidad"]  # antes de los 120 ms de retraso
        medio = en(200)["opacidad"]
        tarde = en(500)
        self.assertLess(temprano, 0.2, "la capa aparece de golpe: parpadea en respuestas rápidas")
        self.assertGreater(medio, temprano)
        self.assertEqual(tarde["opacidad"], 1)
        self.assertEqual(p.evaluate(ESTILO, f"{capa} .dm-esqueleto")["animacion"], "dm-esqueleto-pulso")
        self.assertEqual(self.caja(resultados)["height"], alto, "el esqueleto cambió el alto de los resultados")
        p.evaluate(evento, [resultados, "htmx:afterRequest"])
        self.assertIsNone(p.get_attribute(resultados, "aria-busy"))
        self.assertEqual(p.locator(capa).count(), 0)

    def test_esqueleto_reducido_sin_pulso(self):
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        self.assertEqual(p.evaluate(ESTILO, "[data-caso=esqueleto-fijo] .dm-esqueleto")["animacion"], "none")

    def test_telefono_toque_y_caso_largo(self):
        contexto = self.navegador.new_context(
            viewport={"width": 320, "height": 700}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        # Las esperas de la prueba, no los 30 s de Playwright: con «Elegir todas» oculta o tapada, el toque fallaba tras
        # reintentar en vez de decir qué pasó (revisión 0.15, 2026-11-26: una mutación la dejó colgada 25 min).
        contexto.set_default_timeout(self.espera_ms)
        contexto.set_default_navigation_timeout(self.carga_ms)
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/seleccion/")
            self.assertEqual(self.esperar_arranque(p), [])
            # En el teléfono el thead queda oculto salvo su casilla de «todas», que sale como un renglón «Elegir todas»
            # que se toca con el dedo (catálogo, Límites, 2026-11-26).
            celda = p.locator("[data-caso=lista-larga] thead th").first
            visible = self.caja("[data-caso=lista-larga] thead th", p)
            self.assertGreaterEqual(visible["height"], 44, visible)
            texto = p.evaluate("(e) => getComputedStyle(e, '::after').content", celda.element_handle())
            self.assertTrue(texto.startswith('"Elegir todas"'), texto)
            self.assertLessEqual(visible["x"] + visible["width"], 320)
            recibe = celda.evaluate(
                """(e) => { e.scrollIntoView({block: "center"}); const r = e.getBoundingClientRect();
                const x = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !!x && e.contains(x); }"""
            )
            self.assertTrue(recibe, "«Elegir todas» no recibe el toque en el teléfono: está oculta o la tapa otra cosa")
            celda.tap()
            caja = ".dm-barra-seleccion[data-dm-barra-seleccion=cat-sel-largo] .dm-barra-seleccion-caja"
            p.wait_for_timeout(300)
            self.assertEqual(p.locator(f"{caja} .dm-barra-seleccion-corto").inner_text(), "120 elegidas")
            medida = self.caja(caja, p)
            # Un solo renglón (≈48 px) y dentro de la pantalla, con cuatro acciones y el conteo de tres dígitos.
            self.assertLess(medida["height"], 60, medida)
            self.assertGreaterEqual(medida["x"], 0)
            self.assertLessEqual(medida["x"] + medida["width"], 320)
            self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0)
            # En la tarjeta con etiquetas la casilla lleva el relleno de las celdas: no queda pegada al borde.
            casilla, fila = (self.caja(s, p) for s in ("[data-caso=lista] tbody input", "[data-caso=lista] tbody tr"))
            self.assertGreaterEqual(casilla["x"] - fila["x"], 10, (casilla, fila))
            self.assertGreaterEqual(casilla["y"] - fila["y"], 6, (casilla, fila))
            # Tocar una casilla del cuerpo la desmarca; la casilla de 20 px queda en la tarjeta.
            p.locator("[data-caso=lista-larga] tbody input").first.tap()
            self.assertEqual(p.locator(f"{caja} .dm-barra-seleccion-corto").inner_text(), "119 elegidas")
            # La misma casilla del thead: a medias con 119 de 120, completa con las 120, y vacía al tocar otra vez.
            todas = p.locator("[data-caso=todas-largo]")
            self.assertTrue(todas.evaluate("(e) => e.indeterminate"))
            celda.tap()
            self.assertTrue(todas.is_checked())
            self.assertFalse(todas.evaluate("(e) => e.indeterminate"))
            celda.tap()
            self.assertFalse(todas.is_checked())
            self.assertEqual(p.get_attribute("[data-dm-barra-seleccion=cat-sel-largo]", "data-dm-estado"), "oculta")
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")

        def marcar(p):
            for i in (0, 1, 2):
                p.locator(CASILLAS).nth(i).check()

        self.assertEqual(len(self.capturas(alto=1200, preparar=marcar)), 3)
