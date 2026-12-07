"""Base instalada del cliente: pestaña en la ficha, alta y edición con fotos validadas, alta desde el levantamiento,
permisos (ver con clientes; registrar con equipos o editando el cliente) y fotos fuera del portal."""

import io
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion.models import EquipoInstalado

MEDIA = tempfile.mkdtemp()


def imagen(nombre="placa.png", formato="PNG") -> SimpleUploadedFile:
    salida = io.BytesIO()
    Image.new("RGB", (20, 10), "#888888").save(salida, format=formato)
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type=f"image/{formato.lower()}")


@override_settings(MEDIA_ROOT=MEDIA)
class BaseInstalada(Base):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.cliente = fabrica.cliente()
        self.coe = fabrica.razon("COE")

    def ficha(self):
        return self.client.get(reverse("catalogos:cliente_detalle", args=[self.cliente.pk]) + "?pestana=base")

    def nuevo(self, consulta=""):
        return reverse("operacion:instalado_nuevo", args=[self.cliente.pk]) + consulta

    def test_alta_con_fotos_y_pestana(self):
        self.entrar("ventas")
        self.assertContains(self.ficha(), self.nuevo())
        r = self.client.post(self.nuevo(), {"marca": "Goulds", "modelo": "3196", "numero_serie": "SN-9",
                                            "area": "Caldera", "foto_placa": imagen()})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        equipo = EquipoInstalado.objects.get()
        self.assertEqual((equipo.cliente, equipo.numero_serie), (self.cliente, "SN-9"))
        self.assertTrue(equipo.foto_placa.name.startswith("base-instalada/placas/"))
        ficha = self.ficha()
        self.assertContains(ficha, "Caldera")
        self.assertContains(ficha, equipo.foto_placa.url)
        self.assertEqual(self.client.get(equipo.foto_placa.url).status_code, 200)

    def test_rechaza_archivo_que_no_es_imagen_y_sin_datos(self):
        self.entrar("ventas")
        falso = SimpleUploadedFile("placa.png", b"no soy imagen", content_type="image/png")
        self.assertEqual(self.client.post(self.nuevo(), {"marca": "X", "foto_placa": falso}).status_code, 422)
        self.assertEqual(self.client.post(self.nuevo(), {"area": "Caldera"}).status_code, 422)
        gif = imagen("placa.gif", "GIF")
        self.assertEqual(self.client.post(self.nuevo(), {"marca": "X", "foto_equipo": gif}).status_code, 422)
        self.assertFalse(EquipoInstalado.objects.exists())

    def test_heic_del_iphone_se_guarda_jpeg(self):
        foto = fabrica.heic()
        if foto is None:
            self.skipTest("pillow-heif sin codificador HEVC: no se puede generar un HEIC de prueba")
        self.entrar("ventas")
        r = self.client.post(self.nuevo(), {"marca": "Goulds", "foto_placa": foto})
        self.assertEqual(r.status_code, 302)
        placa = EquipoInstalado.objects.get().foto_placa
        self.assertTrue(placa.name.endswith(".jpg"))
        with Image.open(placa.path) as abierta:
            self.assertEqual((abierta.format, abierta.size), ("JPEG", (10, 20)))

    def test_rechaza_foto_grande(self):
        from operacion import forms_base_instalada as f

        self.entrar("ventas")
        original, f.MAX_MB = f.MAX_MB, 0
        try:
            self.assertEqual(self.client.post(self.nuevo(), {"marca": "X", "foto_placa": imagen()}).status_code, 422)
        finally:
            f.MAX_MB = original

    def test_editar(self):
        self.entrar("direccion")
        equipo = EquipoInstalado.objects.create(cliente=self.cliente, marca="Goulds")
        url = reverse("operacion:instalado_editar", args=[equipo.pk])
        self.client.post(url, {"marca": "Goulds", "modelo": "3656", "notas": "Sello cambiado en 2025"})
        equipo.refresh_from_db()
        self.assertEqual(equipo.modelo, "3656")

    def test_permisos(self):
        equipo = EquipoInstalado.objects.create(cliente=self.cliente, marca="Goulds")
        editar = reverse("operacion:instalado_editar", args=[equipo.pk])
        self.entrar("compras")  # sin el módulo de clientes
        self.assertEqual(self.ficha().status_code, 403)
        self.assertEqual(self.client.get(self.nuevo()).status_code, 403)
        self.entrar("taller")  # equipos VCE pero sin clientes: no entra
        self.assertEqual(self.client.get(editar).status_code, 403)
        self.entrar("administracion")
        self.assertEqual(self.client.get(editar).status_code, 200)

    def test_portal_no_ve_las_fotos(self):
        self.entrar("ventas")
        self.client.post(self.nuevo(), {"marca": "Goulds", "foto_equipo": imagen()})
        url = EquipoInstalado.objects.get().foto_equipo.url
        self.entrar("cliente_portal")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_desde_levantamiento(self):
        vendedor = self.entrar("ventas")
        lev = comercial.crear_levantamiento(vendedor, razon_social=self.coe, datos={"cliente": self.cliente})
        detalle = self.client.get(reverse("comercial:levantamiento_detalle", args=[lev.pk]))
        self.assertContains(detalle, "Registrar equipo existente")
        r = self.client.post(self.nuevo(f"?levantamiento={lev.pk}"), {"marca": "Wilden", "levantamiento": lev.pk})
        self.assertRedirects(r, reverse("comercial:levantamiento_detalle", args=[lev.pk]), fetch_redirect_response=False)
        self.assertEqual(EquipoInstalado.objects.get().levantamiento, lev)

    def test_levantamiento_ajeno_no_se_liga(self):
        otro = self.usuario("ventas", "otro@prueba.mx")
        lev = comercial.crear_levantamiento(otro, razon_social=self.coe, datos={"cliente": self.cliente})
        self.entrar("ventas")
        self.client.post(self.nuevo(f"?levantamiento={lev.pk}"), {"marca": "Wilden"})
        self.assertIsNone(EquipoInstalado.objects.get().levantamiento)
