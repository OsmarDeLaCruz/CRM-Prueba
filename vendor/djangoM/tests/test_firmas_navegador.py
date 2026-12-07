"""djangom.firmas en Chromium: el lienzo se dibuja con el mouse de Playwright, deshacer y borrar cambian el campo oculto,
el envío deja la firma, sin red el lienzo sigue llenando el campo, y a 390 px el lienzo ocupa el ancho sin desplazar la
página. Corren con DJANGOM_NAVEGADOR=1 (nuevo, en incubación)."""

import json

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.urls import reverse

from djangom import permisos
from djangom.firmas.models import Firma
from djangom.permisos import registro
from djangom.pruebas import navegador
from tests.app_prueba.models import Ficha, Linea
from tests.test_firmas import AJUSTES

User = get_user_model()
LIENZO = "canvas[data-dm-firma-lienzo]"
VALOR = "input[data-dm-firma-valor]"
RAICES = {**navegador.RAICES, "firmas/firma": "[data-dm-firma]"}


@override_settings(DJANGOM=AJUSTES, ROOT_URLCONF="tests.firmas_urls", LOGIN_URL="/entrar/")
class FirmaEnNavegador(navegador.EnNavegador):
    raices = RAICES
    tolerar = (r"status of 422",)  # el formulario sin nombre vuelve con 422 a propósito

    @classmethod
    def setUpClass(cls):
        cls._registro = registro.copia()
        permisos.registrar_modulo("firmas", "Firmas")
        permisos.registrar_modulo("fichas", "Fichas", modelos=[Ficha])
        permisos.registrar_rol("captura", "Captura", {"firmas": "editar", "fichas": "editar"})
        try:
            super().setUpClass()
        except BaseException:
            registro.restaurar(cls._registro)
            raise

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        registro.restaurar(cls._registro)

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        self.ana = User.objects.create_user("ana", first_name="Ana")
        permisos.asignar_rol(self.ana, "captura")
        self.ficha = Ficha.objects.create(
            titulo="Servicio 1", linea=Linea.objects.create(nombre="L"), responsable=self.ana
        )
        ct = ContentType.objects.get_for_model(Ficha)
        self.ruta = reverse("djangom_firmas:firmar", args=[ct.pk, self.ficha.pk])

    def dibujar(self, pagina, desde=(0.15, 0.5), hasta=(0.85, 0.4), pasos=12):
        caja = pagina.locator(LIENZO).bounding_box()
        x0, y0 = caja["x"] + caja["width"] * desde[0], caja["y"] + caja["height"] * desde[1]
        x1, y1 = caja["x"] + caja["width"] * hasta[0], caja["y"] + caja["height"] * hasta[1]
        pagina.mouse.move(x0, y0)
        pagina.mouse.down()
        pagina.mouse.move((x0 + x1) / 2, y0 - 20, steps=pasos)
        pagina.mouse.move(x1, y1, steps=pasos)
        pagina.mouse.up()

    def valor(self, pagina):
        texto = pagina.locator(VALOR).input_value()
        return json.loads(texto) if texto else None

    def test_dibuja_deshace_borra_y_envia(self):
        pagina = self.abrir(self.ruta + "?rol=cliente", self.ana)
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        self.assertIsNone(self.valor(pagina))
        self.assertTrue(pagina.locator("button[data-dm-firma-deshacer]").is_disabled())
        self.dibujar(pagina)
        self.dibujar(pagina, desde=(0.2, 0.7), hasta=(0.6, 0.75))
        datos = self.valor(pagina)
        self.assertEqual(len(datos["trazos"]), 2)
        self.assertGreater(len(datos["trazos"][0]), 5)
        self.assertTrue(datos["capturada_en"].endswith("Z"))
        self.assertAlmostEqual(datos["proporcion"], 2.5, delta=0.6)
        pagina.get_by_role("button", name="Deshacer trazo").click()
        self.assertEqual(len(self.valor(pagina)["trazos"]), 1)
        pagina.get_by_role("button", name="Borrar firma").click()
        self.assertIsNone(self.valor(pagina))
        self.assertEqual(pagina.locator("[data-dm-firma-estado]").text_content(), "Sin firma.")
        # Enviar sin firma no sale del navegador.
        pagina.fill("input[name=nombre]", "Ana Ruiz")
        pagina.get_by_role("button", name="Guardar firma").click()
        self.assertIn("Falta la firma", pagina.locator("[data-dm-firma-estado]").text_content())
        self.assertFalse(Firma.objects.exists())
        self.dibujar(pagina)
        with pagina.expect_navigation():
            pagina.get_by_role("button", name="Guardar firma").click()
        firma = Firma.objects.get()
        self.assertEqual((firma.rol, firma.nombre), ("cliente", "Ana Ruiz"))
        self.assertIn("Chrome", firma.user_agent)
        self.esperar_arranque(pagina)
        self.assertEqual(pagina.locator(".dm-firmas-lista svg.dm-firma-svg").count(), 1)

    def tocar(self, pagina, x=0.5, y=0.5):
        caja = pagina.locator(LIENZO).bounding_box()
        pagina.mouse.click(caja["x"] + caja["width"] * x, caja["y"] + caja["height"] * y)

    def pintado(self, pagina) -> int:
        """Cuántos píxeles del lienzo tienen tinta."""
        return pagina.locator(LIENZO).evaluate(
            "c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0;"
            " for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; }"
        )

    def test_firma_de_menos_puntos_no_sale(self):
        """Revisión de 0.12: el cliente solo miraba que hubiera trazos y el servidor pide FIRMAS_MIN_PUNTOS (5): una
        firma de un toque salía y la rechazaban al subir, ya sin quien la corrigiera si iba en la cola sin señal."""
        pagina = self.abrir(self.ruta, self.ana)
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        self.assertEqual(pagina.locator("[data-dm-firma]").get_attribute("data-dm-firma-min"), "5")
        self.assertEqual(pagina.locator("[data-dm-firma]").get_attribute("data-dm-firma-max-trazos"), "100")
        pagina.fill("input[name=nombre]", "Ana Ruiz")
        self.tocar(pagina)
        self.tocar(pagina, 0.3, 0.3)
        self.assertEqual(sum(len(t) for t in self.valor(pagina)["trazos"]), 2)
        pagina.get_by_role("button", name="Guardar firma").click()
        self.assertIn("muy corta", pagina.locator("[data-dm-firma-estado]").text_content())
        pagina.wait_for_timeout(200)
        self.assertFalse(Firma.objects.exists())
        self.dibujar(pagina)
        with pagina.expect_navigation():
            pagina.get_by_role("button", name="Guardar firma").click()
        self.assertEqual(Firma.objects.count(), 1)

    def test_otro_modulo_rellena_el_campo_y_el_lienzo_lo_dibuja(self):
        """Revisión de 0.12: firma.js leía el campo oculto solo al arrancar. djangom.sinconexion, al corregir un
        pendiente, escribe `value` y despacha `change`: el lienzo quedaba en blanco y la validación bloqueaba."""
        pagina = self.abrir(self.ruta, self.ana)
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        self.assertEqual(self.pintado(pagina), 0)
        trazo = {"v": 1, "proporcion": 2.5, "capturada_en": "2026-11-15T10:00:00Z",
                 "trazos": [[[0.1, 0.5, 0], [0.3, 0.2, 40], [0.5, 0.7, 80], [0.7, 0.3, 120], [0.9, 0.5, 160]]]}  # fmt: skip
        pagina.locator(VALOR).evaluate(
            "(el, v) => { el.value = v; el.dispatchEvent(new Event('change', { bubbles: true })); }", json.dumps(trazo)
        )
        self.assertGreater(self.pintado(pagina), 0)
        self.assertEqual(pagina.locator("[data-dm-firma-estado]").text_content(), "Firma capturada.")
        self.assertFalse(pagina.locator("button[data-dm-firma-borrar]").is_disabled())
        self.assertEqual(self.valor(pagina)["trazos"], trazo["trazos"])
        # Con `input` también, y vaciarlo desde fuera deja el lienzo en blanco.
        pagina.locator(VALOR).evaluate("el => { el.value = ''; el.dispatchEvent(new Event('input')); }")
        self.assertEqual(self.pintado(pagina), 0)
        self.assertTrue(pagina.locator("button[data-dm-firma-borrar]").is_disabled())
        pagina.locator(VALOR).evaluate(
            "(el, v) => { el.value = v; el.dispatchEvent(new Event('change', { bubbles: true })); }", json.dumps(trazo)
        )
        pagina.fill("input[name=nombre]", "Ana Ruiz")
        with pagina.expect_navigation():
            pagina.get_by_role("button", name="Guardar firma").click()
        self.assertEqual(len(Firma.objects.get().trazo["trazos"][0]), 5)

    def test_un_solo_puntero_a_la_vez(self):
        """Consejo de 0.12: el lienzo no miraba `pointerId`. Un segundo dedo (o la palma) abría otro trazo, sus puntos
        caían en el trazo activo y levantar cualquiera cortaba la firma. Ahora manda el primer puntero; los demás se
        ignoran hasta que ese se levanta."""
        pagina = self.abrir(self.ruta, self.ana)
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        caja = pagina.locator(LIENZO).bounding_box()
        cdp = self.contexto.new_cdp_session(pagina)

        def toque(tipo, *puntos):
            cdp.send("Input.dispatchTouchEvent", {"type": tipo, "touchPoints": [
                {"x": caja["x"] + caja["width"] * x, "y": caja["y"] + caja["height"] * y, "id": i} for i, x, y in puntos
            ]})  # fmt: skip

        toque("touchStart", (1, 0.1, 0.3))
        for paso in range(1, 4):
            toque("touchMove", (1, 0.1 + paso * 0.05, 0.3))
        toque("touchStart", (1, 0.25, 0.3), (2, 0.5, 0.9))  # la palma se apoya abajo
        for paso in range(1, 4):
            toque("touchMove", (1, 0.25 + paso * 0.05, 0.3), (2, 0.5 + paso * 0.05, 0.9))
        toque("touchEnd", (2, 0.65, 0.9))  # se levanta la palma (CDP suelta los puntos que nombra); el dedo sigue
        for paso in range(1, 4):
            toque("touchMove", (1, 0.4 + paso * 0.05, 0.3))
        toque("touchEnd")
        datos = self.valor(pagina)
        self.assertEqual(len(datos["trazos"]), 1)
        trazo = datos["trazos"][0]
        self.assertTrue(all(abs(y - 0.3) < 0.02 for _, y, _ in trazo), trazo)
        self.assertGreater(max(x for x, _, _ in trazo), 0.5)  # siguió tras levantar la palma

    def test_deshacer_con_teclado(self):
        pagina = self.abrir(self.ruta, self.ana)
        self.dibujar(pagina)
        pagina.locator(LIENZO).focus()
        pagina.keyboard.press("Control+z")
        self.assertIsNone(self.valor(pagina))

    def test_sin_conexion_el_lienzo_sigue(self):
        pagina = self.abrir(self.ruta, self.ana)
        self.contexto.set_offline(True)
        try:
            self.dibujar(pagina)
            datos = self.valor(pagina)
            self.assertEqual(len(datos["trazos"]), 1)
            self.assertEqual(pagina.locator("[data-dm-firma-estado]").text_content(), "Firma capturada.")
        finally:
            self.contexto.set_offline(False)

    def test_regresa_con_el_trazo_tras_un_error(self):
        pagina = self.abrir(self.ruta, self.ana)
        self.dibujar(pagina)
        pagina.get_by_role("button", name="Guardar firma").click()  # sin nombre: el servidor responde 422
        pagina.wait_for_selector(".dm-firma-error")
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        self.assertEqual(len(self.valor(pagina)["trazos"]), 1)
        self.assertFalse(pagina.locator("button[data-dm-firma-borrar]").is_disabled())


class FirmaEnTelefono(FirmaEnNavegador):
    ancho = 390
    alto = 844

    def test_ocupa_el_ancho_y_no_desplaza(self):
        pagina = self.abrir(self.ruta, self.ana)
        caja = pagina.locator(LIENZO).bounding_box()
        self.assertGreater(caja["width"], 300)
        self.assertLessEqual(pagina.evaluate("document.documentElement.scrollWidth"), 390)
        self.assertEqual(pagina.locator(LIENZO).evaluate("el => getComputedStyle(el).touchAction"), "none")
        antes = pagina.evaluate("window.scrollY")
        self.dibujar(pagina, desde=(0.1, 0.2), hasta=(0.9, 0.9))
        self.assertEqual(pagina.evaluate("window.scrollY"), antes)
        self.assertEqual(len(self.valor(pagina)["trazos"]), 1)
