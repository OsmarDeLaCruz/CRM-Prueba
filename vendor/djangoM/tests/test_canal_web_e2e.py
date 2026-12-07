"""El widget en Chromium de verdad (Playwright), dentro de una página de otro origen con CSP estricta: XSS, CSP y CORS
como los aplica un navegador. `DJANGOM_NAVEGADOR=1 uv run python runtests.py tests.test_canal_web_e2e`; con
DJANGOM_CAPTURAS=<carpeta>, además las capturas a 1200, 390 y 320 px.

El sitio se sirve desde `localhost` y la API desde `127.0.0.1`: para el navegador son orígenes distintos."""

import os
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings

from djangom.bandeja.models import Bandeja
from djangom.pruebas.navegador import EnNavegador
from tests import canal_web_urls
from tests.canal_web_urls import NOTA, PNG, TRAMPA

CARPETA = os.environ.get("DJANGOM_CAPTURAS", "")
AJUSTES = {"BANDEJA_EN_LINEA": True, "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"], "CANAL_WEB_SONDEO_SEGUNDOS": 1}


# Antes que cualquier guion de la página (Playwright lo inyecta sin pasar por la CSP del sitio): anota con qué modo pidió
# el widget su Shadow DOM y lo abre, para que Playwright llegue a sus controles como la persona (el cerrado solo lo
# esconde de los guiones del sitio); junta las violaciones de CSP y lo que se ofrece a descargar.
INSTRUMENTO = """
(() => {
  const original = Element.prototype.attachShadow;
  window.pruebaModos = [];
  Element.prototype.attachShadow = function (opciones) {
    window.pruebaModos.push(opciones && opciones.mode);
    return original.call(this, { ...opciones, mode: "open" });
  };
  window.pruebaViolaciones = [];
  document.addEventListener("securitypolicyviolation", (e) => {
    window.pruebaViolaciones.push(e.effectiveDirective + " " + e.blockedURI);
  });
  window.pruebaDescargas = [];
  const crearUrl = URL.createObjectURL;
  URL.createObjectURL = function (datos) {
    window.pruebaDescargas.push({ tipo: datos.type, tamano: datos.size });
    return crearUrl.call(URL, datos);
  };
})();
"""
# Lo que se recupera con la ficha guardada, como al volver a la página. Si el envío se fue con otra ficha, no aparece.
RECUPERAR = """async () => {
  const llave = Object.keys(localStorage).find((k) => k.startsWith("dm-canal-web:"));
  const r = await fetch(llave.replace("dm-canal-web:", "") + "mensajes/", {
    headers: { Authorization: "Bearer " + localStorage.getItem(llave) },
  });
  return (await r.json()).mensajes.map((m) => m.cuerpo);
}"""


