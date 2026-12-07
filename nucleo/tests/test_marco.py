import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse
from djangom.ui.menu import Seccion

from nucleo import marco
from nucleo.empresa import SESION_EMPRESA, empresa_activa, empresa_por_defecto, filtrar_por_empresa
from nucleo.models import RazonSocial, TerminosCondiciones

from .base import Base

RUTAS_INTERNAS = [e.url for _, e in marco.entradas()]


def planas(riel):
    return [e for x in riel for e in (x.entradas if isinstance(x, Seccion) else [x])]


RUTAS_CONFIG = [
    "configuracion:inicio", "configuracion:razones", "configuracion:razon_nueva", "configuracion:parametros",
    "configuracion:terminos", "configuracion:terminos_nuevos", "configuracion:usuarios", "configuracion:usuario_nuevo",
]


class Login(Base):
    def test_sin_sesion_va_al_login(self):
        respuesta = self.client.get("/")
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta["Location"].startswith(reverse("login")))

    def test_entrar_lleva_al_inicio(self):
        self.usuario("direccion", "dir@prueba.mx")
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        respuesta = self.client.post(reverse("login"), {"username": "dir@prueba.mx", "password": "x-no-importa-123"})
        self.assertRedirects(respuesta, reverse("inicio"))
        self.assertContains(self.client.get("/"), "Accesos rápidos")

    def test_contrasena_equivocada(self):
        self.usuario("direccion", "dir@prueba.mx")
        respuesta = self.client.post(reverse("login"), {"username": "dir@prueba.mx", "password": "otra"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lleva_el_logo_y_el_color_de_coebsa(self):
        pagina = self.client.get(reverse("login"))
        self.assertContains(pagina, 'nucleo/marca/coebsa-logo.png" alt="COEBSA"')
        self.assertContains(pagina, ".dm-btn-primario { background: #004156; }")
        self.assertContains(pagina, 'name="username"')

    def test_favicon_sin_sesion(self):
        self.assertEqual(self.client.get("/favicon.ico").status_code, 301)


class MenuDireccion(Base):
    def setUp(self):
        self.entrar("direccion")

    def test_cada_ruta_del_menu_responde(self):
        for nombre in ["inicio", "buscar", "portal:inicio", *RUTAS_INTERNAS, *RUTAS_CONFIG]:
            with self.subTest(nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)

    def test_menu_completo_en_la_barra(self):
        html = self.client.get("/").content.decode()
        for _, entrada in marco.entradas():
            self.assertIn(reverse(entrada.url), html)
        self.assertIn(reverse("configuracion:inicio"), html)
        for titulo in ("Comercial", "Operación", "Almacén", "Compras", "Catálogos"):
            self.assertIn(titulo, html)

    def test_pagina_en_construccion_marca_su_entrada(self):
        # La primera entrada que siga en construcción: cada área reemplaza las suyas con pantallas reales.
        for _, entrada in marco.entradas():
            respuesta = self.client.get(reverse(entrada.url))
            if "nucleo/en_construccion.html" in [t.name for t in respuesta.templates]:
                break
        else:
            self.skipTest("Ya no queda ninguna página en construcción.")
        self.assertContains(respuesta, "en construcción")
        activas = [e for _, lista, _ in respuesta.context["marco"].menu["grupos"] for e in lista if e.activo]
        self.assertEqual([e.nombre for e in activas], [entrada.nombre])

    def test_riel_en_secciones_con_configuracion_al_pie(self):
        respuesta = self.client.get("/")
        m = respuesta.context["marco"].menu
        riel = m["riel"]
        self.assertEqual(riel[0].nombre, "Inicio")
        self.assertEqual([s.titulo for s in riel[1:]], [g.titulo for g in marco.MENU])
        self.assertEqual([e.nombre for e in planas(riel[1:])], [e.nombre for g in marco.MENU for e in g.entradas])
        self.assertEqual([e.nombre for e in m["pie"]], ["Configuración"])
        self.assertContains(respuesta, 'class="dm-riel-seccion-titulo"', count=len(marco.MENU))
        self.assertContains(respuesta, 'data-dm-ir="Configuración"', count=1)
        self.assertNotContains(respuesta, "dm-riel-usuario")  # la cuenta va en la barra superior

    def test_configuracion_activa_en_el_pie(self):
        m = self.client.get(reverse("configuracion:inicio")).context["marco"].menu
        self.assertEqual([e.activa for e in m["pie"]], [True])
        self.assertFalse(any(e.activa for e in planas(m["riel"])))

    def test_gana_la_entrada_mas_larga(self):
        respuesta = self.client.get(reverse("comercial:forecast"))
        m = respuesta.context["marco"].menu
        self.assertEqual([e.nombre for e in planas(m["riel"]) if e.activa], ["Forecast"])
        self.assertEqual(m["activa"].grupo, "Comercial")
        self.assertContains(respuesta, 'data-dm-ir="Forecast" data-dm-atajo="f" aria-current="page"')
        inicio = self.client.get("/").context["marco"].menu
        self.assertEqual([e.nombre for e in planas(inicio["riel"]) if e.activa], ["Inicio"])

    def test_migas_area_y_pantalla(self):
        respuesta = self.client.get(reverse("comercial:forecast"))
        self.assertContains(respuesta, '<nav class="dm-migas" aria-label="Ruta">')
        menu = respuesta.context["marco"].menu
        self.assertEqual(marco.migas(menu), [("Comercial", None), ("Forecast", reverse("comercial:forecast"))])
        self.assertEqual(marco.migas(menu, "F-1")[-1], ("F-1", None))
        self.assertEqual(marco.migas(menu, [("Edición", None)])[-1], ("Edición", None))

    def test_paleta_y_disparador(self):
        respuesta = self.client.get("/")
        self.assertContains(respuesta, "data-dm-paleta-abrir")
        self.assertContains(respuesta, "data-dm-paleta ")
        self.assertNotContains(respuesta, "co-buscar")

    def test_buscar_json(self):
        respuesta = self.client.get(reverse("buscar"), {"q": "bomba"}, HTTP_ACCEPT="application/json")
        self.assertEqual(respuesta.json(), {"ok": True, "q": "bomba", "resultados": []})


class ClientePortal(Base):
    def setUp(self):
        self.entrar("cliente_portal")

    def test_inicio_lo_manda_al_portal(self):
        self.assertRedirects(self.client.get("/"), reverse("portal:inicio"))

    def test_sin_acceso_a_lo_interno(self):
        for nombre in ["buscar", *RUTAS_INTERNAS, *RUTAS_CONFIG]:
            with self.subTest(nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)

    def test_riel_solo_portal(self):
        respuesta = self.client.get(reverse("portal:inicio"))
        riel = respuesta.context["marco"].menu["riel"]
        self.assertEqual([(e.nombre, e.activa) for e in riel], [("Portal", True)])
        self.assertNotContains(respuesta, "data-dm-paleta-abrir")
        self.assertNotContains(respuesta, 'hx-get="/avisos/"')

    def test_menu_sin_lo_interno(self):
        respuesta = self.client.get(reverse("portal:inicio"))
        self.assertEqual(respuesta.status_code, 200)
        menu = respuesta.context["marco"].menu
        self.assertEqual(menu["grupos"], [])
        self.assertIsNone(menu["inicio"])
        self.assertIsNone(menu["configuracion"])
        self.assertNotContains(respuesta, 'name="empresa"')


class SinRol(Base):
    def test_sin_rol_no_ve_nada(self):
        self.entrar(None)
        self.assertEqual(self.client.get("/").status_code, 403)
        self.assertEqual(self.client.get(reverse("comercial:cotizaciones")).status_code, 403)


class EmpresaActiva(Base):
    def setUp(self):
        self.entrar("ventas")
        self.coe = RazonSocial.objects.create(nombre="Conexiones", nombre_corto="COEBSA", prefijo_folios="COE")
        self.cdm = RazonSocial.objects.create(nombre="CDM Pumps", nombre_corto="CDM", prefijo_folios="CDM")

    def test_elegir_y_volver_a_todas(self):
        destino = reverse("comercial:cotizaciones")
        respuesta = self.client.post(reverse("cambiar_empresa"), {"empresa": self.cdm.pk, "next": destino})
        self.assertRedirects(respuesta, destino)
        self.assertEqual(self.client.session[SESION_EMPRESA], self.cdm.pk)
        pagina = self.client.get(destino)
        self.assertEqual(pagina.context["marco"].empresa, self.cdm)
        self.assertContains(pagina, f'<option value="{self.cdm.pk}" selected>')
        self.client.post(reverse("cambiar_empresa"), {"empresa": ""})
        self.assertNotIn(SESION_EMPRESA, self.client.session)

    def test_empresa_inexistente_no_cambia(self):
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.cdm.pk})
        self.client.post(reverse("cambiar_empresa"), {"empresa": "999"})
        self.assertEqual(self.client.session[SESION_EMPRESA], self.cdm.pk)

    def test_next_ajeno_no_se_sigue(self):
        respuesta = self.client.post(reverse("cambiar_empresa"), {"empresa": "", "next": "https://otro.com/"})
        self.assertEqual(respuesta["Location"], "/")

    def test_solo_por_post(self):
        # SoloPostAPantallaMiddleware manda un GET a una acción POST de vuelta a una página: no cambia nada.
        self.client.get(reverse("cambiar_empresa"), {"empresa": self.cdm.pk})
        self.assertNotIn(SESION_EMPRESA, self.client.session)

    def test_helpers(self):
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.coe.pk})
        request = self.client.get("/").wsgi_request
        self.assertEqual(empresa_activa(request), self.coe)
        TerminosCondiciones.objects.create(nombre="A", texto="a", razon_social=self.coe)
        TerminosCondiciones.objects.create(nombre="B", texto="b", razon_social=self.cdm)
        filtrados = filtrar_por_empresa(TerminosCondiciones.objects.all(), request)
        self.assertEqual([t.nombre for t in filtrados], ["A"])
        self.assertEqual(empresa_por_defecto(request), self.coe)

    def test_con_todas_el_documento_nuevo_propone_coebsa(self):
        request = self.client.get("/").wsgi_request
        self.assertIsNone(empresa_activa(request))
        self.assertEqual(empresa_por_defecto(request).prefijo_folios, "COE")

    def test_empresa_desactivada_vuelve_a_todas(self):
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.cdm.pk})
        RazonSocial.objects.filter(pk=self.cdm.pk).update(activo=False)
        request = self.client.get("/").wsgi_request
        self.assertIsNone(request.session.get(SESION_EMPRESA))
        self.assertEqual(TerminosCondiciones.objects.count(), filtrar_por_empresa(TerminosCondiciones.objects.all(), request).count())
        self.assertEqual(empresa_por_defecto(request), self.coe)


