"""Acuerdos de la reunión del 6 de noviembre en Configuración: teléfono y empresas asignadas por usuario, eliminar una
cuenta sin historia, y el catálogo de familias de productos."""

from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from comercial import servicios as comercial
from nucleo import usuarios
from nucleo.empresa import SESION_EMPRESA
from nucleo.models import Familia
from nucleo.tests import fabrica
from nucleo.tests.base import Base


def png(nombre: str = "bomba.png") -> SimpleUploadedFile:
    archivo = BytesIO()
    Image.new("RGB", (8, 8), "#004156").save(archivo, "PNG")
    return SimpleUploadedFile(nombre, archivo.getvalue(), content_type="image/png")


class Usuarios(Base):
    def setUp(self):
        self.coe, self.cdm, self.ifb = fabrica.razon("COE"), fabrica.razon("CDM"), fabrica.razon("IFB")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.dir)

    def datos(self, **extra):
        return {"nombre": "Vera", "apellidos": "Ruiz", "correo": "vende@prueba.mx", "rol": "ventas",
                "rol_visto": "ventas", **extra}  # fmt: skip

    def test_alta_con_telefono_y_empresas(self):
        r = self.client.post(reverse("configuracion:usuario_nuevo"), {
            "nombre": "Nora", "apellidos": "Paz", "correo": "nora@prueba.mx", "rol": "compras",
            "telefono": " 33 1234 5678 ", "razones": [self.coe.pk, self.ifb.pk]})  # fmt: skip
        self.assertEqual(r.status_code, 200)
        ficha = get_user_model().objects.get(username="nora@prueba.mx").ficha_coebsa
        self.assertEqual(ficha.telefono, "33 1234 5678")
        self.assertEqual({e.prefijo_folios for e in ficha.razones.all()}, {"COE", "IFB"})

    def test_editar_guarda_la_ficha_y_el_listado_la_muestra(self):
        url = reverse("configuracion:usuario_editar", args=[self.vendedor.pk])
        r = self.client.post(url, self.datos(telefono="33 9999 0000", razones=[self.cdm.pk]))
        self.assertRedirects(r, reverse("configuracion:usuarios"))
        r = self.client.get(reverse("configuracion:usuarios"))
        self.assertContains(r, "33 9999 0000")
        self.assertContains(r, ">CDM<")
        r = self.client.get(url)
        self.assertEqual(r.context["form"]["telefono"].value(), "33 9999 0000")
        self.assertEqual(r.context["form"]["razones"].value(), [self.cdm.pk])
        # Los permisos se pintan como interruptores, que siguen siendo casillas del mismo formulario.
        self.assertContains(r, 'class="co-interruptor" type="checkbox" name="m-cotizaciones" value="V"')

    def test_sin_empresas_asignadas_trabaja_con_todas(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("inicio"))
        self.assertContains(r, "Todas las empresas")
        self.assertIsNone(r.context["marco"].empresa)
        self.assertEqual(len(r.context["marco"].empresas), 3)

    def test_con_empresas_asignadas_solo_elige_entre_esas(self):
        usuarios.guardar_ficha(self.vendedor, "", [self.cdm, self.ifb], self.dir)
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("inicio"))
        self.assertNotContains(r, "Todas las empresas")
        self.assertEqual([e.prefijo_folios for e in r.context["marco"].empresas], ["CDM", "IFB"])
        self.assertEqual(r.context["marco"].empresa, self.cdm)  # sin elegir, la primera suya
        r = self.client.post(reverse("cambiar_empresa"), {"empresa": self.ifb.pk}, follow=True)
        self.assertEqual(self.client.session[SESION_EMPRESA], self.ifb.pk)
        self.assertEqual(r.context["marco"].empresa, self.ifb)
        for ajena in (str(self.coe.pk), ""):  # una que no es suya, y «Todas»
            r = self.client.post(reverse("cambiar_empresa"), {"empresa": ajena}, follow=True)
            self.assertContains(r, "no tiene asignada esa empresa")
            self.assertEqual(self.client.session[SESION_EMPRESA], self.ifb.pk)

    def test_la_empresa_asignada_filtra_sus_listados(self):
        cliente, bomba = fabrica.cliente(), fabrica.producto("00-1030-55", precio="1000")
        folios = {}
        for razon in (self.coe, self.cdm):
            folios[razon.prefijo_folios] = comercial.guardar_cotizacion(
                None, self.vendedor, razon_social=razon, datos={"cliente": cliente},
                partidas=[{"producto": bomba, "cantidad": 1}]).folio  # fmt: skip
        usuarios.guardar_ficha(self.vendedor, "", [self.cdm], self.dir)
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("comercial:cotizaciones"))
        self.assertContains(r, folios["CDM"])
        self.assertNotContains(r, f">{folios['COE']}<")

    def test_quitar_las_empresas_devuelve_todas(self):
        usuarios.guardar_ficha(self.vendedor, "", [self.cdm], self.dir)
        usuarios.guardar_ficha(self.vendedor, "", [], self.dir)
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("inicio")), "Todas las empresas")


