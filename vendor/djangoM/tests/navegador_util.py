"""Ayudas de las pruebas en navegador de tests/ (sobre djangom.pruebas.navegador.EnNavegador)."""

import re
from datetime import datetime, timedelta
from pathlib import Path


class Retener:
    """Detiene las peticiones `metodo` cuya URL empata con `patron` hasta `soltar()`: deja ver la página mientras
    espera la respuesta, que el servidor local da en milisegundos."""

    def __init__(self, pagina, patron: str, metodo: str = "POST"):
        self.pagina, self.patron, self.retenidas = pagina, re.compile(patron), []

        def al_pedir(ruta):
            if ruta.request.method == metodo:
                self.retenidas.append(ruta)
            else:
                ruta.continue_()

        self._al_pedir = al_pedir
        pagina.route(self.patron, al_pedir)

    def esperar(self, ms: int = 5000) -> bool:
        for _ in range(ms // 20):
            if self.retenidas:
                return True
            self.pagina.wait_for_timeout(20)
        return bool(self.retenidas)

    def soltar(self):
        """Deja seguir lo retenido y deja de retener."""
        for ruta in self.retenidas:
            ruta.continue_()
        self.retenidas.clear()
        self.pagina.unroute(self.patron, self._al_pedir)


def capturar(prueba, ruta: str, ancho: int, salida: Path, alto: int = 1300) -> Path:
    """Captura `ruta` a `ancho` × `alto` px en una página nueva de la prueba (con su sesión) y la guarda en `salida`."""
    pagina = prueba.nueva_pagina()
    try:
        pagina.set_viewport_size({"width": ancho, "height": alto})
        pagina.goto(prueba.live_server_url + ruta, wait_until="load")
        pagina.wait_for_timeout(800)  # fuentes, transiciones de entrada y lo que se pinta tras el arranque
        pagina.screenshot(path=str(salida))
    finally:
        pagina.close()
    prueba.assertTrue(Path(salida).exists())
    return Path(salida)


# Congelado de animaciones. Solo cuentan las finitas del elemento y sus descendientes (`getAnimations({subtree})`):
# una infinita (spinner, pulso) ni adelanta ni bloquea la espera, y no se puede terminar. Se pausan y se les fija el
# `currentTime`, así la captura es determinista y no depende de cuánto tarde el runner entre el gesto y la lectura.
# `antes` y `leer` corren en la misma tarea de la página que el congelado: ningún reloj de pared entra entre el gesto
# (un clic) y la medición.
_CONGELAR_JS = """async ([selector, modo, valor, tope, antes, leer]) => {
  const raiz = () => document.querySelector(selector);
  const vivas = () => {
    const el = raiz();
    return el ? el.getAnimations({subtree: true}).filter((a) => {
      const t = a.effect.getComputedTiming();
      return t.endTime !== Infinity && a.playState !== 'finished' && a.currentTime !== null;
    }) : [];
  };
  if (antes) (0, eval)(antes)(raiz());
  let todas = vivas();
  const limite = performance.now() + tope;
  while (!todas.length && performance.now() < limite) {
    await new Promise((r) => requestAnimationFrame(r));
    todas = vivas();
  }
  if (!todas.length) return null;
  todas.forEach((a) => {
    const t = a.effect.getComputedTiming();
    a.pause();
    a.currentTime = modo === 'fraccion' ? t.delay + valor * t.activeDuration : valor;
  });
  return {n: todas.length, leido: leer ? (0, eval)(leer)(raiz()) : null};
}"""
_TERMINAR_JS = """(selector) => {
  const el = selector ? document.querySelector(selector) : null;
  const todas = el ? el.getAnimations({subtree: true}) : document.getAnimations();
  const finitas = todas.filter((a) => a.effect.getComputedTiming().endTime !== Infinity);
  finitas.forEach((a) => a.finish());
  return finitas.length;
}"""


def _congelar(pagina, selector, modo, valor, tope_ms, antes, leer):
    res = pagina.evaluate(_CONGELAR_JS, [selector, modo, valor, tope_ms, antes, leer])
    if res is None:
        raise AssertionError(
            f"el elemento {selector} no animó en {tope_ms} ms: no hay animaciones finitas que congelar"
        )
    return res["leido"] if leer else res["n"]


def congelar(pagina, selector, fraccion=0.5, tope_ms=5000, antes=None, leer=None):
    """Espera a que `selector` (o un descendiente) tenga animaciones finitas, las pausa en `fraccion` de su fase activa
    (`currentTime = retraso + fraccion × duración activa`, así la media marcha nunca cae dentro del retraso) y devuelve
    cuántas congeló. Sin animaciones tras `tope_ms`, falla con un mensaje
    legible. `antes`: función JS `(el) => …` que corre antes de mirar (el gesto); `leer`: `(el) => …` que corre ya
    congelado, en la misma tarea, y cuyo resultado se devuelve en vez del conteo."""
    return _congelar(pagina, selector, "fraccion", fraccion, tope_ms, antes, leer)


def congelar_en(pagina, selector, ms, tope_ms=5000, antes=None, leer=None):
    """Como `congelar`, pero fija `currentTime = ms` absoluto: para las pruebas que comprueban un retraso o un orden
    (el instante importa, no la fracción). Se puede llamar otra vez sobre lo ya pausado para mover el instante."""
    return _congelar(pagina, selector, "ms", ms, tope_ms, antes, leer)


def terminar(pagina, selector=None):
    """`finish()` de las animaciones finitas del elemento (o de la página) y devuelve cuántas: lleva la transición a su
    destino sin reloj de pared. Las infinitas se saltan."""
    return pagina.evaluate(_TERMINAR_JS, selector)


RAIZ_FUENTES = Path(__file__).resolve().parent.parent / "src" / "djangom"


def constante_js(archivo: str, nombre: str) -> int:
    """Valor numérico de `const NOMBRE = N;` en un script de src/djangom: la prueba deriva la pausa del componente
    en vez de copiarla."""
    texto = (RAIZ_FUENTES / archivo).read_text(encoding="utf-8")
    return int(re.search(rf"\b{nombre}\s*=\s*(\d+)", texto).group(1))


CONTAR_ENVIOS = """() => { window.__envios = 0;
  document.addEventListener('submit', () => { window.__envios += 1; }, true); }"""


def congelar_reloj(pagina):
    """Reloj de la página parado (setTimeout, Date, rAF): solo avanza con `pagina.clock.run_for(ms)`. Cuenta los
    `submit` en `window.__envios`, señal positiva de que el momento pasó sin que se enviara nada.

    Como también falsea `requestAnimationFrame`, en la misma página no se llama después a `movimiento_reducido` (espera
    con `wait_for_function`, que sondea por rAF) ni a `congelar`/`congelar_en` (esperan cuadros con rAF): se cuelgan
    hasta su tope."""
    ahora = datetime.now()
    pagina.clock.install(time=ahora)
    pagina.clock.pause_at(ahora + timedelta(seconds=1))
    pagina.evaluate(CONTAR_ENVIOS)


def movimiento_reducido(pagina, valor="reduce"):
    """Emula `prefers-reduced-motion` y fuerza el recálculo de estilos antes de seguir. Sin el recálculo, un gesto que
    llega en la misma tarea toma como estilo previo el de antes de emular y la transición no nace: en el CI Linux el
    cajón con movimiento reducido salía de golpe con opacidad 1 (comprobado: sin recálculo, `getAnimations()` vacío)."""
    pagina.emulate_media(reduced_motion=valor)
    pagina.wait_for_function(
        "(v) => matchMedia(`(prefers-reduced-motion: ${v})`).matches && document.documentElement.offsetHeight >= 0",
        arg=valor,
    )


ELIPSIS = """async ([png, margen]) => {
  const img = new Image();
  img.src = 'data:image/png;base64,' + png;
  await img.decode();
  const lienzo = document.createElement('canvas');
  lienzo.width = img.width; lienzo.height = img.height;
  const ctx = lienzo.getContext('2d');
  ctx.drawImage(img, 0, 0);
  const w = img.width, h = img.height, y0 = Math.floor(h * 0.3), y1 = Math.ceil(h * 0.7);
  const fondo = [...ctx.getImageData(w - 2, Math.floor(h / 2), 1, 1).data];
  const distintos = (x0, x1) => {
    const d = ctx.getImageData(x0, y0, x1 - x0, y1 - y0).data;
    let n = 0;
    for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - fondo[0]) + Math.abs(d[i + 1] - fondo[1]) + Math.abs(d[i + 2] - fondo[2]) > 60) n++;
    return n;
  };
  return {relleno: distintos(w - margen, w - 1), texto: distintos(Math.max(0, w - margen - 24), w - margen - 2)};
}"""


def texto_pintado_en_el_relleno(pagina, selector: str, margen: int = 6) -> dict:
    """Pinta el elemento y cuenta los píxeles de texto en sus últimos `margen` px (el relleno derecho, que el texto no
    toca si cortó con «…») y en los 24 px anteriores (que sí llevan texto). `text-overflow` no se ve en el DOM: el
    estilo calculado dice «ellipsis» aunque no se aplique, y un texto que sigue hasta el borde lo delata."""
    import base64

    png = pagina.locator(selector).first.screenshot()
    return pagina.evaluate(ELIPSIS, [base64.b64encode(png).decode(), margen])
