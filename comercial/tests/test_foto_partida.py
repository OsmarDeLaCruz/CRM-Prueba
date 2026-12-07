"""Foto propia por partida: se sube desde el editor, se conserva al reeditar, se quita, se copia y sale en el PDF."""

import io
import shutil
import tempfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from comercial import servicios as s
from comercial.models import Cotizacion, EstadoCotizacion, PartidaCotizacion

from .test_vistas_cotizaciones import Pantallas

E = EstadoCotizacion
MEDIA = tempfile.mkdtemp(prefix="coebsa-fotos-")


def png(nombre="foto.png", formato="PNG"):
    salida = io.BytesIO()
    Image.new("RGB", (8, 8), "#336699").save(salida, format=formato)
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type=f"image/{formato.lower()}")


@override_settings(MEDIA_ROOT=MEDIA)
class FotoDePartida(Pantallas):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(MEDIA, ignore_errors=True)
        super().tearDownClass()

    def datos(self, **extra):
        base = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.vendedor.pk,
            "aplica_iva": "on", "tasa_iva": "16", "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0",
            "partidas-0-producto": self.bomba.pk, "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "1000",
            "partidas-0-ORDER": "1",
        }  # fmt: skip
        return {**base, **extra}

    def foto_de(self, cot):
        return PartidaCotizacion.objects.get(partida__venta=cot.venta).imagen

    def test_sube_conserva_sale_en_pdf_y_se_quita(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        self.assertContains(r, 'enctype="multipart/form-data"')
        self.assertContains(r, 'name="partidas-__prefix__-imagen"')
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-imagen": png()}))
        self.assertEqual(r.status_code, 302)
        cot = Cotizacion.objects.get()
        foto = self.foto_de(cot)
        self.assertTrue(foto.name.startswith("partidas/"))
        r = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(r, f'src="{foto.url}"')
        partida = cot.venta.partidas.get()
        reeditar = self.datos(**{"partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
                                 "partidas-0-cantidad": "2"})  # fmt: skip
        self.assertEqual(self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), reeditar).status_code, 302)
        self.assertEqual(self.foto_de(cot).name, foto.name, "sin subir otra, se conserva")
        html = self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1&fotos=1").content.decode()
        self.assertIn('class="co-foto" src="data:image/png;base64,', html)
        partida = cot.venta.partidas.get()
        quitar = self.datos(**{"partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
                               "partidas-0-quitar_imagen": "on"})  # fmt: skip
        self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), quitar)
        self.assertFalse(self.foto_de(cot))

    def test_heic_del_iphone_se_guarda_jpeg(self):
        from nucleo.tests import fabrica

        foto = fabrica.heic()
        if foto is None:
            self.skipTest("pillow-heif sin codificador HEVC: no se puede generar un HEIC de prueba")
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-imagen": foto}))
        self.assertEqual(r.status_code, 302)
        guardada = self.foto_de(Cotizacion.objects.get())
        self.assertTrue(guardada.name.endswith(".jpg"))
        with Image.open(guardada.path) as abierta:
            self.assertEqual(abierta.format, "JPEG")

    def test_version_y_duplicado_copian_la_foto(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": self.bomba, "cantidad": 1, "imagen": png()}])  # fmt: skip
        nombre = self.foto_de(cot).name
        cot = s.cambiar_estado(cot, self.vendedor, E.ENVIADA)
        self.assertEqual(self.foto_de(s.nueva_version(cot, self.vendedor, confirmar=True)).name, nombre)
        self.assertEqual(self.foto_de(s.duplicar_cotizacion(cot, self.vendedor)).name, nombre)

    def test_valida_tipo_y_tamano(self):
        self.client.force_login(self.vendedor)
        texto = SimpleUploadedFile("nota.png", b"no soy imagen", content_type="image/png")
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-imagen": texto}))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Cotizacion.objects.exists())
        gif = png("foto.gif", "GIF")
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-imagen": gif}))
        self.assertContains(r, "JPG, PNG, WEBP o HEIC", status_code=422)
        with mock.patch("comercial.forms_cotizaciones.FOTO_MAX_MB", 0):
            r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-imagen": png()}))
        self.assertContains(r, "pesa más de", status_code=422)

    def test_id_de_otra_cotizacion_no_trae_su_foto(self):
        ajena = s.guardar_cotizacion(None, self.otro, razon_social=self.coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": self.bomba, "cantidad": 1, "imagen": png()}])  # fmt: skip
        mia = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": self.bomba, "cantidad": 1}])  # fmt: skip
        self.client.force_login(self.vendedor)
        datos = self.datos(**{"partidas-INITIAL_FORMS": "1", "partidas-0-id": ajena.venta.partidas.get().pk})
        self.client.post(reverse("comercial:cotizacion_editar", args=[mia.pk]), datos)
        self.assertFalse(self.foto_de(mia))
