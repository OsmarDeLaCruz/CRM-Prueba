"""Fotos HEIC del iPhone: se abren con pillow-heif y se guardan como JPEG con la orientación aplicada."""

import io
from unittest import skipIf

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from nucleo.fotos import a_jpeg
from nucleo.tests import fabrica

SIN_CODIFICADOR = fabrica.heic() is None


class Foto(forms.Form):
    foto = forms.ImageField()


@skipIf(SIN_CODIFICADOR, "pillow-heif sin codificador HEVC: no se puede generar un HEIC de prueba")
class Heic(SimpleTestCase):
    def test_heic_valida_y_sale_jpeg_derecho(self):
        form = Foto(files={"foto": fabrica.heic()})
        self.assertTrue(form.is_valid(), form.errors)
        jpeg = a_jpeg(form.cleaned_data["foto"])
        self.assertEqual((jpeg.name, jpeg.content_type), ("IMG_0001.jpg", "image/jpeg"))
        jpeg.seek(0)
        with Image.open(jpeg) as abierta:
            self.assertEqual(abierta.format, "JPEG")
            self.assertEqual(abierta.size, (10, 20), "la orientación EXIF 6 la gira")

    def test_lo_que_no_es_heic_no_se_toca(self):
        salida = io.BytesIO()
        Image.new("RGB", (4, 4)).save(salida, format="PNG")
        png = SimpleUploadedFile("a.png", salida.getvalue(), content_type="image/png")
        form = Foto(files={"foto": png})
        self.assertTrue(form.is_valid())
        self.assertIs(a_jpeg(form.cleaned_data["foto"]), form.cleaned_data["foto"])
