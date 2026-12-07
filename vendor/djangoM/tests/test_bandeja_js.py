"""bandeja.js en Chromium con Playwright (DJANGOM_NAVEGADOR=1).

Límite de PROJECT_STATUS («`bandeja.js` sin prueba en navegador»): el JS de la conversación solo se había visto como
HTML del servidor. Lo que cuidan: arranca sin errores, un entrante nuevo se pinta sin recargar por SSE y, sin SSE, por
sondeo, y lo escrito en la respuesta sigue ahí tras el repintado (el formulario vive fuera de la región).
"""

import time

from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.test import override_settings

from djangom import permisos
from djangom.bandeja import canales
from djangom.bandeja.models import Bandeja, Cambio, Conversacion, Direccion, IdentidadDeCanal, Mensaje
from djangom.permisos import registro
from djangom.pruebas.navegador import EnNavegador
from tests.bandeja_base import AJUSTES, CanalDoble

User = get_user_model()
REGION = "[data-bandeja-region]"
TIEMPO_REAL = {**AJUSTES, "BANDEJA_SSE_SEGUNDOS": 0.2, "BANDEJA_SSE_MAX_SEGUNDOS": 3}

# Cuenta los repintados (fetch con cabecera `HX-Request`) que ya resolvieron en la página, para que la prueba espere el
# evento y no un reloj. El contador sube antes de que el código de bandeja.js siga con su respuesta.
CONTAR_FETCH = """() => {
  const original = window.fetch;
  window.__fetch = { repintados: 0 };
  window.fetch = async function (url, opciones) {
    const hx = !!(opciones && opciones.headers && opciones.headers['HX-Request']);
    try { return await original.apply(this, arguments); }
    finally { if (hx) window.__fetch.repintados++; }
  };
}"""
# Cede el hilo de la página varias veces: lo que bandeja.js haga con una respuesta ya llegada (leer el cuerpo, pintar)
# ocurre en esas tareas, antes de que se compruebe «la región no cambió».
CEDER = "() => new Promise((listo) => { let n = 10; const paso = () => (--n ? setTimeout(paso) : listo()); paso(); })"


def con_reintento(escribir, tope=5.0):
    """La base de pruebas es SQLite en memoria con caché compartida: una escritura desde el hilo de la prueba que
    coincide con una lectura del servidor en vivo (SSE cada 0.2 s, sondeo cada 1 s) da «table is locked» sin esperar.
    Es del arnés, no del componente (en Postgres no bloquea). Se reintenta solo ese error, con un tope corto; cada
    escritura falla entera, así que repetirla no deja nada a medias."""
    limite = time.monotonic() + tope
    while True:
        try:
            return escribir()
        except OperationalError as error:
            if "locked" not in str(error) or time.monotonic() > limite:
                raise
            time.sleep(0.02)


