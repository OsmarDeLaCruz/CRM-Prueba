"""Catálogo: tabla de djangom.ui (`.dm-tabla`), la fila enlace (`tr[data-href]`) y la tabla compacta del teléfono
(`[data-compacta]`), con su página y su prueba en Chromium. La plantilla, en tests/templates/componentes/tabla.html;
la documentación, en docs/componentes/tabla.md.

El «·» de las meta de la tabla compacta (MaxiFum, 2026-11-15) ya lo prueba tests/test_ui_navegador.py::TablaCompactaTests;
aquí no se repite: se prueba lo que no tenía prueba en navegador (fila enlace, cifra que no se parte, caso largo).
"""

import os
from decimal import Decimal

from django.shortcuts import render
from django.urls import path

from djangom.ui import peor_caso
from tests.componentes import Pagina
from tests.navegador_util import texto_pintado_en_el_relleno

TITULO = "Tabla"
RESUMEN = "Listado con cifras y pie, fila enlace y, en el teléfono, tarjeta con etiquetas o compacta de dos renglones."

FILAS = [
    {"folio": "A-0001", "nombre": "Registro de ejemplo uno", "tono": "bien", "estado": "Pagado", "fecha": "02/10/2026",
     "responsable": "Persona uno", "importe": Decimal("12450"), "saldo": Decimal("0")},
    {"folio": "A-0002", "nombre": "Distribuidora de ejemplo con una razón social muy larga, S.A. de C.V.", "tono": "aviso",
     "estado": "Parcial", "fecha": "05/10/2026", "responsable": "Persona dos", "importe": Decimal("1234567.89"),
     "saldo": Decimal("400000")},
    {"folio": "A-0003", "nombre": "Registro tres", "tono": "error", "estado": "Vencido", "fecha": "09/10/2026",
     "responsable": "Persona uno", "importe": Decimal("980.50"), "saldo": Decimal("980.50")},
    {"folio": "A-0004", "nombre": "Registro cuatro", "tono": "activo", "estado": "En curso", "fecha": "12/10/2026",
     "responsable": "Persona tres", "importe": Decimal("5000"), "saldo": Decimal("2500")},
]  # fmt: skip


def pagina(request):
    return render(
        request,
        "componentes/tabla.html",
        {
            "titulo": TITULO,
            "resumen": RESUMEN,
            "filas": FILAS,
            "total_importe": sum(f["importe"] for f in FILAS),
            "total_saldo": sum(f["saldo"] for f in FILAS),
            "largo": peor_caso.VALORES,
        },
    )


def destino(request):
    # Sobre la base, como en un CRM: una página suelta sin la base hace tronar la transición de vista al navegar.
    return render(request, "componentes/_base.html", {"titulo": "Detalle del registro"})


urlpatterns = [path("", pagina, name="tabla"), path("destino/", destino, name="tabla_destino")]

DESTINO = "**/muestra/c/tabla/destino/"

# Por celda medida: renglones del texto (alto entre alto de línea), si se sale de su celda y si la página se desborda.
MEDIR = """(sel) => { const e = document.querySelector(sel), c = getComputedStyle(e), r = document.createRange();
  r.selectNodeContents(e);
  return {renglones: r.getClientRects().length ? new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size : 0,
          sobra: e.scrollWidth - e.clientWidth, pagina: document.documentElement.scrollWidth - innerWidth,
          display: c.display, espacio: c.whiteSpace}; }"""


