"""El botón del alta en Chromium (Playwright), con la CSP del módulo aplicada y un doble del SDK servido desde el propio sitio: no toca a Meta.
Corre con transacciones de verdad: los pasos van después de confirmar, cada uno en la suya. Y las capturas de la pantalla.

    DJANGOM_NAVEGADOR=1 uv run python runtests.py tests.test_meta_alta_js
    DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=<carpeta> uv run python runtests.py tests.test_meta_alta_js
"""

import os
from pathlib import Path
from unittest import skipUnless

import httpx
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings

from djangom.despliegue.ajustes import _csp
from djangom.meta import tokens
from djangom.meta.models import AltaWhatsapp, CuentaMeta, PasoAlta
from djangom.pruebas.navegador import EnNavegador, ErrorPlaywright
from tests.meta_base import GRAPH, SECRETO_APP, DobleGraph
from tests.navegador_util import capturar

NUM = "201000000000001"
CUENTA_WA = "301000000000001"
LLAVE = Fernet.generate_key().decode()
DOBLE = DobleGraph()
AJUSTES = {
    "META_APP_ID": "123456", "META_APP_SECRET": SECRETO_APP, "META_VERIFY_TOKEN": "palabra", "META_LLAVES_TOKENS": [LLAVE],
    "META_GRAPH_TRANSPORTE": DOBLE, "META_EMBEDDED_SIGNUP": True, "META_EMBEDDED_SIGNUP_CONFIG_ID": "cfg-1",
    "META_EMBEDDED_SIGNUP_SDK": "/pruebas/sdk-facebook.js",
}  # fmt: skip
CARPETA = os.environ.get("DJANGOM_CAPTURAS", "")
MIDDLEWARE = ["django.middleware.csp.ContentSecurityPolicyMiddleware", *settings.MIDDLEWARE]


def _ok(**cuerpo) -> httpx.Response:
    return httpx.Response(200, json=cuerpo or {"success": True})


@override_settings(ROOT_URLCONF="tests.meta_alta_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES, MIDDLEWARE=MIDDLEWARE,
                   SECURE_CSP=_csp({"CSP": "aplicar"})["SECURE_CSP"])  # fmt: skip
class AltaEnNavegador(EnNavegador):
    def setUp(self):
        super().setUp()
        DOBLE.guion.clear()
        DOBLE.peticiones.clear()
        self.ana = get_user_model().objects.create_superuser("ana", password="x")
        DOBLE.al("GET", f"{GRAPH}/oauth/access_token", _ok(access_token="EAAtoken", token_type="bearer"))
        DOBLE.al("GET", f"{GRAPH}/debug_token", _ok(data={
            "app_id": "123456", "is_valid": True,
            "granular_scopes": [{"scope": "whatsapp_business_management", "target_ids": [CUENTA_WA]}],
        }))  # fmt: skip
        DOBLE.al(
            "GET",
            f"{GRAPH}/{CUENTA_WA}/phone_numbers",
            _ok(data=[{"id": NUM, "display_phone_number": "+52 33 1234 5678"}]),
        )
        DOBLE.al("POST", f"{GRAPH}/{CUENTA_WA}/subscribed_apps", _ok())
        DOBLE.al("GET", f"{GRAPH}/{NUM}", _ok(status="PENDING"))
        DOBLE.al("POST", f"{GRAPH}/{NUM}/register", _ok())

    def test_del_boton_a_la_bandeja(self):
        def completa():
            return AltaWhatsapp.objects.filter(phone_number_id=NUM, paso=PasoAlta.COMPLETA).exists()

        p = self.abrir("/meta/alta/", self.ana)
        boton = p.locator("[data-meta-alta-boton]")
        boton.click()  # espera a que el SDK lo habilite
        for _ in range(150):  # los pasos van después de confirmar, cada uno en su transacción
            if completa():
                break
            p.wait_for_timeout(100)
        self.assertTrue(completa(), "el alta no llegó a completa")
        # Al completar, la página se va sola: se lee cuando la de llegada cargó.
        leer = "() => [JSON.parse(sessionStorage.getItem('prueba:fbInit')), JSON.parse(sessionStorage.getItem('prueba:fbLogin'))]"
        for intento in range(20):
            try:
                p.wait_for_load_state("load")
                inicio, login = p.evaluate(leer)
                break
            except ErrorPlaywright:  # el contexto se fue con la navegación a media lectura
                if intento == 19:
                    raise
                p.wait_for_timeout(100)
        self.assertEqual(inicio["appId"], "123456")
        self.assertEqual(inicio["version"], "v26.0")
        self.assertEqual(login["config_id"], "cfg-1")
        self.assertEqual(login["response_type"], "code")
        self.assertIs(login["override_default_response_type"], True)
        self.assertEqual(login["extras"], {"setup": {}})
        fila = AltaWhatsapp.objects.get()
        self.assertEqual((fila.waba_id, fila.business_id), (CUENTA_WA, "7"))
        self.assertEqual(tokens.token_de(CuentaMeta.objects.get(clave=f"wa-{NUM}")), "EAAtoken")
        self.assertEqual(DOBLE.a(f"{GRAPH}/oauth/access_token")[0].url.params["code"], "AQBcodigodeprueba")

    @skipUnless(CARPETA, "Capturas: DJANGOM_CAPTURAS=<carpeta>")
    def test_capturas(self):
        AltaWhatsapp.objects.create(phone_number_id=NUM, waba_id=CUENTA_WA, nombre="WhatsApp +52 33 1234 5678",
                                    paso=PasoAlta.REGISTRAR, token_cifrado="x",
                                    error="Graph código 133005 (HTTP 400): Two step verification PIN incorrect")  # fmt: skip
        AltaWhatsapp.objects.create(phone_number_id="202", waba_id=CUENTA_WA, nombre="WhatsApp +52 55 8765 4321",
                                    paso=PasoAlta.COMPLETA)  # fmt: skip
        AltaWhatsapp.objects.create(phone_number_id="203", waba_id=CUENTA_WA, paso=PasoAlta.CANJE)
        self.abrir("/meta/alta/", self.ana)
        for ancho in (1200, 390, 320):
            capturar(self, "/meta/alta/", ancho, Path(CARPETA) / f"alta-{ancho}.png")
