"""djangom.ui en Chromium: el riel con ratón y con toque, y la tabla compacta en el teléfono (MaxiFum, 2026-11-15).

Con DJANGOM_CAPTURAS=<carpeta>, además deja capturas a 320, 390 y 1200 px de lo que revisa.
"""

import os

from django.test import override_settings

from djangom.pruebas import navegador
from tests.navegador_util import movimiento_reducido

CERRADO = "inset(0px 168px 0px 0px)"
ABIERTO = "inset(0px -40px 0px 0px)"
RIEL = "/muestra/riel/"
EN_EL_ICONO = {"x": 24, "y": 16}


def clip(pagina) -> str:
    return pagina.evaluate("() => getComputedStyle(document.querySelector('.dm-riel')).clipPath")


@override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
class RielTests(navegador.EnNavegador):
    """MaxiFum, 2026-11-15: en iPad horizontal (más de 900 px) el riel se quedaba abierto tras tocar un ícono: el toque
    deja :hover pegado. El :hover abre solo con (hover: hover) and (pointer: fine); el teclado lo abre siempre."""

    def test_con_raton_abre_igual_sin_mover_nada(self):
        p = self.abrir(RIEL)
        movimiento_reducido(p, "reduce")
        # En el CI el ratón arranca en (0, 0), encima del riel: se aparta antes de medir el reposo.
        p.mouse.move(900, 400)
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{CERRADO}'")
        icono = p.locator(".dm-riel li a").first
        antes = (icono.bounding_box()["x"], p.locator(".dm-riel").bounding_box(), p.locator("main").bounding_box()["x"])
        icono.hover(position=EN_EL_ICONO)  # cerrado solo se ven 72 px: el centro del enlace está tapado
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{ABIERTO}'")
        despues = (
            icono.bounding_box()["x"],
            p.locator(".dm-riel").bounding_box(),
            p.locator("main").bounding_box()["x"],
        )
        self.assertEqual(antes, despues)  # abre recortando: ni ancho ni posición cambian
        p.mouse.move(900, 400)
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{CERRADO}'")

    def test_con_teclado_abre_siempre(self):
        p = self.abrir(RIEL)
        movimiento_reducido(p, "reduce")
        p.keyboard.press("Tab")
        for _ in range(4):
            if p.evaluate("() => !!document.activeElement.closest('.dm-riel')"):
                break
            p.keyboard.press("Tab")
        # Con movimiento reducido el recorte no se anima, pero conserva la pausa de 80 ms (riel.css).
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{ABIERTO}'")

    def test_tocar_en_tableta_no_lo_deja_abierto(self):
        contexto = self.navegador.new_context(
            viewport={"width": 1180, "height": 820}, has_touch=True, is_mobile=True, reduced_motion="reduce"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + RIEL)
            self.assertEqual(self.esperar_arranque(p), [])
            medios = p.evaluate("() => [innerWidth, matchMedia('(hover: hover) and (pointer: fine)').matches]")
            self.assertGreaterEqual(medios[0], 900)
            self.assertFalse(medios[1], "el contexto táctil no se emuló")
            # Tocar un ícono sin cambiar de documento, como con hx-boost: en iPad el :hover queda pegado tras el toque.
            p.evaluate("() => document.querySelector('.dm-riel').addEventListener('click', (e) => e.preventDefault())")
            p.locator('.dm-riel li a[href="/muestra/riel/"]').tap(position=EN_EL_ICONO)
            p.wait_for_timeout(150)
            self.assertEqual(clip(p), CERRADO)
            # Y uno que recarga la página.
            p.evaluate("() => location.reload()")
            p.wait_for_load_state("load")
            p.locator('.dm-riel li a[href="/muestra/riel/"]').tap(position=EN_EL_ICONO)
            p.wait_for_timeout(150)
            self.assertEqual(clip(p), CERRADO)
            capturar(p, "riel-tableta-1180")
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            self.abrir(RIEL)
            capturar(self.pagina, f"riel-{ancho}")


