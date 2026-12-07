"""Catálogo: avisos flotantes (toasts) de djangom.ui: `djangomUi.avisar` en nucleo.js y `.dm-toast` en app.css.

Página con los tonos, la acción, el caso largo y los disparadores reales (un form por fetch, suelto y dentro de un
diálogo); la documentación en docs/componentes/avisos.md.
"""

import os

from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

from djangom.web.vistas import responder
from tests.componentes import Pagina
from tests.navegador_util import congelar, congelar_en, movimiento_reducido, terminar

TITULO = "Avisos"
RESUMEN = "Avisos flotantes de cuatro tonos, con acción y cierre, que entran y salen sin mover a sus vecinos."

LARGO = (
    "No se pudo timbrar la factura FAC-000123 de Comercializadora de Materiales del Bajío y Asociados: "
    "el RFC del receptor no coincide con su constancia de situación fiscal (419 partidas revisadas)."
)


def pagina(request):
    return render(request, "componentes/avisos.html", {"titulo": TITULO, "resumen": RESUMEN, "largo": LARGO})


@require_POST
def bien(request):
    return responder(request, request.path, "Se guardó el registro.")


urlpatterns = [
    path("", pagina, name="avisos"),
    path("bien/", bien, name="avisos_bien"),
]

ESTILO = """(a) => { const c = getComputedStyle(a), r = a.getBoundingClientRect();
  return {opacidad: +c.opacity, transform: c.transform, duraciones: c.transitionDuration, y: r.y, x: r.x}; }"""
ALARGAR = ".dm-toast { transition-duration: 2000ms !important; }"


def captura(p, nombre, selector=None):
    """Con DJANGOM_CAPTURAS, guarda `componentes/<nombre>` (la ventana o un selector)."""
    carpeta = os.environ.get("DJANGOM_CAPTURAS")
    if not carpeta:
        return
    destino = os.path.join(carpeta, "componentes")
    os.makedirs(destino, exist_ok=True)
    (p.locator(selector) if selector else p).screenshot(path=os.path.join(destino, nombre))


