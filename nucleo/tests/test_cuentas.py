"""Llevar las cuentas de una base a otra (exportar_cuentas / importar_cuentas): contraseñas, roles y empresas."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import CommandError, call_command
from django.test import TestCase

from abasto.models import Autorizador
from nucleo import cuentas
from nucleo.models import AjustePermisos, FichaUsuario, RazonSocial
from nucleo.tests import fabrica

User = get_user_model()


class Cuentas(TestCase):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.grupo = Group.objects.get_or_create(name="Ventas")[0]
        self.ana = User.objects.create_user("ana", "ana@coebsa.com", "clave-de-ana", first_name="Ana", last_name="Pérez")
        self.ana.groups.add(self.grupo)
        self.ana.user_permissions.add(Permission.objects.get(content_type__app_label="auth", codename="view_user"))
        ficha = FichaUsuario.objects.create(usuario=self.ana, telefono="3312345678", color_fondo="#3b82c4", barra_fija=False)
        ficha.razones.set([self.cdm])
        AjustePermisos.objects.create(usuario=self.ana, modulos={"compras": "V"}, banderas={"ver_forecast": True})
        Autorizador.objects.create(usuario=self.ana, monto_maximo="5000", activo=True)
        self.jefe = User.objects.create_superuser("jefe", "jefe@coebsa.com", "clave-del-jefe")
        self.archivo = Path(tempfile.mkdtemp()) / "cuentas.json"

    def exportar(self):
        call_command("exportar_cuentas", str(self.archivo), stdout=StringIO())
        return json.loads(self.archivo.read_text(encoding="utf-8"))

    def vaciar(self):
        """Como una base de producción nueva: sin cuentas y con sus empresas con otros ids."""
        User.objects.all().delete()

    def test_exporta_lo_que_define_a_la_cuenta(self):
        datos = self.exportar()
        ana = next(c for c in datos["cuentas"] if c["username"] == "ana")
        self.assertEqual((ana["grupos"], ana["permisos"], ana["email"]), (["Ventas"], ["auth.view_user"], "ana@coebsa.com"))
        self.assertEqual(ana["ficha"], {"telefono": "3312345678", "color_fondo": "#3b82c4", "barra_fija": False, "razones": ["CDM"]})
        self.assertEqual(ana["ajuste_permisos"], {"modulos": {"compras": "V"}, "banderas": {"ver_forecast": True}})
        self.assertEqual(ana["autorizador"], {"monto_maximo": "5000.00", "activo": True})
        self.assertTrue(next(c for c in datos["cuentas"] if c["username"] == "jefe")["is_superuser"])

    def test_la_cuenta_importada_entra_con_su_misma_contrasena(self):
        self.exportar()
        self.vaciar()
        salida = StringIO()
        call_command("importar_cuentas", str(self.archivo), stdout=salida)
        self.assertIn("2 cuentas creadas", salida.getvalue())
        self.assertTrue(self.client.login(username="ana", password="clave-de-ana"))  # el cifrado viaja tal cual
        self.assertTrue(self.client.login(username="jefe", password="clave-del-jefe"))

    def test_conserva_rol_permisos_empresas_y_ajustes(self):
        self.exportar()
        self.vaciar()
        call_command("importar_cuentas", str(self.archivo), stdout=StringIO())
        ana = User.objects.get(username="ana")
        self.assertEqual(list(ana.groups.values_list("name", flat=True)), ["Ventas"])
        self.assertEqual([p.codename for p in ana.user_permissions.all()], ["view_user"])
        self.assertEqual((ana.first_name, ana.last_name, ana.is_active), ("Ana", "Pérez", True))
        self.assertEqual(list(ana.ficha_coebsa.razones.values_list("prefijo_folios", flat=True)), ["CDM"])
        self.assertEqual((ana.ficha_coebsa.color_fondo, ana.ficha_coebsa.barra_fija), ("#3b82c4", False))
        self.assertEqual(ana.ajuste_permisos.modulos, {"compras": "V"})
        self.assertEqual(ana.autorizador.monto_maximo, 5000)
        self.assertTrue(User.objects.get(username="jefe").is_superuser)

    def test_una_cuenta_que_ya_existe_no_se_toca(self):
        self.exportar()
        self.ana.first_name = "Cambiada aquí"
        self.ana.save()
        salida = StringIO()
        call_command("importar_cuentas", str(self.archivo), stdout=salida)
        self.assertEqual(User.objects.get(username="ana").first_name, "Cambiada aquí")
        self.assertIn("2 ya existían y no se tocaron", salida.getvalue())

    def test_las_empresas_se_buscan_por_prefijo_no_por_id(self):
        self.exportar()
        self.vaciar()
        RazonSocial.objects.filter(prefijo_folios="CDM").delete()
        informe = cuentas.cargar(json.loads(self.archivo.read_text(encoding="utf-8")))
        self.assertIn("la empresa CDM no existe en esta base", informe["avisos"][0])
        self.assertEqual(User.objects.get(username="ana").ficha_coebsa.razones.count(), 0)

    def test_simular_no_crea_nada(self):
        self.exportar()
        self.vaciar()
        salida = StringIO()
        call_command("importar_cuentas", str(self.archivo), "--simular", stdout=salida)
        self.assertIn("2 cuentas por crear", salida.getvalue())
        self.assertEqual(User.objects.count(), 0)

    def test_un_archivo_que_no_es_de_esta_version_se_rechaza(self):
        self.archivo.write_text(json.dumps({"version": 99, "cuentas": []}), encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "Versión de cuentas desconocida"):
            call_command("importar_cuentas", str(self.archivo), stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("importar_cuentas", str(self.archivo.parent / "no-existe.json"), stdout=StringIO())