FILAS = """
<tr data-caso="vacia"><td data-movil="meta">
    </td><td data-movil="titulo"><a href="#">Meta vacía al inicio</a></td><td data-movil="meta">B-0001</td>
  <td data-movil="meta">C-0001</td><td data-movil="cifra">$10.00</td></tr>
<tr data-caso="envuelve"><td data-movil="titulo"><a href="#">Metas que envuelven</a></td>
  <td data-movil="meta">Responsable con nombre largo</td><td data-movil="meta">Sucursal Centro Histórico</td>
  <td data-movil="meta">
    </td><td data-movil="meta">Ruta norte de los martes</td><td data-movil="meta">Prioridad alta</td></tr>
"""

# Cada meta visible: ¿empieza renglón? y su ::before. Ninguna al inicio de renglón lleva «·»; las demás sí.
REVISAR = """(tr) => { const filas = []; let previa = null;
  for (const m of tr.querySelectorAll('[data-movil="meta"]')) {
    if (!m.getClientRects().length) { filas.push({oculta: true}); continue; }
    const r = m.getBoundingClientRect(), rango = document.createRange();
    rango.selectNodeContents(m);
    filas.push({texto: m.textContent.trim(), x: Math.round(rango.getClientRects()[0].left), inicio: !previa || r.top >= previa.top + previa.height / 2,
                punto: (({content, visibility}) => content !== 'none' && visibility !== 'hidden')(getComputedStyle(m, '::before'))});
    previa = r; }
  return filas; }"""


@override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
class TablaCompactaTests(navegador.EnNavegador):
    """MaxiFum, 2026-11-15: en la tabla compacta del teléfono el «·» de [data-movil="meta"] quedaba suelto al inicio de
    renglón cuando una meta solo traía los espacios de un {% if %} o cuando las meta envolvían."""

    ancho = 390

    def preparar(self):
        p = self.abrir("/muestra/")
        p.evaluate(
            """(filas) => { const tbody = document.querySelector('.dm-tabla[data-compacta] tbody');
            tbody.insertAdjacentHTML('beforeend', filas);
            tbody.dispatchEvent(new CustomEvent('htmx:load', {bubbles: true})); }""",
            FILAS,
        )
        return p

    def revisar(self, p, caso):
        return p.locator(f'tr[data-caso="{caso}"]').evaluate(REVISAR)

    def test_meta_vacia_no_deja_punto_suelto(self):
        p = self.preparar()
        metas = self.revisar(p, "vacia")
        self.assertEqual(metas[0], {"oculta": True})
        self.assertEqual([(m["texto"], m["punto"]) for m in metas[1:]], [("B-0001", False), ("C-0001", True)])

    def test_al_envolver_ningun_renglon_empieza_con_punto(self):
        p = self.preparar()
        for ancho in (320, 390):
            p.set_viewport_size({"width": ancho, "height": 900})
            p.wait_for_timeout(100)  # el ResizeObserver mide en el cuadro siguiente
            metas = [m for m in self.revisar(p, "envuelve") if not m.get("oculta")]
            self.assertGreater(sum(m["inicio"] for m in metas), 1, "las meta no envolvieron")
            for m in metas:
                self.assertEqual(m["punto"], not m["inicio"], (ancho, m))
            # Todo renglón empieza en la misma x: el «·» guardado de una meta que no debe subir no la sangra.
            self.assertEqual({m["x"] for m in metas if m["inicio"]}, {metas[0]["x"]}, (ancho, metas))

    def test_el_caso_normal_sigue_igual(self):
        p = self.preparar()
        metas = p.locator(".dm-tabla[data-compacta] tbody tr").first.evaluate(REVISAR)
        self.assertEqual([(m["texto"], m["punto"]) for m in metas], [("A-0001", False), ("02/10/2026", True)])
        for ancho in (320, 390, 1200):
            p.set_viewport_size({"width": ancho, "height": 900})
            p.wait_for_timeout(100)
            tabla = p.locator(".dm-tabla[data-compacta]")
            tabla.scroll_into_view_if_needed()
            if os.environ.get("DJANGOM_CAPTURAS"):
                tabla.screenshot(path=os.path.join(os.environ["DJANGOM_CAPTURAS"], f"tabla-compacta-{ancho}.png"))


def capturar(pagina, nombre: str) -> None:
    carpeta = os.environ.get("DJANGOM_CAPTURAS")
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
        pagina.screenshot(path=os.path.join(carpeta, f"{nombre}.png"), full_page=True)