class AvisosTests(Pagina):
    """Tonos, región viva, cierre con ratón y teclado, éxito que se va solo y se pausa, error que se queda, aviso
    dentro de un diálogo, caso largo, entrada y salida a media transición y movimiento reducido."""

    componente = "avisos"

    def avisar(self, p, texto="Hola", tono="bien", accion=False):
        """Llama a djangomUi.avisar y devuelve el Locator de ese aviso (marcado con data-prueba, que no es del contrato)."""
        n = p.evaluate(
            """([texto, tono, accion]) => { window.pulsados = 0; window.avisosPrueba = (window.avisosPrueba || 0) + 1;
              const a = djangomUi.avisar(texto, tono, accion ? {accion: {texto: 'Deshacer', alPulsar: () => window.pulsados++}} : {});
              a.dataset.prueba = window.avisosPrueba; return window.avisosPrueba; }""",
            [texto, tono, accion],
        )
        return p.locator(f".dm-toast[data-prueba='{n}']")

    def test_estados_y_contrato(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("tonos", "accion", "largo", "disparadores", "dialogo"):
            self.assertIn(estado, estados)
        # Cada tono pinta su punto de un color distinto.
        puntos = p.eval_on_selector_all(
            "[data-estado=tonos] .dm-toast", "(a) => a.map((e) => getComputedStyle(e, '::before').backgroundColor)"
        )
        self.assertEqual(len(set(puntos)), 4, puntos)
        # Región viva y roles: éxito es status (cortés), error es alert y se queda.
        aviso = self.avisar(p, "Guardado")
        self.assertEqual(aviso.get_attribute("role"), "status")
        self.assertEqual(p.locator("body > .dm-toasts").get_attribute("aria-live"), "polite")
        error = self.avisar(p, "Falló", "error")
        self.assertEqual(error.get_attribute("role"), "alert")
        self.assertEqual(error.locator(".dm-toast-x").get_attribute("aria-label"), "Cerrar aviso")

    def test_disparador_real(self):
        """Un form por fetch: el mensaje del servidor sale como aviso de éxito (un error del form va en el form)."""
        p = self.abrir_pagina()
        p.locator("[data-caso=bien]").click()
        aviso = p.locator("body > .dm-toasts > .dm-toast[data-tono=bien]")
        aviso.wait_for()
        self.assertIn("Se guardó", aviso.text_content())

    def test_raton_accion_y_cierre(self):
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        aviso = self.avisar(p, "Se movió la tarjeta.", accion=True)
        aviso.locator(".dm-toast-accion").click()
        self.assertEqual(p.evaluate("() => window.pulsados"), 1)
        aviso.wait_for(state="detached")
        error = self.avisar(p, "No se pudo.", "error")
        p.wait_for_timeout(300)
        self.assertEqual(error.count(), 1, "el error se fue solo")
        error.locator(".dm-toast-x").click()
        error.wait_for(state="detached")

    def test_exito_se_va_solo_y_se_pausa_con_el_puntero(self):
        p = self.abrir_pagina()
        p.clock.install()
        aviso = self.avisar(p, "Guardado")
        aviso.hover()
        p.clock.run_for(20000)
        self.assertEqual(aviso.count(), 1, "con el puntero encima no se pausó")
        p.mouse.move(5, 5)
        p.clock.run_for(9000)
        aviso.wait_for(state="detached")

    def test_teclado_cierra_y_el_foco_no_cae_a_body(self):
        p = self.abrir_pagina()
        aviso = self.avisar(p, "No se pudo.", "error")
        aviso.locator(".dm-toast-x").focus()
        p.keyboard.press("Enter")
        aviso.wait_for(state="detached")
        self.assertNotEqual(p.evaluate("() => document.activeElement.tagName"), "BODY")

    def test_dentro_de_un_dialogo_y_de_vuelta(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=abrir-dialogo]").click()
        p.locator("#avisos-dialogo [data-caso=bien-dialogo]").click()
        dentro = p.locator("#avisos-dialogo > .dm-toasts > .dm-toast")
        dentro.wait_for()
        self.assertTrue(dentro.is_visible())
        p.keyboard.press("Escape")
        p.locator("body > .dm-toasts > .dm-toast[data-tono=bien]").wait_for()
        self.assertEqual(p.locator("#avisos-dialogo .dm-toast").count(), 0)

    def test_caso_largo_no_desborda(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 800})
            p = self.abrir_pagina()
            aviso = self.avisar(p, p.locator("[data-caso=largo]").get_attribute("data-texto"), "error")
            aviso.wait_for()
            medida = aviso.evaluate(
                """(a) => { const r = a.getBoundingClientRect();
                return {izq: r.left, der: innerWidth - r.right, sobra: a.scrollWidth - a.clientWidth,
                        pagina: document.documentElement.scrollWidth - innerWidth}; }"""
            )
            self.assertGreaterEqual(medida["izq"], 7.5, (ancho, medida))
            self.assertGreaterEqual(medida["der"], 7.5, (ancho, medida))
            self.assertLessEqual(medida["sobra"], 0, (ancho, medida))
            self.assertLessEqual(medida["pagina"], 0, (ancho, medida))

    def test_movimiento_a_media_transicion_y_vecinos_quietos(self):
        """Entrada y salida alargadas a 2 s: a media transición la opacidad está entre 0 y 1 y el aviso viene subiendo;
        al salir uno, el de arriba baja de a poco (sin salto) y su x no cambia."""
        p = self.abrir_pagina()
        primero = self.avisar(p, "Primero", "error")
        segundo = self.avisar(p, "Segundo", "error")
        sin_animaciones = "() => document.getAnimations().length === 0"
        p.wait_for_function(sin_animaciones)
        reposo = segundo.evaluate(ESTILO)
        self.assertEqual(reposo["duraciones"], "0.22s, 0.22s")
        self.assertEqual((reposo["opacidad"], reposo["transform"]), (1, "none"))
        p.add_style_tag(content=ALARGAR)
        tercero = self.avisar(p, "Tercero", "error")
        # Congelado a media entrada, solo el aviso nuevo: con «body», cualquier otra animación de la página resolvía la
        # espera aunque el aviso no animara.
        congelar(p, f".dm-toast[data-prueba='{tercero.get_attribute('data-prueba')}']")
        medio = tercero.evaluate(ESTILO)
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        self.assertNotEqual(medio["transform"], "none", "la entrada no sube")
        captura(p, "avisos-entrada-medio.png")
        terminar(p)
        p.wait_for_function(sin_animaciones)
        # Sale el de en medio: el de arriba baja de a poco hacia su lugar nuevo, no de golpe.
        antes = primero.evaluate(ESTILO)
        # nucleo.js quita el aviso a la duración real (150 ms) + 100 ms aunque la salida se alargue, y entonces el de
        # arriba salta a su lugar. Clic, congelado de la salida a 100 ms y medición van en una sola tarea de la página:
        # ningún reloj de pared entra entre el clic y la medición.
        salida = f".dm-toast[data-prueba='{segundo.get_attribute('data-prueba')}']"
        # Se congela solo el aviso que sale (el vecino no tiene transición propia: baja porque el que sale encoge).
        a_medias = congelar_en(
            p,
            salida,
            100,
            antes=f"() => document.querySelector(\"{salida} .dm-toast-x\").click()",
            leer=f"""() => {{
              if (!document.querySelector("{salida}").getAnimations().length) throw new Error('la salida no animó');
              const e = document.querySelector(".dm-toast[data-prueba='{primero.get_attribute('data-prueba')}']");
              const c = getComputedStyle(e), r = e.getBoundingClientRect();
              return {{opacidad: +c.opacity, transform: c.transform, duraciones: c.transitionDuration, y: r.y, x: r.x}};
            }}""",
        )
        captura(p, "avisos-salida-medio.png")
        segundo.wait_for(state="detached")
        despues = primero.evaluate(ESTILO)
        self.assertEqual(antes["x"], despues["x"], "el vecino se movió de lado")
        self.assertLess(antes["y"], a_medias["y"], (antes, a_medias, despues))
        self.assertLess(a_medias["y"], despues["y"], (antes, a_medias, despues))

    def test_movimiento_reducido(self):
        """Con movimiento reducido el aviso entra solo con opacidad: sin subir, aunque la transición se alargue."""
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        p.add_style_tag(content=ALARGAR)
        aviso = self.avisar(p, "Guardado")
        p.wait_for_timeout(300)
        medio = aviso.evaluate(ESTILO)
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        self.assertEqual(medio["transform"], "none", "con movimiento reducido el aviso no debe subir")

    def test_toque(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/avisos/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator("[data-caso=bien]").tap()
            aviso = p.locator("body > .dm-toasts > .dm-toast")
            aviso.wait_for()
            caja = aviso.bounding_box()
            self.assertAlmostEqual(caja["x"], 8, delta=0.5)  # en el teléfono, a lo ancho con 8 px por lado
            self.assertAlmostEqual(caja["width"], 390 - 16, delta=0.5)
            x = aviso.locator(".dm-toast-x").bounding_box()
            self.assertGreaterEqual(min(x["width"], x["height"]), 28)
            aviso.locator(".dm-toast-x").tap()
            aviso.wait_for(state="detached")
        finally:
            contexto.close()

    def test_x_se_toca_en_44_px_sin_cambiar_su_aspecto(self):
        """Catálogo, Límites, 2026-11-26: la × medía 28 px de área de toque, debajo de los 44 px táctiles."""
        p = self.abrir_pagina()
        aviso = self.avisar(p, "Guardado")
        x = aviso.locator(".dm-toast-x")
        p.wait_for_timeout(500)  # que termine la entrada
        caja = x.bounding_box()
        self.assertEqual((round(caja["width"]), round(caja["height"])), (28, 28), "la × cambió de tamaño visible")
        centro = (caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2)
        punta = "([x, y]) => { const e = document.elementFromPoint(x, y); return !!e && !!e.closest('.dm-toast-x'); }"
        # A la derecha el aviso solo deja 6 px de borde: el área son 44 px en total, 10 a la izquierda de la × y 6 a la derecha.
        for dx, dy in ((19, 0), (-23, 0), (0, 21), (0, -21)):
            self.assertTrue(p.evaluate(punta, [centro[0] + dx, centro[1] + dy]), (dx, dy, "fuera de los 44 px"))
        for dx, dy in ((-25, 0), (0, 23), (0, -23)):
            self.assertFalse(p.evaluate(punta, [centro[0] + dx, centro[1] + dy]), (dx, dy, "el área pasa de 44 px"))

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas(preparar=lambda p: p.locator("[data-caso=bien]").click())), 3)