class Eliminar(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.client.force_login(self.dir)

    def eliminar(self, cuenta):
        return self.client.post(reverse("configuracion:usuario_eliminar", args=[cuenta.pk]), follow=True)

    def test_cuenta_sin_historia_se_elimina(self):
        nueva = self.usuario("ventas", "error@prueba.mx")
        usuarios.guardar_ficha(nueva, "33 1111 2222", [self.coe], self.dir)
        r = self.eliminar(nueva)
        self.assertContains(r, "Se eliminó la cuenta")
        self.assertFalse(get_user_model().objects.filter(pk=nueva.pk).exists())

    def test_cuenta_con_historia_no_se_elimina(self):
        vendedor = self.usuario("ventas", "vende@prueba.mx")
        comercial.guardar_cotizacion(None, vendedor, razon_social=self.coe, datos={"cliente": fabrica.cliente()},
                                     partidas=[{"descripcion": "Flete", "cantidad": 1, "precio_unitario": "500"}])  # fmt: skip
        r = self.eliminar(vendedor)
        self.assertContains(r, "tiene historia")
        self.assertContains(r, "se desactiva")
        self.assertTrue(get_user_model().objects.filter(pk=vendedor.pk).exists())

    def test_nadie_se_elimina_a_si_mismo(self):
        r = self.eliminar(self.dir)
        self.assertContains(r, "No puedes eliminar tu propia cuenta")
        self.assertTrue(get_user_model().objects.filter(pk=self.dir.pk).exists())

    def test_administracion_no_elimina_a_direccion(self):
        otra = self.usuario("direccion", "dir2@prueba.mx")
        self.client.force_login(self.usuario("administracion", "admin@prueba.mx"))
        self.assertEqual(self.eliminar(otra).status_code, 403)
        self.assertTrue(get_user_model().objects.filter(pk=otra.pk).exists())

    def test_solo_por_post(self):
        nueva = self.usuario("ventas", "error@prueba.mx")
        # Un GET a una ruta de solo POST vuelve a la pantalla (SoloPostAPantallaMiddleware) sin hacer nada.
        self.assertEqual(self.client.get(reverse("configuracion:usuario_eliminar", args=[nueva.pk])).status_code, 302)
        self.assertTrue(get_user_model().objects.filter(pk=nueva.pk).exists())


class Familias(Base):
    def setUp(self):
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))

    def test_las_del_original_vienen_sembradas_con_su_clave(self):
        self.assertEqual(Familia.nombres()["o_ring"], "O-ring")
        self.assertEqual(Familia.objects.count(), 10)

    def test_alta_cambio_de_nombre_y_baja(self):
        r = self.client.post(reverse("configuracion:familia_nueva"), {"nombre": "  Cople   flexible ", "activa": "on"})
        self.assertRedirects(r, reverse("configuracion:familias"))
        familia = Familia.objects.get(nombre="Cople flexible")
        self.assertEqual(familia.clave, "cople_flexible")
        url = reverse("configuracion:familia_editar", args=[familia.pk])
        self.client.post(url, {"nombre": "Cople", "activa": "on"})
        familia.refresh_from_db()
        self.assertEqual((familia.nombre, familia.clave), ("Cople", "cople_flexible"))  # la clave no cambia
        self.client.post(url, {"nombre": "Cople"})
        self.assertNotIn("cople_flexible", dict(Familia.opciones()))
        # El registro que ya la tiene la conserva al volver a guardarse.
        self.assertEqual(dict(Familia.opciones(conservar="cople_flexible"))["cople_flexible"], "Cople (inactiva)")

    def test_nombre_repetido_no_entra(self):
        r = self.client.post(reverse("configuracion:familia_nueva"), {"nombre": "sello", "activa": "on"})
        self.assertContains(r, "Ya existe la familia")
        self.assertEqual(Familia.objects.filter(nombre__iexact="sello").count(), 1)

    def test_solo_configuracion_las_edita(self):
        self.client.force_login(self.usuario("almacen"))
        self.assertEqual(self.client.get(reverse("configuracion:familias")).status_code, 403)
