"""La página de cambio de contraseña con un fetch al cargar en su marco, en Chromium (DJANGOM_NAVEGADOR=1).

coebsa (2026-11-26): con una contraseña temporal, lo que el marco pedía al cargar recibía la orden de ir a la página de
cambio, en la que ya estaba. Con htmx, HX-Redirect; con el JS de djangom.ui, un 401 que sesionVencida sigue al
`login`. La página se recargaba sin fin, el next se anidaba en cada vuelta y no dejaba escribir la contraseña nueva.
El caso de htmx se cuida en tests/test_web.py (djangoM no trae htmx); aquí, el de fetch con el JS de djangom.ui.
"""

from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.test import override_settings

from djangom.pruebas.navegador import EnNavegador
from djangom.web.contrasena_temporal import marcar_contrasena_temporal
from tests.test_web import MIDDLEWARE

User = get_user_model()
PAGINA = "/cuenta/contrasena/?next=/avisos/"


@override_settings(ROOT_URLCONF="tests.contrasena_navegador_urls", MIDDLEWARE=MIDDLEWARE, LOGIN_URL="login")
class PaginaDeCambioTests(EnNavegador):
    tolerar = (r"Failed to load resource: the server responded with a status of 403",)

    def test_un_fetch_al_cargar_no_la_recarga(self):
        ana = User.objects.create_user("ana", password="x")
        marcar_contrasena_temporal(ana)
        navegaciones = []
        self.pagina.on(
            "framenavigated", lambda marco: marco == self.pagina.main_frame and navegaciones.append(marco.url)
        )
        with self.pagina.expect_response(lambda r: urlsplit(r.url).path == "/avisos/") as respuesta:
            pagina = self.abrir(PAGINA, ana)
        # sesionVencida navegaba al `login` a los 1.5 s: pasado ese plazo, la página sigue siendo la misma.
        pagina.wait_for_timeout(2500)
        self.assertEqual(navegaciones, [self.live_server_url + PAGINA])
        self.assertEqual(respuesta.value.status, 403)
        self.assertEqual(
            pagina.evaluate("() => document.body.dataset.avisos"), "Cambia tu contraseña temporal para seguir."
        )
        pagina.fill("#nueva", "Tornillo-Azul-48")
        self.assertEqual(pagina.input_value("#nueva"), "Tornillo-Azul-48")