class TablaTests(Pagina):
    """Carga limpia, hover, fila enlace con ratón y teclado, tarjeta y compacta en el teléfono, caso largo y capturas."""

    componente = "tabla"

    def test_estados_presentes_y_arranque(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "activo", "compacta", "vacio", "cargando", "largo"):
            self.assertIn(estado, estados)
        self.assertIn("ui/navegacion", p.get_attribute("html", "data-dm-listo"))
        # Cifras a la derecha y en números tabulares; el pie en negritas.
        cifra = p.locator("[data-caso=reposo] tbody td.dm-cifra").first
        self.assertEqual(cifra.evaluate("(e) => getComputedStyle(e).textAlign"), "right")
        self.assertIn(
            "tabular-nums", p.locator("[data-caso=reposo]").evaluate("(e) => getComputedStyle(e).fontVariantNumeric")
        )

    def test_hover_de_fila_sin_mover_nada(self):
        p = self.abrir_pagina()
        celda = "[data-caso=fila] > td:nth-child(2)"
        fondo = "(s) => getComputedStyle(document.querySelector(s)).backgroundColor"
        p.mouse.move(2, 2)
        reposo, antes = p.evaluate(fondo, celda), self.caja("[data-caso=fila]")
        p.hover(celda)
        self.assertNotEqual(p.evaluate(fondo, celda), reposo, "el hover de la fila no cambia el fondo")
        self.assertEqual(antes, self.caja("[data-caso=fila]"), "el hover movió la fila")
        # Sin transición: el fondo cambia de golpe (no hay movimiento que verificar).
        self.assertEqual(p.locator(celda).evaluate("(e) => getComputedStyle(e).transitionDuration"), "0s")

    def test_fila_enlace_con_raton(self):
        p = self.abrir_pagina()
        # El botón de la fila no navega.
        p.click("[data-caso=fila-enlace-boton]")
        p.wait_for_timeout(150)
        self.assertTrue(p.url.endswith("/muestra/c/tabla/"), p.url)
        # Arrastrar para seleccionar texto en la fila no navega.
        caja = self.caja("[data-caso=fila-enlace-celda]")
        p.mouse.move(caja["x"] + 2, caja["y"] + caja["height"] / 2)
        p.mouse.down()
        p.mouse.move(caja["x"] + caja["width"] - 4, caja["y"] + caja["height"] / 2, steps=5)
        p.mouse.up()
        p.wait_for_timeout(150)
        self.assertTrue(p.evaluate("() => getSelection().toString().length > 3"), "no se seleccionó texto")
        self.assertTrue(p.url.endswith("/muestra/c/tabla/"), "seleccionar texto navegó")
        p.mouse.click(1, 1)
        # Ctrl+clic (Cmd en Mac) abre pestaña nueva y la de aquí se queda.
        with p.context.expect_page() as nueva:
            p.click("[data-caso=fila-enlace-celda]", modifiers=["ControlOrMeta"])
        nueva.value.close()
        self.assertTrue(p.url.endswith("/muestra/c/tabla/"))
        # Clic central también.
        with p.context.expect_page() as nueva:
            p.click("[data-caso=fila-enlace-celda]", button="middle")
        nueva.value.close()
        # Clic simple en cualquier celda lleva al detalle.
        with p.expect_navigation(url=DESTINO):
            p.click("[data-caso=fila-enlace-celda]")
        self.assertIn("Detalle del registro", p.locator("h1").inner_text())

    def test_fila_enlace_con_teclado(self):
        """La fila no es enfocable: el teclado llega por el enlace del folio, que lleva el mismo destino."""
        p = self.abrir_pagina()
        self.assertIsNone(p.get_attribute("[data-caso=fila-enlace]", "tabindex"))
        p.locator("[data-caso=fila-enlace-link]").focus()
        anillo = p.evaluate("() => getComputedStyle(document.activeElement).outlineStyle")
        self.assertNotEqual(anillo, "none", "el enlace de la fila sin foco visible")
        with p.expect_navigation(url=DESTINO):
            p.keyboard.press("Enter")

    def test_telefono_tarjeta_con_etiquetas_y_compacta(self):
        p = self.abrir_pagina()
        p.set_viewport_size({"width": 390, "height": 900})
        p.wait_for_timeout(100)
        # Tabla normal: cada fila es tarjeta y cada celda lleva su etiqueta a la izquierda.
        self.assertEqual(
            p.locator("[data-caso=reposo] thead").evaluate("(e) => getComputedStyle(e).position"), "absolute"
        )
        etiqueta = p.locator("[data-caso=fila] > td").nth(1).evaluate("(e) => getComputedStyle(e, '::before').content")
        self.assertEqual(etiqueta, '"Nombre"')
        # Compacta: sin etiquetas; lo que no lleva data-movil no se ve; la acción de 44 px.
        fila = p.locator("[data-caso=compacta-fila]")
        self.assertEqual(fila.evaluate("(e) => getComputedStyle(e).display"), "flex")
        self.assertEqual(
            fila.locator("td:not([data-movil])").evaluate_all("(es) => es.map((e) => e.getClientRects().length)"), [0]
        )
        self.assertGreaterEqual(p.locator("[data-caso=compacta-accion]").bounding_box()["height"], 44)
        # Celdas vacías del {% if %}: ni estado ni acción ni meta dejan hueco o «·» suelto.
        vacia = p.locator("[data-caso=meta-vacia]")
        self.assertEqual(vacia.locator('[data-movil="meta"]').first.get_attribute("data-dm-vacia"), "")
        self.assertEqual(vacia.locator('[data-movil="accion"]').evaluate("(e) => e.getClientRects().length"), 0)
        # Tocar la tarjeta fuera del título lleva al detalle (el enlace del título se estira sobre la fila).
        fila.scroll_into_view_if_needed()
        meta = fila.locator('[data-movil="meta"]').first.bounding_box()
        with p.expect_navigation(url=DESTINO):
            p.mouse.click(meta["x"] + meta["width"] / 2, meta["y"] + meta["height"] / 2)

    def test_compacta_con_toque(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/tabla/")
            self.assertEqual(self.esperar_arranque(p), [])
            # El botón de la tarjeta queda encima del enlace estirado: tocarlo no navega.
            p.locator("[data-caso=compacta-accion]").tap()
            p.wait_for_timeout(150)
            self.assertTrue(p.url.endswith("/muestra/c/tabla/"), "tocar la acción navegó")
            # Tocar la meta (debajo del enlace estirado) lleva al detalle.
            p.locator("[data-caso=compacta-fila]").scroll_into_view_if_needed()
            meta = p.locator('[data-caso=compacta-fila] [data-movil="meta"]').first.bounding_box()
            with p.expect_navigation(url=DESTINO):
                p.touchscreen.tap(meta["x"] + meta["width"] / 2, meta["y"] + meta["height"] / 2)
        finally:
            contexto.close()

    def test_caso_largo_no_desborda_y_la_cifra_no_se_parte(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            for sel in ("[data-caso=largo-cifra]", "[data-caso=largo-compacta-cifra]"):
                m = p.evaluate(MEDIR, sel)
                self.assertLessEqual(m["pagina"], 0, (ancho, sel, "la página se desborda a lo ancho"))
                # Catálogo, Límites, 2026-11-26: una cifra nunca se parte, tampoco en la tarjeta con etiquetas a 320 px:
                # la etiqueta cede (se parte ella) y la cifra queda en un renglón dentro de la tarjeta.
                self.assertEqual(m["renglones"], 1, (ancho, sel, m))
            if ancho <= 640:
                cifra, tarjeta = (self.caja(s) for s in ("[data-caso=largo-cifra]", "[data-caso=largo] tbody tr"))
                self.assertLessEqual(
                    cifra["x"] + cifra["width"], tarjeta["x"] + tarjeta["width"], (ancho, "cifra fuera")
                )
                # Con un estado largo el título de la compacta no se aprieta hasta partir palabras: el estado baja.
                titulo, fila = (
                    self.caja(f"[data-caso=largo-compacta] tbody {s}") for s in ('[data-movil="titulo"]', "tr")
                )
                self.assertGreaterEqual(titulo["width"], fila["width"] * 0.55, (ancho, "título apretado por el estado"))
                # Ninguna tarjeta de la tabla se sale de la página en el teléfono.
                derecha = p.eval_on_selector_all(
                    "[data-caso^=largo] tbody tr", "(fs) => Math.max(...fs.map((f) => f.getBoundingClientRect().right))"
                )
                self.assertLessEqual(derecha, ancho, (ancho, "una tarjeta se sale"))

    def test_chip_largo_en_la_tarjeta_corta_con_elipsis(self):
        """Catálogo, Límites, 2026-11-26: a 320 y 390 px «Pendiente de autorización» no cabe junto a su etiqueta; corta
        con «…» (no recortado en seco) y lleva title con el texto completo."""
        for ancho in (320, 390):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            sel = "[data-caso=largo-chip]"
            medida = p.locator(sel).evaluate(
                "(c) => ({corta: c.scrollWidth > c.clientWidth, derecha: c.getBoundingClientRect().right"
                " - c.closest('td').getBoundingClientRect().right})"
            )
            self.assertLessEqual(medida["derecha"], 0.5, (ancho, "el chip se sale de su celda"))
            self.assertTrue(medida["corta"] or ancho > 320, "a 320 px el chip debería no caber")
            if medida["corta"]:
                pintado = texto_pintado_en_el_relleno(p, sel)
                self.assertEqual(pintado["relleno"], 0, (ancho, "cortó sin «…»", pintado))
                self.assertEqual(p.get_attribute(sel, "title"), "Pendiente de autorización")
            else:
                self.assertIsNone(p.get_attribute(sel, "title"))

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas(alto=1400)), 3)
