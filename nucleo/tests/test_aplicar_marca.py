"""aplicar_marca: lo vacío o provisional recibe la marca real; lo capturado en Configuración se queda."""

import io
import shutil
import tempfile

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from nucleo.management.commands.aplicar_marca import DIRECCION_PROVISIONAL
from nucleo.management.commands.sembrar_demo import logo_provisional, logo_real
from nucleo.models import RazonSocial

DIRECCION = "Calle 8-A No. 1580, Col. Ferrocarril, 44440 Guadalajara, Jal."


class AplicarMarca(TestCase):
    def setUp(self):
        carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=carpeta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def razon(self, prefijo, nombre, *, logo=None, **campos):
        razon = RazonSocial.objects.create(prefijo_folios=prefijo, nombre_corto=nombre, nombre=nombre, **campos)
        if logo:
            razon.logo.save(f"{prefijo.lower()}.png", ContentFile(logo))
        return razon

    def aplicar(self):
        salida = io.StringIO()
        call_command("aplicar_marca", stdout=salida)
        return salida.getvalue()

    def leer(self, razon):
        razon.refresh_from_db()
        with razon.logo.open("rb") as archivo:
            return archivo.read()

    def test_lo_provisional_se_reemplaza_y_correrlo_otra_vez_no_cambia_nada(self):
        coe = self.razon("COE", "COEBSA", logo=logo_provisional("COEBSA"), color_primario="#14505F",
                         direccion=DIRECCION_PROVISIONAL["COE"])
        ifb = self.razon("IFB", "IFB", logo=logo_provisional("IFB"), color_primario="#1D4ED8")
        self.aplicar()
        self.assertEqual(self.leer(coe), logo_real("COE"))
        self.assertEqual(coe.color_primario, "#004156")
        self.assertEqual(coe.direccion, DIRECCION)
        self.assertEqual(coe.telefono, "(33) 3162 1511")
        self.assertEqual(coe.sitio, "coebsa.com")
        self.assertEqual(self.leer(ifb), logo_real("IFB"))
        self.assertEqual(ifb.color_primario, "#00C6AD")

        logo, actualizado = coe.logo.name, coe.actualizado
        self.assertIn("COEBSA: sin cambios", self.aplicar())
        coe.refresh_from_db()
        self.assertEqual((coe.logo.name, coe.actualizado), (logo, actualizado))

    def test_lo_vacio_se_llena(self):
        coe = self.razon("COE", "COEBSA")
        self.aplicar()
        self.assertEqual(self.leer(coe), logo_real("COE"))
        self.assertEqual((coe.color_primario, coe.direccion), ("#004156", DIRECCION))

    def test_lo_capturado_no_se_pisa(self):
        propio = b"logo subido en Configuracion"
        coe = self.razon("COE", "COEBSA", logo=propio, color_primario="#123456", direccion="Av. Vallarta 1",
                         telefono="33 1111 2222", sitio="otro.mx")
        self.aplicar()
        self.assertEqual(self.leer(coe), propio)
        self.assertEqual((coe.color_primario, coe.direccion, coe.telefono, coe.sitio),
                         ("#123456", "Av. Vallarta 1", "33 1111 2222", "otro.mx"))

    def test_cdm_sigue_provisional(self):
        logo = logo_provisional("CDM")
        cdm = self.razon("CDM", "CDM Pumps", logo=logo, color_primario="#9A3412")
        self.aplicar()
        self.assertEqual(self.leer(cdm), logo)
        self.assertEqual(cdm.color_primario, "#9A3412")
