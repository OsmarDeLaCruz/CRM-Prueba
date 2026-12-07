import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from djangom import permisos

MEDIA = tempfile.mkdtemp(prefix="coebsa-pruebas-")


@override_settings(MEDIA_ROOT=MEDIA)
class Base(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def usuario(self, rol: str | None, nombre: str | None = None):
        nombre = nombre or f"{rol or 'sinrol'}@prueba.mx"
        cuenta = get_user_model().objects.create_user(username=nombre, email=nombre, password="x-no-importa-123")
        if rol:
            permisos.asignar_rol(cuenta, rol)
        return cuenta

    def entrar(self, rol: str | None):
        cuenta = self.usuario(rol)
        self.client.force_login(cuenta)
        return cuenta
