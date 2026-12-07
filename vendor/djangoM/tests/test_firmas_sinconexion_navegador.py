"""djangom.firmas dentro de un formulario de djangom.sinconexion, en Chromium. sinconexion corta el `submit` en window
(captura) antes de que llegue al listener de firma.js en el form: sin el contrato `djangom:validar`, una firma
obligatoria vacía se encolaba y se enviaba. Corren con DJANGOM_NAVEGADOR=1."""

from django.contrib.auth import get_user_model
from django.test import override_settings

from djangom.firmas.models import Firma
from djangom.pruebas import navegador
from djangom.sinconexion.models import Envio
from tests import test_firmas_navegador, test_sinconexion_navegador
from tests.app_prueba.models import Ficha, Linea
from tests.test_firmas import AJUSTES as AJUSTES_FIRMAS
from tests.test_sinconexion import AJUSTES as AJUSTES_SC

try:
    from playwright.sync_api import expect
except ImportError:  # sin el extra, EnNavegador se salta antes de usarlo
    expect = None

User = get_user_model()
ESTADO = "[data-dm-firma-estado]"
TEXTO = test_sinconexion_navegador.TEXTO


@override_settings(
    ROOT_URLCONF="tests.firmas_sinconexion_urls", LOGIN_URL="/entrar/", DJANGOM={**AJUSTES_SC, **AJUSTES_FIRMAS}
)
class FirmaSinConexionTests(navegador.EnNavegador):
    # Las clases se toman del módulo y no se importan: importarlas aquí las volvería a descubrir y correr.
    tolerar = test_sinconexion_navegador.SinConexionTests.tolerar
    dibujar = test_firmas_navegador.FirmaEnNavegador.dibujar
    cola = test_sinconexion_navegador.SinConexionTests.cola

    def setUp(self):
        super().setUp()
        self.ana = User.objects.create_user("ana", password="x")
        self.ficha = Ficha.objects.create(
            titulo="Servicio 1", linea=Linea.objects.create(nombre="L"), responsable=self.ana
        )
        self.ruta = f"/sc/firma/{self.ficha.pk}/"
        self.posts = []
        self.pagina.on("request", lambda r: r.method == "POST" and "/sc/firma/" in r.url and self.posts.append(r.url))

    def instalar(self):
        p = self.abrir(self.ruta, self.ana)
        p.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        p.fill("input[name=nombre]", "Ana Ruiz")
        return p

    def enviar(self):
        self.pagina.click("#firma button[type=submit]")

    def test_sin_dibujar_y_sin_red_no_se_encola(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        expect(p.locator(TEXTO)).to_have_text("Sin señal")
        self.enviar()
        expect(p.locator(ESTADO)).to_contain_text("Falta la firma")
        p.wait_for_timeout(300)  # lo que fuera a encolarse ya habría llegado a IndexedDB
        self.assertEqual(self.cola(), [])
        expect(p.locator(TEXTO)).to_have_text("Sin señal")
        self.assertEqual(p.input_value("input[name=nombre]"), "Ana Ruiz")  # el formulario se queda como está
        self.assertFalse(Firma.objects.exists())

    def test_de_menos_puntos_y_sin_red_no_se_encola(self):
        """Revisión de 0.12: una firma de 1 a 4 puntos se encolaba sin señal y el servidor la rechazaba al subir."""
        p = self.instalar()
        self.contexto.set_offline(True)
        caja = p.locator("canvas[data-dm-firma-lienzo]").bounding_box()
        p.mouse.click(caja["x"] + caja["width"] / 2, caja["y"] + caja["height"] / 2)
        self.enviar()
        expect(p.locator(ESTADO)).to_contain_text("muy corta")
        p.wait_for_timeout(300)
        self.assertEqual(self.cola(), [])
        self.assertFalse(Firma.objects.exists())

    def test_dibujada_y_sin_red_sube_una_sola_vez(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        self.dibujar(p)
        self.enviar()
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.assertEqual(len(self.cola()), 1)
        p.evaluate("() => djangomCola.todas().then((l) => { window.copiaDelEnvio = l[0]; })")
        self.assertFalse(Firma.objects.exists())
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=10000)
        firma = Firma.objects.get()
        self.assertEqual((firma.rol, firma.nombre, firma.object_id), ("cliente", "Ana Ruiz", str(self.ficha.pk)))
        self.assertEqual(len(firma.trazo["trazos"]), 1)
        self.assertGreater(len(firma.trazo["trazos"][0]), 5)
        self.assertIsNotNone(firma.capturada_en)
        self.assertEqual(Envio.objects.count(), 1)
        self.assertEqual(self.cola(), [])
        tipo = p.evaluate(
            "() => djangomCola.enviar(window.copiaDelEnvio, { csrf: djangomUi.csrf() }).then((r) => r.tipo)"
        )
        self.assertEqual(tipo, "hecho")
        self.assertEqual(Firma.objects.count(), 1)

    def test_con_red_y_sin_dibujar_no_sale(self):
        p = self.instalar()
        antes = p.url
        self.enviar()
        expect(p.locator(ESTADO)).to_contain_text("Falta la firma")
        p.wait_for_timeout(300)
        self.assertEqual(self.posts, [])
        self.assertEqual(p.url, antes)
        self.assertEqual(self.cola(), [])
        self.assertFalse(Firma.objects.exists())
