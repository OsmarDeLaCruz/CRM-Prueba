"""djangom.adjuntos.media: /media/ con regla de permiso por carpeta, sin path traversal, y archivo suelto por vista.

T2-14, coebsa 01e8e2f (nucleo/media.py: «razones/../firmas/…» pasaba el prefijo y un usuario del portal leía firmas;
lo ajeno en 404 y `Cache-Control: private`) y hatch-crm e42b936 (el logo de un cliente por una vista con permiso,
porque en el VPS nadie sirve MEDIA_URL).
"""

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db.models.fields.files import FieldFile
from django.http import Http404, HttpResponse
from django.test import override_settings
from django.urls import path

from djangom.adjuntos import servicios
from djangom.adjuntos.media import regla_adjuntos, servir_archivo, servir_media
from djangom.adjuntos.models import Adjunto
from tests.test_adjuntos import PNG, Base, subido

User = get_user_model()

urlpatterns = [
    path(
        "media/<path:ruta>",
        servir_media(
            {
                "adjuntos/": regla_adjuntos,
                "logos/": lambda usuario, ruta: True,
                "logos/privados/": lambda usuario, ruta: False,
            }
        ),
    ),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]


@override_settings(ROOT_URLCONF=__name__)
class ServirMediaTests(Base):
    def setUp(self):
        super().setUp()
        self.propio = servicios.subir(self.ficha, subido(), self.ana)
        self.ajeno = servicios.subir(self.ajena, subido(), self.beto)
        default_storage.save("logos/cliente.png", ContentFile(PNG))
        default_storage.save("logos/privados/x.png", ContentFile(PNG))
        default_storage.save("hojas/en-curso.png", ContentFile(PNG))

    def pedir(self, ruta):
        respuesta = self.client.get("/media/" + ruta)
        # Se consume el contenido: cerrar la respuesta dispara request_finished y cierra la conexión (hallazgo 32).
        if respuesta.streaming:
            b"".join(respuesta.streaming_content)
        return respuesta

    def test_regla_abre_y_responde_privado(self):
        respuesta = self.pedir("logos/cliente.png")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Cache-Control"], "private, max-age=3600")
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
        self.assertEqual(respuesta["Content-Security-Policy"], "sandbox")
        self.assertEqual(respuesta["Content-Type"], "image/png")

    def test_adjunto_propio_si_ajeno_404(self):
        self.assertEqual(self.pedir(self.propio.archivo.name).status_code, 200)
        self.assertEqual(self.pedir(self.ajeno.archivo.name).status_code, 404)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.pedir(self.propio.archivo.name).status_code, 404)

    def test_path_traversal_es_404(self):
        destino = self.ajeno.archivo.name
        for ruta in (
            f"logos/../{destino}",
            f"logos/%2e%2e/{destino}",
            f"logos/%2E%2E/{destino}",
            f"logos/..%2f{destino}",
            f"logos/%252e%252e/{destino}",
            f"logos/..%5c{destino}",
            "logos/cliente.png%00.txt",
            "logos/%00/../cliente.png",
            "logos/./cliente.png",
            "logos//cliente.png",
        ):
            with self.subTest(ruta=ruta):
                self.assertEqual(self.pedir(ruta).status_code, 404)

    def test_prefijo_mas_largo_decide_y_sin_regla_solo_admin(self):
        self.assertEqual(self.pedir("logos/privados/x.png").status_code, 404)
        self.assertEqual(self.pedir("hojas/en-curso.png").status_code, 404)
        self.client.force_login(User.objects.create_superuser("raiz"))
        self.assertEqual(self.pedir("logos/privados/x.png").status_code, 200)
        self.assertEqual(self.pedir("hojas/en-curso.png").status_code, 200)
        self.assertEqual(self.pedir("hojas/no-existe.png").status_code, 404)

    def test_sin_sesion_al_login(self):
        self.client.logout()
        respuesta = self.pedir("logos/cliente.png")
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/entrar/", respuesta["Location"])

    def test_servir_archivo_por_vista(self):
        respuesta = servir_archivo(Adjunto.objects.get(pk=self.propio.pk).archivo)
        b"".join(respuesta.streaming_content)
        self.assertEqual(respuesta["Cache-Control"], "private, max-age=3600")
        vacio = FieldFile(self.propio, Adjunto._meta.get_field("archivo"), "")
        with self.assertRaises(Http404):
            servir_archivo(vacio)

    def test_prefijo_invalido(self):
        for prefijo in ("logos", "../logos/", "/logos/"):
            with self.subTest(prefijo=prefijo), self.assertRaises(ValueError):
                servir_media({prefijo: lambda usuario, ruta: True})
