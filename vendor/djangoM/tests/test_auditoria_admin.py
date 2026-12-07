"""djangom.auditoria: el system check que avisa si un modelo auditado se edita desde el admin de Django.

T3-08 de la auditoría de CRM (2026-11-08), hatch-crm 749b757 y af5069b: las transcripciones se corregían en el admin
y la bitácora no se enteraba.
"""

from django.contrib import admin
from django.contrib.admin.sites import all_sites
from django.test import SimpleTestCase, override_settings

from djangom.auditoria.checks import revisar_admin
from tests.app_prueba.models import Caso, Ficha, Nota


class SoloConsulta(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class SoloSinBorrar(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class AdminAuditadoTests(SimpleTestCase):
    def sitio(self, registros):
        sitio = admin.AdminSite(name="prueba_auditoria")
        for modelo, clase in registros.items():
            sitio.register(modelo, clase)
        self.addCleanup(all_sites.discard, sitio)
        return sitio

    def avisos(self):
        return [a for a in revisar_admin() if a.id == "djangom_auditoria.W001"]

    def test_auditado_editable_avisa(self):
        self.sitio({Caso: admin.ModelAdmin})
        (aviso,) = self.avisos()
        self.assertIn("app_prueba.Caso", aviso.msg)
        self.assertIn("alta, cambio, borrado", aviso.msg)

    def test_solo_lo_que_queda_permitido(self):
        self.sitio({Caso: SoloSinBorrar})
        (aviso,) = self.avisos()
        self.assertIn("permite alta, cambio:", aviso.msg)

    def test_solo_consulta_no_avisa(self):
        self.sitio({Caso: SoloConsulta})
        self.assertEqual(self.avisos(), [])

    def test_no_auditado_no_avisa(self):
        self.sitio({Nota: admin.ModelAdmin})
        self.assertEqual(self.avisos(), [])

    @override_settings(DJANGOM={"AUDITORIA_MODELOS": {"app_prueba.ficha": "registros"}})
    def test_auditoria_modelos_cuenta_como_auditado(self):
        self.sitio({Ficha: admin.ModelAdmin})
        (aviso,) = self.avisos()
        self.assertIn("app_prueba.Ficha", aviso.msg)

    def test_los_admin_de_djangom_no_avisan(self):
        self.assertEqual(self.avisos(), [])
