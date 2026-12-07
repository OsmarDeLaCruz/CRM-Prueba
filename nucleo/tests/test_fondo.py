"""Color de fondo: de la empresa activa en un tono muy claro, crema con «Todas» y a elección de cada cuenta."""

from django.urls import reverse
from djangom import color as colores

from nucleo import color
from nucleo.empresa import SESION_EMPRESA
from nucleo.models import FichaUsuario
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Fondo(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cdm.color_primario = "#1d4ed8"
        self.cdm.save()
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.otra = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.dir)

    def fondo(self, r) -> str:
        return r.content.decode().split("--dm-fondo: ")[1].split(";")[0]

    def test_todas_las_empresas_lleva_crema_no_blanco(self):
        self.assertEqual(self.fondo(self.client.get(reverse("inicio"))), color.FONDO_TODAS)

    def test_con_empresa_es_un_tono_muy_claro_de_su_color(self):
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        esperado = colores.mezclar("#1d4ed8", "#ffffff", color.TINTE_EMPRESA)
        self.assertEqual(self.fondo(self.client.get(reverse("inicio"))), esperado)

    def test_cada_cuenta_elige_el_suyo_y_no_afecta_a_las_demas(self):
        r = self.client.post(reverse("cambiar_fondo"), {"color": "#3b82c4"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.dir.ficha_coebsa.color_fondo, "#3b82c4")
        self.assertEqual(self.fondo(self.client.get(reverse("inicio"))), color.fondo("", "#3b82c4"))
        self.client.force_login(self.otra)
        self.assertEqual(self.fondo(self.client.get(reverse("inicio"))), color.FONDO_TODAS)

    def test_el_fondo_gana_a_los_tokens_que_traen_los_modulos_de_djangom(self):
        """periodo.css (la lista del CRM), importar.css o auditoria.css redefinen --dm-fondo en :root y se cargan después
        del estilo del marco: este debe pesar más para que la pantalla no vuelva al gris de fábrica (2026-11-12)."""
        self.client.post(reverse("cambiar_fondo"), {"color": "#3b82c4"})
        r = self.client.get(reverse("comercial:crm"))
        html = r.content.decode()
        self.assertIn("djangom/periodo/periodo.css", html)
        self.assertIn(":root:root { ", html)
        self.assertEqual(self.fondo(r), color.fondo("", "#3b82c4"))

    def test_otro_color_y_volver_al_de_la_empresa(self):
        self.client.post(reverse("cambiar_fondo"), {"usar_otro": "1", "color_otro": "#2F9E6E", "color": ""})
        self.assertEqual(FichaUsuario.objects.get(usuario=self.dir).color_fondo, "#2f9e6e")
        self.client.post(reverse("cambiar_fondo"), {"color": ""})
        self.assertEqual(FichaUsuario.objects.get(usuario=self.dir).color_fondo, "")

    def test_un_color_invalido_no_se_guarda(self):
        self.client.post(reverse("cambiar_fondo"), {"color": "rojo; background: url(x)"})
        self.assertFalse(FichaUsuario.objects.filter(usuario=self.dir).exists())

    def test_el_menu_de_cuenta_trae_las_muestras(self):
        r = self.client.get(reverse("inicio"))
        self.assertContains(r, f'action="{reverse("cambiar_fondo")}"')
        self.assertContains(r, 'aria-label="Crema"')

    def test_el_texto_tenue_se_lee_sobre_cualquier_fondo(self):
        tenue = "#5a6472"
        fondos = [color.FONDO_TODAS, color.fondo("#004156"), color.fondo("#1d4ed8")]
        fondos += [color.fondo("", base) for _, _, base in color.FONDOS]
        for f in fondos:
            self.assertGreaterEqual(colores.contraste(tenue, f), colores.AA, f)
