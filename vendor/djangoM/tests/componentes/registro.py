"""Catálogo: ficha de registro de djangom.ui (cabecera con claves, etapas, línea de tiempo y relacionados), con su
página y su prueba en Chromium. La plantilla, en tests/templates/componentes/registro.html; la documentación, en
docs/componentes/registro.md. tests/test_ui_registro.py sigue cubriendo los datos y el HTML sin navegador.
"""

import os
from dataclasses import replace
from datetime import timedelta

from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from djangom.ui import peor_caso
from djangom.ui.registro import Etapa, Evento, Relacionado, ejemplo
from tests.componentes import Pagina

TITULO = "Ficha de registro y línea de tiempo"
RESUMEN = "Cabecera con claves y acciones, barra de etapas, actividad agrupada por día y registros relacionados."

ETAPAS_SIETE = [
    Etapa("Prospecto", "hecho"),
    Etapa("Primer contacto", "hecho"),
    Etapa("Diagnóstico", "hecho"),
    Etapa("Propuesta económica", "actual"),
    Etapa("Negociación"),
    Etapa("Firma de contrato"),
    Etapa("Ganada"),
]


def pagina(request):
    reg = ejemplo()
    reg["otras_etapas"] = [*reg["otras_etapas"], ETAPAS_SIETE]
    return render(
        request,
        "componentes/registro.html",
        {"titulo": TITULO, "resumen": RESUMEN, "cab": reg.pop("cabecera"), **reg},
    )


def largo(request):
    ahora = timezone.localtime()
    eventos = [
        Evento(ahora, peor_caso.RAZON_SOCIAL, peor_caso.DIRECCION, tono="aviso", autor=peor_caso.NOMBRE, url="#"),
        Evento(ahora - timedelta(days=400), f"Pago de {peor_caso.FOLIO}", peor_caso.CORREO, tono="bien"),
    ]
    relacionados = [
        Relacionado(
            peor_caso.RAZON_SOCIAL,
            [(peor_caso.FOLIO, "#", "aviso", "Pendiente de autorización", peor_caso.DIRECCION)] * 3,
            cuenta=987,
            ver_todas="#",
        ),
        Relacionado("Documentos", [], vacio="Todavía no hay documentos."),
    ]
    cab = replace(peor_caso.cabecera(), etapas=ETAPAS_SIETE)
    contexto = {"titulo": TITULO, "resumen": RESUMEN, "largo": True, "cab": cab}
    return render(request, "componentes/registro.html", {**contexto, "eventos": eventos, "relacionados": relacionados})


urlpatterns = [path("", pagina, name="registro"), path("largo/", largo, name="registro_largo")]

DESBORDE = "() => document.documentElement.scrollWidth - innerWidth"