class BandejaEnNavegador(EnNavegador):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("b_agente", "Agente", {"bandeja": "editar", "contactos": "ver"})
        canales.registrar(CanalDoble)
        cls.addClassCleanup(canales.quitar, CanalDoble.slug)
        super().setUpClass()

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        self.ana = User.objects.create_user("ana", password="x")
        permisos.asignar_rol(self.ana, "b_agente")
        self.bandeja = Bandeja.objects.create(nombre="Ventas", canal="doble", credencial="doble")
        self.bandeja.agentes.add(self.ana)
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="persona-1")
        self.c = Conversacion.objects.create(bandeja=self.bandeja, identidad=identidad)
        self.entra("Primer mensaje")

    def entra(self, texto):
        con_reintento(lambda: Mensaje.objects.create(
            bandeja=self.bandeja, conversacion=self.c, direccion=Direccion.ENTRANTE, cuerpo=texto))  # fmt: skip
        con_reintento(lambda: Cambio.anotar(self.c, "mensaje"))

    def recorrido(self):
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        region = pagina.locator(REGION)
        self.assertIn("Primer mensaje", region.inner_text())
        pagina.fill("#dm-bandeja-texto", "Lo que va escribiendo")
        pagina.evaluate("() => { window.__sinRecargar = true; }")
        self.entra("Llegó sin recargar")
        region.get_by_text("Llegó sin recargar").wait_for()
        self.assertTrue(pagina.evaluate("() => window.__sinRecargar === true"), "la página se recargó")
        self.assertEqual(pagina.input_value("#dm-bandeja-texto"), "Lo que va escribiendo")
        return pagina

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", DJANGOM={**TIEMPO_REAL, "BANDEJA_SONDEO_SEGUNDOS": 600})
    def test_por_sse_pinta_el_entrante_sin_recargar(self):
        sondeos = []
        self.pagina.on("request", lambda p: sondeos.append(p.url) if "/cambios" in p.url else None)
        self.recorrido()
        self.assertEqual(sondeos, [], "repintó el sondeo, no el SSE")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SSE": False, "BANDEJA_SONDEO_SEGUNDOS": 1})  # fmt: skip
    def test_sin_sse_repinta_por_sondeo(self):
        pagina = self.recorrido()
        self.assertEqual(pagina.get_attribute("[data-bandeja-cambios]", "data-bandeja-sse"), "")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SSE": False, "BANDEJA_SONDEO_SEGUNDOS": 1})  # fmt: skip
    def test_sin_red_no_truena_y_al_volver_se_pone_al_dia(self):
        """Consejo sobre bandeja.js: una falla de red dejaba promesas sin atrapar, un 200 sin `cambios` tronaba el sondeo,
        y un repintado fallido dejaba la región vieja para siempre porque el cursor ya había avanzado."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        region = pagina.locator(REGION)

        cortados, sin_cambios = [], []

        def cortar(ruta):
            cortados.append(ruta.request.url)
            ruta.abort()

        def responder_sin_cambios(ruta):
            sin_cambios.append(ruta.request.url)
            ruta.fulfill(status=200, json={"ok": True})

        def esperar_peticiones(lista, cuantas):
            for _ in range(300):
                if len(lista) >= cuantas:
                    return
                pagina.wait_for_timeout(50)
            self.fail(f"el sondeo no llegó a {cuantas} peticiones: {lista}")

        # Dos sondeos cortados seguidos (el segundo solo sale cuando el primero ya falló) y luego dos con un 200 sin
        # `cambios` (igual: el segundo sale cuando el primero ya se procesó), en vez de dejar correr 2.5 y 1.5 s.
        pagina.route("**/bandeja/cambios/**", cortar)
        self.entra("Durante el corte")
        esperar_peticiones(cortados, 2)
        pagina.unroute("**/bandeja/cambios/**", cortar)
        region.get_by_text("Durante el corte").wait_for()

        pagina.route("**/bandeja/cambios/**", responder_sin_cambios)
        esperar_peticiones(sin_cambios, 2)
        pagina.unroute("**/bandeja/cambios/**", responder_sin_cambios)

        repintados = []

        def sin_repintado(ruta):
            if ruta.request.headers.get("hx-request"):
                repintados.append(ruta.request.url)
                ruta.abort()
            else:
                ruta.continue_()

        conversacion = f"**/bandeja/{self.c.pk}/"
        pagina.route(conversacion, sin_repintado)
        self.entra("Con el repintado caído")
        for _ in range(100):
            if repintados:
                break
            pagina.wait_for_timeout(50)
        self.assertTrue(repintados, "el sondeo no pidió el repintado")
        pagina.unroute(conversacion, sin_repintado)
        region.get_by_text("Con el repintado caído").wait_for()
        # Chromium anota cada petición abortada en la consola; eso es el corte provocado, no un error del script.
        cortes = [e for e in self.errores if e.endswith("Failed to load resource: net::ERR_FAILED")]
        self.assertTrue(cortes)
        self.errores[:] = [e for e in self.errores if e not in cortes]
        self.assertEqual(self.errores, [], "sin pageerror ni otro error de consola")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SONDEO_SEGUNDOS": 600})  # fmt: skip
    def test_con_la_sesion_vencida_no_pinta_la_pagina_de_entrada(self):
        """Consejo, ronda 4: con la sesión vencida el repintado pintaba lo que volviera. djangoM responde 204 con HX-Redirect
        (la región quedaba vacía) y otro login redirige a su página (que quedaba incrustada). En los dos, la región no
        cambia. El SSE ya abierto sigue avisando; el repintado ya no tiene sesión."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        region = pagina.locator(REGION)
        antes = region.inner_html()
        repintados = []
        pagina.on("response", lambda r: repintados.append(r.status) if r.request.headers.get("hx-request") else None)
        pagina.evaluate(CONTAR_FETCH)
        pagina.fill("#dm-bandeja-texto", "Lo que va escribiendo")
        pagina.focus("#dm-bandeja-texto")

        def esperar_repintado(cuantos):
            """Espera a que el fetch del repintado n.º `cuantos` haya resuelto en la página y a que bandeja.js haya
            hecho lo que haga con él: solo entonces «la región no cambió» dice algo."""
            try:
                pagina.wait_for_function(f"() => window.__fetch.repintados >= {cuantos}", timeout=8000)
            except Exception:
                self.fail(f"no hubo repintado n.º {cuantos}: {repintados}")
            pagina.evaluate(CEDER)

        self.contexto.clear_cookies()
        self.entra("Tras vencer la sesión")
        esperar_repintado(1)
        self.assertEqual(repintados[0], 204)
        self.assertEqual(region.inner_html(), antes)
        aviso = pagina.locator(".dm-bandeja-aviso")
        aviso.get_by_text("Tu sesión venció").wait_for()
        self.assertEqual(aviso.get_attribute("role"), "status")
        self.assertEqual(aviso.locator("a").get_attribute("target"), "_blank")
        self.assertIn(f"next=/bandeja/{self.c.pk}/", aviso.locator("a").get_attribute("href"))

        conversacion = f"**/bandeja/{self.c.pk}/"
        pagina.route(conversacion, lambda ruta: ruta.fulfill(status=302, headers={"Location": "/entrar/"}))
        self.entra("Otra vez sin sesión")
        esperar_repintado(2)
        self.assertEqual(region.inner_html(), antes)
        self.assertNotIn("login", region.inner_text())
        self.assertEqual(aviso.count(), 1, "un reintento no duplica el aviso")
        self.assertIn("/entrar/", aviso.locator("a").get_attribute("href"))
        self.assertEqual(pagina.input_value("#dm-bandeja-texto"), "Lo que va escribiendo")
        self.assertEqual(pagina.evaluate("() => document.activeElement.tagName"), "TEXTAREA")
        self.assertEqual(self.errores, [], "sin pageerror ni otro error de consola")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SONDEO_SEGUNDOS": 600})  # fmt: skip
    def test_al_volver_la_sesion_el_aviso_se_quita_y_la_region_se_repinta(self):
        """Decisión del usuario, 2026-11-26: con la sesión vencida la bandeja avisa. Al volver la sesión (entrar en otra
        pestaña) el aviso se va solo, la región se repinta y lo escrito en el compositor no se toca."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        region = pagina.locator(REGION)
        aviso = pagina.locator(".dm-bandeja-aviso")
        pagina.fill("#dm-bandeja-texto", "Borrador sin enviar")
        pagina.focus("#dm-bandeja-texto")
        cookies = self.contexto.cookies()
        self.contexto.clear_cookies()
        self.entra("Mientras no hay sesión")
        aviso.get_by_text("Tu sesión venció").wait_for()
        self.assertNotIn("Mientras no hay sesión", region.inner_text())
        self.assertEqual(pagina.evaluate("() => document.activeElement.id"), "dm-bandeja-texto")
        self.contexto.add_cookies(cookies)
        pagina.evaluate("() => window.dispatchEvent(new Event('focus'))")
        region.get_by_text("Mientras no hay sesión").wait_for()
        aviso.wait_for(state="detached")
        self.assertEqual(pagina.input_value("#dm-bandeja-texto"), "Borrador sin enviar")
        self.assertEqual(self.errores, [], "sin pageerror ni otro error de consola")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SSE": False, "BANDEJA_SONDEO_SEGUNDOS": 1})  # fmt: skip
    def test_sin_sse_el_sondeo_sin_sesion_tambien_avisa(self):
        """Decisión del usuario, 2026-11-26: el sondeo con la sesión vencida recibe la página de entrada, no el JSON de
        cambios; antes se ignoraba y la bandeja se quedaba callada."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        self.contexto.clear_cookies()
        aviso = pagina.locator(".dm-bandeja-aviso")
        aviso.get_by_text("Tu sesión venció").wait_for(timeout=8000)
        self.assertEqual(aviso.count(), 1)
        pagina.wait_for_timeout(1500)
        self.assertEqual(aviso.count(), 1, "los sondeos siguientes no duplican el aviso")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/",
                       DJANGOM={**TIEMPO_REAL, "BANDEJA_SONDEO_SEGUNDOS": 600})  # fmt: skip
    def test_con_sse_la_reconexion_sin_sesion_tambien_avisa(self):
        """Revisor, ronda 1 de bandeja-aviso, 2026-11-26: el stream se cierra por BANDEJA_SSE_MAX_SEGUNDOS y EventSource
        reconecta; sin sesión el servidor contesta la página de entrada, el navegador cierra el stream para siempre y
        onerror suena una sola vez, así que el conteo de fallas nunca llegaba a 3 y la bandeja se quedaba callada."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        pagina.fill("#dm-bandeja-texto", "Escrito antes de vencer")
        self.contexto.clear_cookies()
        aviso = pagina.locator(".dm-bandeja-aviso")
        aviso.get_by_text("Tu sesión venció").wait_for(timeout=15000)
        pagina.wait_for_timeout(1500)
        self.assertEqual(aviso.count(), 1)
        self.assertEqual(pagina.input_value("#dm-bandeja-texto"), "Escrito antes de vencer")
        cortes = [e for e in self.errores if "net::ERR_" in e or "EventSource" in e or "MIME" in e]
        self.errores[:] = [e for e in self.errores if e not in cortes]
        self.assertEqual(self.errores, [], "sin pageerror ni otro error de consola")

    @override_settings(ROOT_URLCONF="tests.bandeja_urls", DJANGOM={**TIEMPO_REAL, "BANDEJA_SONDEO_SEGUNDOS": 600})
    def test_una_respuesta_vieja_no_cancela_el_reintento_del_mas_nuevo(self):
        """Consejo 0.14.0, 2026-11-25 (último tramo): cualquier repintado que salía bien cancelaba el reintento. Si el más
        nuevo fallaba y después llegaba bien uno viejo (con el estado de antes), el reintento se perdía y, con el SSE y el
        cursor ya adelante, la región se quedaba sin el último cambio."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        region = pagina.locator(REGION)
        pedidos, viejo = [], {}

        def ruta_de_repintado(ruta):
            if not ruta.request.headers.get("hx-request"):
                ruta.continue_()
                return
            # Se anota después del fetch: mientras el handler espera, la prueba sigue corriendo y escribiría el segundo
            # cambio antes de que el servidor responda al primero.
            if not viejo:
                viejo["respuesta"] = ruta.fetch()  # el estado de este momento, sin «Segundo cambio»
            elif len(pedidos) == 1:
                ruta.abort()
            else:
                ruta.continue_()
            pedidos.append(ruta)

        def esperar(cuantos):
            for _ in range(100):
                if len(pedidos) >= cuantos:
                    return
                pagina.wait_for_timeout(50)
            self.fail(f"no llegó el repintado n.º {cuantos}")

        conversacion = f"**/bandeja/{self.c.pk}/"
        pagina.route(conversacion, ruta_de_repintado)
        self.entra("Primer cambio")
        esperar(1)
        self.entra("Segundo cambio")
        esperar(2)
        self.assertNotIn("Segundo cambio", viejo["respuesta"].text(), "la respuesta vieja ya traía el segundo cambio")
        pedidos[0].fulfill(response=viejo["respuesta"])
        region.get_by_text("Segundo cambio").wait_for(timeout=8000)
        # Chromium anota en la consola el abort provocado; se quita ese uno y cualquier otro error hace fallar la prueba.
        corte = next(e for e in self.errores if e.endswith("Failed to load resource: net::ERR_FAILED"))
        self.errores.remove(corte)