@override_settings(ROOT_URLCONF="tests.canal_web_urls", DJANGOM=AJUSTES, ALLOWED_HOSTS=["*"])
class WidgetEnNavegador(EnNavegador):
    # El 413 del envío de más de 4000 caracteres y el CORS que niega el origen no permitido son a propósito.
    tolerar = (
        r"Failed to load resource: the server responded with a status of 413",
        r"blocked by CORS policy",
        r"Failed to load resource: net::ERR_FAILED",
    )

    def setUp(self):
        super().setUp()
        cache.clear()
        self.puerto = self.live_server_url.rsplit(":", 1)[1]
        self.sitio = f"http://localhost:{self.puerto}"
        self.api = f"http://127.0.0.1:{self.puerto}"
        self.bandeja = Bandeja.objects.create(
            nombre="Sitio", canal="web", config={"origenes": [self.sitio], "adjuntos": True}
        )
        canal_web_urls.ESTADO.update(api=self.api)
        canal_web_urls.ESTADO["agente"] = get_user_model().objects.create_superuser("ana", password="x")
        self.contexto.add_init_script(INSTRUMENTO)

    def _abrir(self, url: str, pagina=None):
        p = pagina or self.pagina
        p.goto(url, wait_until="load")
        self.assertEqual(p.evaluate("() => window.pruebaModos"), ["closed"], "el widget pide su Shadow DOM cerrado")
        p.locator(".lanzador").click()
        return p

    def _mandar(self, p, texto: str):
        area = p.locator(".panel textarea")
        area.fill(texto)
        p.locator(".panel button[type=submit]").click()
        p.wait_for_function("(a) => a.value === ''", arg=area.element_handle())

    def test_xss_csp_y_nota_interna(self):
        p = self._abrir(f"{self.sitio}/sitio/{self.bandeja.pk}/")
        self._mandar(p, "<img src=x onerror=\"window.__xss='visitante'\"><script>window.__xss='s'</script>")
        p.locator(".panel input[type=email]").fill("")
        self.client.post("/sitio/responder/")  # el agente contesta con HTML, un archivo y una nota interna
        p.locator(".burbuja[data-de=equipo]").first.wait_for()
        p.locator(".panel input[type=file]").set_input_files(
            files=[{"name": "foto.png", "mimeType": "image/png", "buffer": PNG}]
        )
        p.locator(".archivo", has_text="foto.png").first.wait_for()
        with p.expect_download():
            p.locator(".burbuja[data-de=equipo] .archivo").first.click()
        recuperados = p.evaluate(RECUPERAR)

        self.assertIsNone(p.evaluate("() => window.__xss || null"), "corrió código inyectado")
        self.assertEqual((p.locator(".panel img").count(), p.locator(".panel script").count()), (0, 0))
        self.assertEqual(p.locator(".titulo").text_content(), "<img src=x onerror=\"window.__xss='titulo'\">Atención")
        burbujas = "".join(p.locator(".burbuja").all_text_contents())
        self.assertIn(TRAMPA, burbujas)
        self.assertIn("<img src=x onerror=\"window.__xss='visitante'\">", burbujas)
        self.assertIn("foto.png", p.locator(".archivo").all_text_contents())
        descargas = p.evaluate("() => window.pruebaDescargas")
        self.assertEqual(descargas[0]["tipo"], "image/png")
        self.assertTrue(descargas[0]["tamano"] > 0)
        self.assertNotIn(NOTA, burbujas)
        self.assertEqual(p.evaluate("() => window.pruebaViolaciones"), [], "la CSP del sitio bloqueó algo del widget")
        estilo = "(el, prop) => getComputedStyle(el)[prop]"
        self.assertEqual(p.locator(".panel").evaluate(estilo, "position"), "fixed", "la hoja construida no aplicó")
        self.assertEqual(p.locator(".lanzador").evaluate(estilo, "backgroundColor"), "rgb(18, 52, 86)")
        self.assertEqual(p.locator(".aviso").text_content(), "")
        self.assertIn(TRAMPA, recuperados, "el mensaje se fue con otra ficha que la guardada")
        self.assertTrue(any("window.__xss='visitante'" in c for c in recuperados))

    def test_el_sondeo_no_borra_el_aviso_de_un_envio_rechazado(self):
        p = self._abrir(f"{self.sitio}/sitio/{self.bandeja.pk}/")
        area = p.locator(".panel textarea")
        area.wait_for()
        # El maxlength del campo no deja teclear más de 4000: se pone el valor como lo haría un pegado de otro guion.
        area.evaluate("(a) => { a.value = 'x'.repeat(4001); }")
        p.locator(".panel button[type=submit]").click()
        aviso = p.locator(".aviso")
        p.wait_for_function("(a) => a.textContent", arg=aviso.element_handle())
        p.wait_for_timeout(2500)  # más que el sondeo (1 s)
        self.assertIn("4000", aviso.text_content())

    def test_el_navegador_no_lee_un_origen_no_permitido(self):
        """La página está en 127.0.0.1 y la API en localhost: es otro origen, y no está en la lista."""
        permitida = Bandeja.objects.create(nombre="Otra", canal="web", config={"origenes": ["https://otro.example"]})
        p = self._abrir(f"{self.api}/sitio/{permitida.pk}/?api={self.sitio}")
        aviso = p.locator(".aviso")
        p.wait_for_function("(a) => a.textContent", arg=aviso.element_handle(), timeout=15000)
        self.assertTrue(aviso.text_content())
        self.assertEqual(p.evaluate("() => Object.keys(localStorage).filter((k) => k.startsWith('dm-canal-web:'))"), [])

    @skipUnless(CARPETA, "sin DJANGOM_CAPTURAS")
    def test_capturas(self):
        for ancho in (1200, 390, 320):
            # Un visitante nuevo por captura: la conversación guardada de la anterior no se mezcla.
            self.contexto.clear_cookies()
            p = self.nueva_pagina()
            p.set_viewport_size({"width": ancho, "height": 760})
            p.goto(f"{self.sitio}/sitio/{self.bandeja.pk}/")
            p.evaluate("() => localStorage.clear()")
            self._abrir(f"{self.sitio}/sitio/{self.bandeja.pk}/", pagina=p)
            self._mandar(
                p, "Hola, quiero informes sobre un pedido grande, con varias líneas de texto para ver cómo parte."
            )
            p.wait_for_timeout(600)
            salida = Path(CARPETA) / f"widget-{ancho}.png"
            p.screenshot(path=str(salida))
            p.close()
            self.assertTrue(salida.exists())