class RegistroTests(Pagina):
    """Sin JS propio: estados, etapas en escritorio y teléfono, línea de tiempo, relacionados, teclado, hover, caso
    largo a 320/390/1200 y capturas."""

    componente = "registro"

    def test_estados_y_estructura(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "etapas", "vacio"):
            self.assertIn(estado, estados)
        self.assertEqual(p.locator("#dm-cabreg-titulo").count(), 1)
        self.assertEqual(p.inner_text("#dm-cabreg-titulo .dm-estado"), "Vigente")
        # Etapas: una sola en curso por barra.
        for barra in p.locator(".dm-etapas").all():
            self.assertEqual(barra.locator("[aria-current=step]").count(), 1)
        # Línea de tiempo: rótulos de día, <time datetime> y vacío.
        self.assertGreaterEqual(p.locator("[data-caso=ficha] .dm-lt-dia").count(), 3)
        self.assertTrue(all(t.get_attribute("datetime") for t in p.locator("[data-caso=ficha] time").all()))
        self.assertEqual(p.inner_text("[data-caso=vacio] .dm-lt-vacio"), "Sin movimientos todavía.")
        # Relacionados: cuenta real (7), solo las primeras dos, «Ver todos» y vacío.
        otros = p.locator(".dm-relacionados").nth(1)
        self.assertEqual(otros.locator(".dm-cuenta").inner_text(), "7")
        self.assertEqual(otros.locator(".dm-rel-filas > li").count(), 2)
        self.assertIn("Ver todos", otros.locator(".dm-rel-pie").inner_text())
        self.assertEqual(
            p.locator(".dm-relacionados").nth(2).locator(".dm-rel-vacio").inner_text(), "Todavía no hay documentos."
        )

    def test_etapas_en_telefono_solo_nombra_la_en_curso(self):
        p = self.abrir_pagina()
        p.set_viewport_size({"width": 390, "height": 900})
        p.wait_for_timeout(100)
        for barra in p.locator(".dm-etapas").all():
            visibles = barra.locator(".dm-etapa-nombre").evaluate_all(
                "(ns) => ns.filter((n) => n.getBoundingClientRect().width > 1).map((n) => n.textContent)"
            )
            self.assertEqual(len(visibles), 1, visibles)
            # El nombre de las demás sigue para el lector de pantalla (texto oculto, no display:none).
            self.assertTrue(all(n.text_content() for n in barra.locator(".dm-etapa-nombre").all()))

    def test_etapas_compactas_en_escritorio(self):
        p = self.abrir_pagina()
        barra = p.locator("[data-caso=etapas] .dm-etapas-compactas")
        self.assertEqual(barra.count(), 1)
        actual = barra.locator("[aria-current]")
        self.assertEqual(actual.locator(".dm-etapa-nombre").evaluate("(n) => n.scrollWidth <= n.clientWidth"), True)
        self.assertEqual(barra.locator("[data-estado=pendiente] .dm-etapa-num").first.inner_text(), "5")

    def test_teclado_y_hover(self):
        p = self.abrir_pagina()
        folio = p.locator(".dm-rel-folio").first
        folio.focus()
        p.keyboard.press("Shift+Tab")
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.className"), "dm-rel-folio")
        self.assertEqual(p.evaluate("() => getComputedStyle(document.activeElement).outlineStyle"), "solid")
        pie = ".dm-relacionados:nth-child(2) .dm-rel-pie"
        fondo = "(s) => getComputedStyle(document.querySelector(s)).backgroundColor"
        p.mouse.move(2, 2)
        reposo, antes = p.evaluate(fondo, pie), self.caja(pie)
        p.hover(pie)
        self.assertNotEqual(p.evaluate(fondo, pie), reposo)
        self.assertEqual(antes, self.caja(pie))

    def test_caso_largo_no_desborda(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina("largo/")
            self.assertLessEqual(p.evaluate(DESBORDE), 0, (ancho, "la página se desborda a lo ancho"))
            # Campos vacíos: «—», nunca «None» ni un hueco.
            vacios = p.eval_on_selector_all(".dm-claves dd", "(ds) => ds.map((d) => d.firstChild.textContent.trim())")
            self.assertEqual(vacios.count("—"), 2, vacios)
            self.assertNotIn("None", p.inner_text("[data-caso=ficha]"))
            # Nada se sale de su tarjeta (la franja de claves en escritorio, aparte: ver la prueba de abajo).
            sobra = p.eval_on_selector_all(
                ".dm-cabreg-arriba, .dm-cabecera-registro > .dm-etapas, .dm-linea-tiempo, .dm-relacionados",
                "(ts) => Math.max(...ts.map((t) => t.scrollWidth - t.clientWidth))",
            )
            self.assertLessEqual(sobra, 0, (ancho, "algo se sale de una tarjeta de la ficha"))
            # En el teléfono las etapas que no están en curso son puntos de 10 px, también con más de cinco.
            if ancho <= 640:
                puntos = p.eval_on_selector_all(
                    ".dm-etapas li:not([aria-current])", "(ls) => [...new Set(ls.map((l) => l.offsetWidth))]"
                )
                self.assertEqual(puntos, [10], ancho)
            # El folio del título no se parte en el guion si cabe.
            palabras = p.eval_on_selector_all(".dm-cabreg-palabra", "(ps) => ps.map((e) => e.getClientRects().length)")
            # A 320 px la tarjeta mide menos de 260 y el folio se parte a propósito antes que desbordar (registro.css).
            if ancho > 320:
                self.assertEqual(set(palabras), {1}, ancho)

    def test_claves_con_correo_largo_caben_en_escritorio(self):
        """Catálogo, Límites, 2026-11-26: con un correo sin cortes y siete claves, la franja de claves medía el doble
        de la tarjeta y la cabecera (overflow hidden) recortaba las últimas. Ahora la fila se reparte en varias y cada
        clave queda dentro de la tarjeta, a 900 y 1200 px."""
        for ancho in (900, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina("largo/")
            medida = p.locator(".dm-cabecera-registro").evaluate(
                """(t) => { const c = t.getBoundingClientRect(), claves = [...t.querySelectorAll('.dm-claves > div')];
                return {sobra: t.scrollWidth - t.clientWidth, n: claves.length,
                        fuera: claves.filter((d) => { const r = d.getBoundingClientRect();
                          return r.left < c.left - 1 || r.right > c.right + 1; }).length}; }"""
            )
            self.assertLessEqual(medida["sobra"], 0, (ancho, medida))
            self.assertEqual(medida["fuera"], 0, (ancho, medida))
            self.assertEqual(medida["n"], 7)

    def test_claves_cortas_siguen_en_una_fila(self):
        """Catálogo, Límites, 2026-11-26: el arreglo de las claves largas no parte la fila en el caso común."""
        self.pagina.set_viewport_size({"width": 1200, "height": 900})
        p = self.abrir_pagina()
        filas = p.eval_on_selector_all(
            "[data-caso=ficha] .dm-claves",
            "(cs) => cs.map((c) => new Set([...c.children].map((d) => d.offsetTop)).size)",
        )
        self.assertEqual(set(filas), {1}, filas)

    def test_sin_movimiento(self):
        p = self.abrir_pagina()
        duraciones = p.eval_on_selector_all(
            ".dm-etapas li, .dm-rel-pie, .dm-lt-evento",
            "(es) => [...new Set(es.map((e) => getComputedStyle(e).transitionDuration))]",
        )
        self.assertEqual(duraciones, ["0s"])

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
        self.assertEqual(len(self.capturas("largo/")), 3)
