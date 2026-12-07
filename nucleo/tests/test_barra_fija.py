"""Preferencia de la barra lateral de la cuenta (FichaUsuario.barra_fija) y su vista `cambiar_barra`. El botón que la
suelta o la fija está en el riel (nucleo.js, probado en test_reunion_13nov)."""

from django.urls import reverse

from nucleo.models import FichaUsuario
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class BarraFija(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.dir = self.entrar("direccion")

    def test_sin_ficha_la_barra_es_fija(self):
        self.assertFalse(FichaUsuario.objects.filter(usuario=self.dir).exists())
        self.assertTrue(self.client.get(reverse("inicio")).context["marco"].barra_fija)

    def test_soltarla_y_volver_a_fijarla(self):
        r = self.client.post(reverse("cambiar_barra"), {"fija": "0", "next": "/configuracion/"})
        self.assertRedirects(r, "/configuracion/", fetch_redirect_response=False)
        self.assertFalse(self.dir.ficha_coebsa.barra_fija)
        self.assertFalse(self.client.get(reverse("inicio")).context["marco"].barra_fija)
        self.client.post(reverse("cambiar_barra"), {"fija": "1"})
        self.dir.ficha_coebsa.refresh_from_db()
        self.assertTrue(self.dir.ficha_coebsa.barra_fija)

    def test_con_fetch_o_htmx_responde_204(self):
        r = self.client.post(reverse("cambiar_barra"), {"fija": "0"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.status_code, 204)
        r = self.client.post(reverse("cambiar_barra"), {"fija": "1"}, HTTP_HX_REQUEST="true")
        self.assertEqual(r.status_code, 204)
        self.assertTrue(FichaUsuario.objects.get(usuario=self.dir).barra_fija)

    def test_no_toca_las_otras_preferencias_ni_otras_cuentas(self):
        otra = self.usuario("ventas", "vende@prueba.mx")
        FichaUsuario.objects.create(usuario=self.dir, color_fondo="#3b82c4")
        self.client.post(reverse("cambiar_barra"), {"fija": "0"})
        ficha = FichaUsuario.objects.get(usuario=self.dir)
        self.assertEqual((ficha.barra_fija, ficha.color_fondo), (False, "#3b82c4"))
        self.client.force_login(otra)
        self.assertTrue(self.client.get(reverse("inicio")).context["marco"].barra_fija)

    def test_get_no_cambia_nada(self):
        """htmx recibe el 405; el navegador, la pantalla más cercana (SoloPostAPantallaMiddleware de djangoM)."""
        self.assertEqual(self.client.get(reverse("cambiar_barra"), HTTP_HX_REQUEST="true").status_code, 405)
        self.assertEqual(self.client.get(reverse("cambiar_barra"), {"fija": "0"}).status_code, 302)
        self.assertFalse(FichaUsuario.objects.filter(usuario=self.dir).exists())

    def test_anonimo_no_puede(self):
        self.client.logout()
        r = self.client.post(reverse("cambiar_barra"), {"fija": "0"})
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r["Location"])
        self.assertFalse(FichaUsuario.objects.exists())

    def test_next_externo_no_redirige_afuera(self):
        for destino in ("https://otro.sitio/x", "//otro.sitio/x", "/\\otro.sitio/x"):
            r = self.client.post(reverse("cambiar_barra"), {"fija": "0", "next": destino})
            self.assertRedirects(r, "/", fetch_redirect_response=False)


class SoltarLaBarraSinEsperarAQuitarElCursor(Base):
    """Tarea 24 del 30 de noviembre: al soltar la barra con el cursor encima, el riel se cierra al momento y solo se abre
    de nuevo cuando el cursor sale y vuelve. La conducta del script se probó con el DOM (jsdom); aquí se cuida que el script
    y la hoja de estilos sigan juntos."""

    def archivo(self, nombre):
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "static" / "nucleo" / nombre).read_text(encoding="utf-8")

    def test_el_script_cierra_al_soltar_y_lo_quita_al_salir_el_cursor(self):
        js = self.archivo("nucleo.js")
        self.assertIn('"co-riel-soltando"', js)
        self.assertIn('riel.addEventListener("mouseleave", terminar)', js)
        self.assertIn("if (suelto) cerrarAlSoltar();", js)

    def test_la_hoja_gana_al_hover_del_riel_solo_mientras_se_suelta(self):
        css = self.archivo("nucleo.css")
        self.assertIn("html.co-riel-suelto.co-riel-soltando .dm-riel:hover", css)
        self.assertIn("box-shadow: none; transition-delay: 0ms", css)

    def test_el_script_no_tiene_errores_de_sintaxis(self):
        import shutil
        import subprocess

        if shutil.which("node") is None:
            self.skipTest("sin node")
        r = subprocess.run(["node", "--check", str(__import__("pathlib").Path(__file__).resolve().parents[1]
                                                   / "static" / "nucleo" / "nucleo.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[:300])


class ModoOscuro(Base):
    """Tarea 25 del 30 de noviembre: botón de modo oscuro en el menú de cuenta, por cuenta, que contempla el fondo elegido."""

    def setUp(self):
        fabrica.razon("COE")
        self.dir = self.entrar("direccion")

    def estilo(self):
        return self.client.get(reverse("inicio")).context["marco"].estilo

    def test_por_defecto_es_claro_y_el_menu_ofrece_el_modo_oscuro(self):
        r = self.client.get(reverse("inicio"))
        self.assertFalse(r.context["marco"].tema_oscuro)
        self.assertContains(r, "Modo oscuro")
        self.assertContains(r, reverse("cambiar_tema"))
        self.assertNotIn("color-scheme: dark", str(r.context["marco"].estilo))

    def test_activarlo_lo_recuerda_y_pone_la_paleta_oscura(self):
        r = self.client.post(reverse("cambiar_tema"), {"oscuro": "1", "next": "/configuracion/"})
        self.assertRedirects(r, "/configuracion/", fetch_redirect_response=False)
        self.assertTrue(self.dir.ficha_coebsa.tema_oscuro)
        estilo = str(self.estilo())
        self.assertIn("color-scheme: dark;", estilo)
        self.assertIn("--dm-fondo: #0f1319;", estilo)  # predeterminado: fondo neutro, sin tinte de empresa ni crema
        self.assertContains(self.client.get(reverse("inicio")), "Modo claro")

    def test_volver_al_claro(self):
        self.client.post(reverse("cambiar_tema"), {"oscuro": "1"})
        self.client.post(reverse("cambiar_tema"), {"oscuro": "0"})
        self.assertFalse(self.dir.ficha_coebsa.tema_oscuro)
        self.assertNotIn("color-scheme: dark", str(self.estilo()))

    def test_el_color_de_fondo_elegido_se_contempla_en_oscuro_y_el_predeterminado_no(self):
        self.client.post(reverse("cambiar_tema"), {"oscuro": "1"})
        neutro = str(self.estilo())
        self.client.post(reverse("cambiar_fondo"), {"color": "#3b82c4"})
        elegido = str(self.estilo())
        self.assertIn("--dm-fondo: #0f1319;", neutro)
        self.assertNotIn("--dm-fondo: #0f1319;", elegido)
        self.client.post(reverse("cambiar_fondo"), {"color": ""})  # vuelve a «según la empresa»
        self.assertIn("--dm-fondo: #0f1319;", str(self.estilo()))

    def test_la_marca_de_la_empresa_activa_se_aclara_para_leerse(self):
        from nucleo.models import RazonSocial

        RazonSocial.objects.filter(prefijo_folios="COE").update(color_primario="#004156")
        self.client.post(reverse("cambiar_tema"), {"oscuro": "1"})
        estilo = str(self.estilo())
        self.assertNotIn("--dm-primario: #004156;", estilo)  # el azul oscuro de COEBSA no se lee sobre fondo oscuro
        self.assertIn("--dm-primario: #", estilo)

    def test_cada_cuenta_tiene_el_suyo(self):
        self.client.post(reverse("cambiar_tema"), {"oscuro": "1"})
        otro = self.usuario("ventas", "v@t.mx")
        self.client.force_login(otro)
        self.assertFalse(self.client.get(reverse("inicio")).context["marco"].tema_oscuro)
