"""Catálogo: botones de djangom.ui (`.dm-btn` y variantes), con su página y su prueba en Chromium.

Es el componente patrón del catálogo: vista, rutas y pruebas en un solo módulo; la plantilla en
tests/templates/componentes/botones.html y la documentación en docs/componentes/botones.md.
"""

import os

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

from djangom.web.vistas import responder
from tests.componentes import Pagina
from tests.navegador_util import Retener, movimiento_reducido, terminar

TITULO = "Botones"
RESUMEN = "Primario, secundario, peligro y fantasma; chico, solo ícono, cargando y deshabilitado."

ESTADO = {"envios": 0}
LARGO = "Generar el estado de cuenta consolidado de todas las sucursales del trimestre"


def pagina(request):
    return render(request, "componentes/botones.html", {"titulo": TITULO, "resumen": RESUMEN, "largo": LARGO})


@require_POST
def enviar(request):
    ESTADO["envios"] += 1
    return responder(request, request.path, f"Envío n.º {ESTADO['envios']} recibido.")


def descargar(request):
    respuesta = HttpResponse(b"%PDF-1.4\n", content_type="application/pdf")
    respuesta["Content-Disposition"] = 'attachment; filename="muestra.pdf"'
    return respuesta


urlpatterns = [
    path("", pagina, name="botones"),
    path("enviar/", enviar, name="botones_enviar"),
    path("descargar/", descargar, name="botones_descargar"),
]
# Caja (x, y, ancho, alto) de un botón y del vecino que tiene a la derecha.
CAJAS = """([a, b]) => [a, b].map((s) => { const r = document.querySelector(s).getBoundingClientRect();
  return [r.x, r.y, r.width, r.height]; })"""

# Fondo, transformación y duraciones de transición del primer elemento de un selector.
ESTILO = """(sel) => { const c = getComputedStyle(document.querySelector(sel));
  return {fondo: c.backgroundColor, transform: c.transform, duraciones: c.transitionDuration, cursor: c.cursor,
          opacidad: c.opacity, eventos: c.pointerEvents, contorno: c.outlineStyle + ' ' + c.outlineWidth}; }"""
ALARGAR = ".dm-btn { transition-duration: 2000ms !important; }"

# Contraste WCAG de la nota «Generando PDF…» (::before) tal como se pinta: su tinta sobre su fondo y los dos con la
# opacidad del botón y de sus ancestros, compuestos sobre el primer fondo opaco de la página. Los colores se pasan por un
# canvas para leerlos en sRGB sin importar cómo vengan escritos.
CONTRASTE = """(b) => {
  const g = document.createElement("canvas").getContext("2d");
  const rgba = (c) => { g.clearRect(0, 0, 1, 1); g.fillStyle = c; g.fillRect(0, 0, 1, 1);
    const d = g.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const sobre = (a, f, alfa) => a.slice(0, 3).map((v, i) => v * alfa + f[i] * (1 - alfa));
  let opacidad = 1, pagina = [255, 255, 255];
  for (let e = b; e; e = e.parentElement) opacidad *= parseFloat(getComputedStyle(e).opacity);
  for (let e = b.parentElement; e; e = e.parentElement) {
    const f = rgba(getComputedStyle(e).backgroundColor); if (f[3] === 1) { pagina = f; break; }
  }
  const nota = getComputedStyle(b, "::before"), fondoNota = rgba(nota.backgroundColor);
  const fondo = sobre(sobre(fondoNota, pagina, fondoNota[3]), pagina, opacidad);
  const tinta = rgba(nota.webkitTextFillColor);
  const texto = sobre(sobre(tinta, sobre(fondoNota, pagina, fondoNota[3]), tinta[3]), pagina, opacidad);
  const lum = (c) => { const [r, v, a] = c.map((x) => { x /= 255; return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * v + 0.0722 * a; };
  const [l1, l2] = [lum(fondo), lum(texto)].sort((x, y) => y - x);
  return (l1 + 0.05) / (l2 + 0.05);
}"""


