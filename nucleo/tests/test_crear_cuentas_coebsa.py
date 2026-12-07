import os
import tempfile
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from djangom import permisos
from djangom.web.contrasena_temporal import tiene_contrasena_temporal

from nucleo.cuentas_iniciales import CUENTAS


def correr(**opciones):
    salida = StringIO()
    call_command("crear_cuentas_coebsa", stdout=salida, **opciones)
    return salida.getvalue()


class CrearCuentasCoebsa(TestCase):
    def setUp(self):
        self.archivo = os.path.join(tempfile.mkdtemp(), "contrasenas.txt")

    def test_crea_cada_cuenta_con_rol_y_contrasena_temporal(self):
        correr(salida=self.archivo)
        User = get_user_model()
        self.assertEqual(User.objects.filter(email__in=[c[0] for c in CUENTAS]).count(), len(CUENTAS))
        texto = open(self.archivo, encoding="utf-8").read()
        for correo, _, _, rol in CUENTAS:
            u = User.objects.get(username=correo)
            self.assertEqual(permisos.rol_de_cuenta(u).clave, rol)
            self.assertTrue(tiene_contrasena_temporal(u))
            self.assertIn(correo, texto)
            clave = texto.split(f"Usuario: {correo}\n  Contraseña temporal: ")[1].split("\n")[0]
            self.assertEqual(len(clave), 16)
            self.assertTrue(u.check_password(clave))

    def test_no_incluye_a_ivan(self):
        self.assertNotIn("ivabascal@coebsa.com", [c[0] for c in CUENTAS])

    def test_simular_no_guarda_ni_escribe(self):
        correr(simular=True)
        self.assertFalse(get_user_model().objects.filter(email__in=[c[0] for c in CUENTAS]).exists())
        self.assertFalse(os.path.exists(self.archivo))

    def test_las_existentes_no_se_tocan(self):
        User = get_user_model()
        User.objects.create_user(username="direccion@coebsa.com", email="direccion@coebsa.com", password="x")
        correr(salida=self.archivo)
        self.assertTrue(User.objects.get(username="direccion@coebsa.com").check_password("x"))
        self.assertNotIn("direccion@coebsa.com", open(self.archivo, encoding="utf-8").read())

    def test_sin_salida_ni_simular_falla(self):
        with self.assertRaises(CommandError):
            correr()