class ColorDeEmpresa(Base):
    """Con una empresa activa con color, el marco redefine los tokens --dm-*; con «Todas» o sin color, los neutros."""

    def setUp(self):
        self.entrar("ventas")
        self.cdm = RazonSocial.objects.create(nombre="CDM Pumps", nombre_corto="CDM", prefijo_folios="CDM",
                                              color_primario="#9A3412")
        self.ifb = RazonSocial.objects.create(nombre="IFB", nombre_corto="IFB", prefijo_folios="IFB")
        self.destino = reverse("comercial:cotizaciones")

    def test_tokens_y_distintivo_con_empresa_activa(self):
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.cdm.pk})
        pagina = self.client.get(self.destino)
        self.assertContains(pagina, "<style>:root:root { --dm-primario: #9a3412;")
        self.assertContains(pagina, "--dm-riel-fondo: ")  # el riel se tiñe con la marca
        self.assertContains(pagina, 'class="co-punto" style="background: #9A3412"', count=2)  # el selector de la barra y el del menú de cuenta (teléfono)
        self.assertContains(pagina, '<span class="dm-riel-monograma" aria-hidden="true">CDM</span>')

    def test_logo_de_la_empresa_en_lugar_del_monograma(self):
        RazonSocial.objects.filter(pk=self.cdm.pk).update(logo="razones/cdm.png")
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.cdm.pk})
        pagina = self.client.get(self.destino)
        self.assertContains(pagina, 'class="dm-riel-marca-imagen" src="/media/razones/cdm.png" alt="CDM"')
        self.assertNotContains(pagina, "dm-riel-monograma")

    def test_con_todas_va_el_logo_de_coebsa(self):
        pagina = self.client.get(self.destino)
        self.assertContains(pagina, 'class="dm-riel-marca-imagen" src="/static/nucleo/marca/coebsa-logo.png" alt="COEBSA"')
        self.assertNotContains(pagina, "dm-riel-monograma")

    def test_con_todas_va_el_color_de_coebsa(self):
        RazonSocial.objects.create(nombre="COEBSA", nombre_corto="COEBSA", prefijo_folios="COE", color_primario="#004156")
        pagina = self.client.get(self.destino)
        self.assertContains(pagina, "<style>:root:root { --dm-primario: #004156;")

    def test_neutro_con_todas_o_sin_color(self):
        pagina = self.client.get(self.destino)
        self.assertNotContains(pagina, "--dm-primario")  # el :root solo lleva el fondo crema
        self.assertNotContains(pagina, "co-punto")
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.ifb.pk})
        pagina = self.client.get(self.destino)
        self.assertNotContains(pagina, "--dm-primario")  # el :root solo lleva el fondo crema
        self.assertNotContains(pagina, "co-punto")


class SinJsEnLinea(SimpleTestCase):
    def test_plantillas_sin_manejadores_en_linea(self):
        """CSP estricta: nada de onclick= y similares en las plantillas del proyecto (el JS va en archivos con defer)."""
        raiz = Path(settings.BASE_DIR)
        for plantilla in raiz.glob("*/templates/**/*.html"):
            with self.subTest(str(plantilla.relative_to(raiz))):
                self.assertIsNone(re.search(r"\son[a-z]+=", plantilla.read_text(encoding="utf-8")))


class Atajos(Base):
    def test_una_letra_sin_choques(self):
        todas = (marco.INICIO, marco.PORTAL, marco.CONFIGURACION, *(e for g in marco.MENU for e in g.entradas))
        atajos = [e.atajo for e in todas if e.atajo]
        self.assertTrue(all(len(a) == 1 and a.islower() for a in atajos))
        self.assertEqual(len(atajos), len(set(atajos)))