class BotonesTests(Pagina):
    """Patrón del catálogo: carga limpia, ratón, teclado, toque, un solo envío, caso largo, movimiento y capturas."""

    componente = "botones"

    def setUp(self):
        super().setUp()
        ESTADO["envios"] = 0

    def estilo(self, selector, pagina=None):
        return (pagina or self.pagina).evaluate(ESTILO, selector)

    def test_estados_presentes_y_contrato(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("variantes", "icono", "chico", "deshabilitado", "cargando", "foco", "largo"):
            self.assertIn(estado, estados)
        # Solo ícono: cuadrado y con nombre accesible.
        for boton in p.locator(".dm-btn-icono").all():
            caja = boton.bounding_box()
            self.assertAlmostEqual(caja["width"], caja["height"], delta=0.5, msg=boton.evaluate("(b) => b.outerHTML"))
            self.assertTrue(boton.get_attribute("aria-label"), "un botón de solo ícono sin aria-label no tiene nombre")
        # Deshabilitado: medio transparente y sin eventos, sea <button disabled> o <a aria-disabled>.
        for sel in ("[data-caso=deshabilitado-boton]", "[data-caso=deshabilitado-enlace]"):
            e = self.estilo(sel)
            self.assertEqual((e["opacidad"], e["eventos"]), ("0.5", "none"), sel)

    def test_raton_hover_y_presion(self):
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")  # sin transición: el estado final se lee de inmediato
        sel = "[data-caso=primario]"
        reposo = self.estilo(sel)
        antes = self.caja(sel)
        p.hover(sel)
        encima = self.estilo(sel)
        self.assertNotEqual(reposo["fondo"], encima["fondo"], "el hover del primario no cambia el fondo")
        self.assertEqual(antes, self.caja(sel), "el hover movió o cambió de tamaño el botón")
        p.mouse.down()
        self.assertEqual(self.estilo(sel)["transform"], "none", "con movimiento reducido la presión no encoge")
        p.mouse.up()
        movimiento_reducido(p, "no-preference")
        p.mouse.move(5, 5)
        p.hover(sel)
        p.mouse.down()
        terminar(p)  # lleva la transición de la presión a su destino, sin reloj de pared
        self.assertEqual(self.estilo(sel)["transform"], "matrix(0.97, 0, 0, 0.97, 0, 0)")
        presionado = self.caja(sel)
        p.mouse.up()
        # Encoge desde el centro: el centro no se mueve.
        for eje, lado in (("x", "width"), ("y", "height")):
            self.assertAlmostEqual(antes[eje] + antes[lado] / 2, presionado[eje] + presionado[lado] / 2, delta=0.5)

    def test_teclado_foco_visible_y_envio(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=foco-antes]").focus()
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.dataset.caso"), "foco")
        self.assertEqual(self.estilo("[data-caso=foco]")["contorno"], "solid 2px")
        # El de peligro lleva el anillo en su color.
        p.locator("[data-caso=secundario]").focus()
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.dataset.caso"), "peligro")
        colores = p.evaluate(
            "() => [getComputedStyle(document.activeElement).outlineColor,"
            " getComputedStyle(document.activeElement).color]"
        )
        self.assertEqual(colores[0], colores[1], "el anillo del de peligro no va en su tinta")
        # Enter envía el formulario del botón enfocado (una vez).
        p.locator("[data-caso=guardar]").focus()
        p.keyboard.press("Enter")
        p.locator(".dm-toast").wait_for()
        self.assertEqual(ESTADO["envios"], 1)

    def test_cargando_un_solo_envio(self):
        p = self.abrir_pagina()
        boton = p.locator("[data-caso=guardar]")
        par = ["[data-caso=guardar]", "[data-caso=vecino]"]
        reposo = p.evaluate(CAJAS, par)
        retener = Retener(p, r"/muestra/c/botones/enviar/")
        boton.dblclick()
        self.assertTrue(retener.esperar(), "el POST no salió")
        self.assertEqual(boton.get_attribute("aria-disabled"), "true")
        self.assertIn("dm-ocupado", boton.get_attribute("class"))
        giro = p.evaluate(
            "() => getComputedStyle(document.querySelector('[data-caso=guardar]'), '::after').animationName"
        )
        self.assertEqual(giro, "dm-girar")
        self.assertEqual(p.evaluate(CAJAS, par), reposo, "ocupado, el botón cambió de ancho o movió a su vecino")
        self.assertEqual(boton.evaluate("(b) => getComputedStyle(b).webkitTextFillColor"), "rgba(0, 0, 0, 0)")
        self.assertEqual(boton.text_content(), "Guardar", "el rótulo sigue siendo el nombre accesible")
        p.evaluate("() => document.querySelector('[data-caso=guardar]').form.requestSubmit()")
        p.wait_for_timeout(100)
        self.assertEqual(len(retener.retenidas), 1, "el doble clic mandó dos POST")
        retener.soltar()
        p.locator(".dm-toast").wait_for()
        p.wait_for_function("() => !document.querySelector('[data-caso=guardar]').classList.contains('dm-ocupado')")
        self.assertIsNone(boton.get_attribute("aria-disabled"))
        self.assertEqual(ESTADO["envios"], 1)
        self.assertEqual(p.evaluate(CAJAS, par), reposo)

    def test_descarga_cargando_no_cambia_de_ancho(self):
        """a[data-descarga] cambia su texto a «Generando PDF…» mientras se genera: la caja queda fija y el vecino
        quieto; al terminar vuelve su texto y su ancho natural, sin estilo en línea."""
        p = self.abrir_pagina()
        sel = "[data-caso=descarga]"
        par = [sel, "[data-caso=vecino-descarga]"]
        reposo = p.evaluate(CAJAS, par)
        retener = Retener(p, r"/muestra/c/botones/descargar/", metodo="GET")
        p.locator(sel).click()
        self.assertTrue(retener.esperar(), "la descarga no salió")
        self.assertEqual(p.locator(sel).text_content(), "Generando PDF…")
        self.assertIn("dm-ocupado", p.locator(sel).get_attribute("class"))
        self.assertEqual(p.evaluate(CAJAS, par), reposo, "ocupado, la descarga cambió de ancho o movió a su vecino")
        retener.soltar()
        p.wait_for_function("(s) => !document.querySelector(s).classList.contains('dm-ocupado')", arg=sel)
        self.assertEqual(p.locator(sel).text_content(), "PDF")
        self.assertEqual(p.locator(sel).get_attribute("style") or "", "")
        self.assertEqual(p.evaluate(CAJAS, par), reposo)

    def test_descarga_ocupada_muestra_su_rotulo_sin_cambiar_el_ancho(self):
        """Catálogo, Límites, 2026-11-26: en un .dm-btn con a[data-descarga] ocupado, «Generando PDF…» solo lo leía el
        lector de pantalla. Ahora se ve bajo el botón; el botón conserva su ancho y su nombre accesible."""
        p = self.abrir_pagina()
        sel = "[data-caso=descarga]"
        caja = p.locator(sel).bounding_box()
        zona = {"x": caja["x"], "y": caja["y"] + caja["height"] + 1, "width": 220, "height": 40}
        antes = p.screenshot(clip=zona)
        retener = Retener(p, r"/muestra/c/botones/descargar/", metodo="GET")
        p.locator(sel).click()
        self.assertTrue(retener.esperar(), "la descarga no salió")
        p.mouse.move(0, 0)  # el hover no cuenta en la comparación de píxeles
        nota = p.locator(sel).evaluate(
            "(b) => { const c = getComputedStyle(b, '::before'); return [c.content, c.webkitTextFillColor, c.position]; }"
        )
        self.assertIn("Generando PDF…", nota[0])
        self.assertNotEqual(nota[1], "rgba(0, 0, 0, 0)", "la nota está en transparente")
        self.assertEqual(nota[2], "absolute")
        self.assertNotEqual(p.screenshot(clip=zona), antes, "bajo el botón no se pinta nada: el rótulo no se ve")
        self.assertEqual(p.locator(sel).text_content(), "Generando PDF…", "el nombre accesible es solo el del botón")
        retener.soltar()
        p.wait_for_function("(s) => !document.querySelector(s).classList.contains('dm-ocupado')", arg=sel)
        self.assertIsNone(p.locator(sel).get_attribute("data-dm-generando"))
        self.assertEqual(p.locator(sel).evaluate("(b) => getComputedStyle(b, '::before').content"), "none")

    def test_nota_de_descarga_con_contraste(self):
        """Revisión 0.15, 2026-11-26: la nota heredaba la opacidad del botón ocupado (.5 con aria-disabled) y quedaba
        en ~3.3:1; texto de 12.5 px pide al menos 4.5:1."""
        p = self.abrir_pagina()
        sel = "[data-caso=descarga]"
        retener = Retener(p, r"/muestra/c/botones/descargar/", metodo="GET")
        p.locator(sel).click()
        self.assertTrue(retener.esperar(), "la descarga no salió")
        self.assertEqual(p.locator(sel).get_attribute("aria-disabled"), "true")
        contraste = p.locator(sel).evaluate(CONTRASTE)
        self.assertGreaterEqual(contraste, 4.5, f"la nota «Generando PDF…» queda en {contraste:.2f}:1")
        retener.soltar()

    def test_ocupado_respeta_la_posicion_del_crm(self):
        """Revisión 0.15, 2026-11-26: `:is(.dm-btn, button).dm-ocupado { position: relative }` (0,2,0) le ganaba al
        position fixed de un botón flotante del CRM, que al ocuparse (formularios.js, sinconexion.js, masivo.js) caía al
        flujo de la página. El giro sigue encima del botón."""
        p = self.abrir_pagina()
        p.add_style_tag(content=".crm-flotante { position: fixed; right: 16px; bottom: 16px; }")
        p.evaluate(
            """() => { for (const [caso, clase] of [["flotante", "dm-btn crm-flotante"], ["flotante-sin-dm-btn", "crm-flotante"]]) {
              const b = document.createElement("button"); b.type = "button"; b.className = clase;
              b.dataset.caso = caso; b.textContent = "Nuevo"; document.body.append(b); } }"""
        )
        for caso in ("flotante", "flotante-sin-dm-btn"):
            sel = f"[data-caso={caso}]"
            antes = self.caja(sel)
            p.locator(sel).evaluate("(b) => b.classList.add('dm-ocupado')")
            self.assertEqual(p.locator(sel).evaluate("(b) => getComputedStyle(b).position"), "fixed", caso)
            self.assertEqual(self.caja(sel), antes, (caso, "ocupado, el botón flotante se movió"))
            giro = p.locator(sel).evaluate("(b) => getComputedStyle(b, '::after').position")
            self.assertEqual(giro, "absolute", caso)
            p.locator(sel).evaluate("(b) => b.remove()")

    def test_boton_sin_dm_btn_ocupado_no_crece(self):
        """Catálogo, Límites, 2026-11-26: un <button> sin .dm-btn con .dm-ocupado (sinconexion, hoja masiva) llevaba
        el giro al lado y crecía."""
        p = self.abrir_pagina()
        par = ["[data-caso=sin-dm-btn]", "[data-caso=vecino-sin-dm-btn]"]
        reposo = p.evaluate(CAJAS, par)
        p.evaluate("() => document.querySelector('[data-caso=sin-dm-btn]').classList.add('dm-ocupado')")
        self.assertEqual(p.evaluate(CAJAS, par), reposo, "ocupado, el botón creció o movió a su vecino")
        giro = p.evaluate(
            "() => getComputedStyle(document.querySelector('[data-caso=sin-dm-btn]'), '::after').position"
        )
        self.assertEqual(giro, "absolute")

    def test_descarga_con_raton_fija_el_ancho_sin_la_escala_de_active(self):
        """Consejo 0.14.0, 2026-11-25: el ancho fijado se medía con getBoundingClientRect, que ve el botón a media
        escala de `.dm-btn:active` (scale .97), y quedaba hasta 3 % corto; offsetWidth tampoco: redondea a entero. Clic de ratón real, con la transición
        alargada para que el clic llegue todavía encogido."""
        p = self.abrir_pagina()
        sel = "[data-caso=descarga]"
        natural = p.locator(sel).evaluate("(b) => [b.getBoundingClientRect().width, b.getBoundingClientRect().height]")
        p.add_style_tag(content=ALARGAR)
        retener = Retener(p, r"/muestra/c/botones/descargar/", metodo="GET")
        caja = p.locator(sel).bounding_box()
        p.mouse.move(caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2)
        p.mouse.down()
        p.wait_for_timeout(2100)  # del todo encogido
        p.mouse.up()
        self.assertTrue(retener.esperar(), "la descarga no salió")
        estilo = p.locator(sel).evaluate("(b) => [parseFloat(b.style.width), parseFloat(b.style.height)]")
        for fijado, previo in zip(estilo, natural, strict=True):  # style.width se serializa con cuatro decimales
            self.assertAlmostEqual(fijado, previo, delta=0.001, msg="la caja fijada salió de la medida encogida")
        retener.soltar()

    def test_icono_cargando_no_cambia_de_ancho(self):
        p = self.abrir_pagina()
        sel = "[data-caso=icono-ocupado]"
        self.assertIn("dm-ocupado", p.locator(sel).get_attribute("class"))
        caja = self.caja(sel)
        self.assertAlmostEqual(caja["width"], caja["height"], delta=0.5)
        self.assertEqual(p.locator(f"{sel} svg").evaluate("(s) => getComputedStyle(s).display"), "none")

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            for caso in ("largo", "largo-acciones"):
                medida = p.locator(f"[data-caso={caso}]").evaluate(
                    """(b) => { const r = b.getBoundingClientRect(), c = b.parentElement.getBoundingClientRect();
                    return {sobra: b.scrollWidth - b.clientWidth, derecha: r.right - c.right,
                            pagina: document.documentElement.scrollWidth - innerWidth}; }"""
                )
                self.assertLessEqual(medida["sobra"], 0, (ancho, caso, "el texto se sale del botón"))
                self.assertLessEqual(medida["derecha"], 0.5, (ancho, caso, "el botón se sale de su caja"))
                self.assertLessEqual(medida["pagina"], 0, (ancho, caso, "la página se desborda a lo ancho"))

    def test_movimiento_a_media_transicion_y_reducido(self):
        """Hover alargado a 2 s: a media transición el fondo está entre reposo y destino y el botón no se movió."""
        p = self.abrir_pagina()
        sel = "[data-caso=primario]"
        reposo, antes = self.estilo(sel), self.caja(sel)
        self.assertTrue(all(d in ("0.15s", "0.1s") for d in reposo["duraciones"].split(", ")), reposo)
        alargado = p.add_style_tag(content=ALARGAR)
        p.hover(sel)
        p.wait_for_timeout(250)
        medio = self.estilo(sel)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator("[data-estado=variantes]").screenshot(path=os.path.join(carpeta, "botones-hover-medio.png"))
        p.wait_for_timeout(2000)
        destino = self.estilo(sel)
        self.assertNotIn(medio["fondo"], (reposo["fondo"], destino["fondo"]), "no hubo transición intermedia")
        self.assertEqual(antes, self.caja(sel))
        alargado.evaluate("(e) => e.remove()")
        movimiento_reducido(p, "reduce")
        p.mouse.move(5, 5)
        self.assertTrue(all(d == "0s" for d in self.estilo(sel)["duraciones"].split(", ")))

    def test_toque_envia_sin_hover_pegado(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/botones/")
            self.assertEqual(self.esperar_arranque(p), [])
            gruesa = p.evaluate("() => matchMedia('(pointer: coarse)').matches")
            if gruesa:  # 44 px táctiles, también el chico
                self.assertGreaterEqual(self.caja("[data-caso=chico]", p)["height"], 44)
            reposo = self.estilo("[data-caso=secundario]", p)["fondo"]
            p.locator("[data-caso=secundario]").tap()
            terminar(p)  # si el hover quedó pegado, el destino de la transición sigue siendo el del hover
            self.assertEqual(self.estilo("[data-caso=secundario]", p)["fondo"], reposo, "el hover quedó pegado")
            p.locator("[data-caso=guardar]").tap()
            p.locator(".dm-toast").wait_for()
            self.assertEqual(ESTADO["envios"], 1)
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
