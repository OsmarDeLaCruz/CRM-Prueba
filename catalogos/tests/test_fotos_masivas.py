"""Carga masiva de fotos: cada archivo se llama como la clave del producto."""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from almacen.models import FichaProducto
from catalogos import fotos_masivas
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from nucleo.tests.test_reunion_6nov import png


def archivo(nombre: str):
    return png(nombre)


class AsociarFotos(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.a = fabrica.producto("00-1030-55")
        self.b = fabrica.producto("A/10")

    def estados(self, *archivos):
        return [(r.archivo, r.estado) for r in fotos_masivas.asociar(archivos, self.dir)]

    def test_el_nombre_del_archivo_dice_la_clave(self):
        self.assertEqual(self.estados(archivo("00-1030-55.png")), [("00-1030-55.png", "asociada")])
        self.assertTrue(FichaProducto.objects.get(producto=self.a).imagen.name.startswith("productos/"))

    def test_sin_distinguir_mayusculas_y_con_guion_bajo_por_diagonal(self):
        self.assertEqual(self.estados(archivo("a_10.PNG")), [("a_10.PNG", "asociada")])
        self.assertTrue(FichaProducto.objects.get(producto=self.b).imagen)

    def test_una_clave_que_no_existe_se_reporta_y_no_frena_a_las_demas(self):
        self.assertEqual(self.estados(archivo("NO-EXISTE.png"), archivo("00-1030-55.png")),
                         [("NO-EXISTE.png", "sin_producto"), ("00-1030-55.png", "asociada")])

    def test_un_archivo_que_no_es_imagen_no_entra(self):
        falso = SimpleUploadedFile("00-1030-55.png", b"esto no es una imagen", content_type="image/png")
        self.assertEqual(self.estados(falso), [("00-1030-55.png", "no_es_imagen")])
        self.assertFalse(FichaProducto.objects.filter(producto=self.a).exclude(imagen="").exists())

    def test_una_foto_nueva_reemplaza_a_la_anterior_y_queda_en_el_historial(self):
        self.estados(archivo("00-1030-55.png"))
        primera = FichaProducto.objects.get(producto=self.a).imagen.name
        self.estados(archivo("00-1030-55.png"))
        self.assertNotEqual(FichaProducto.objects.get(producto=self.a).imagen.name, primera)

    def test_pesada_se_rechaza(self):
        grande = SimpleUploadedFile("00-1030-55.png", b"0" * (fotos_masivas.FOTO_MAX_MB * 1024 * 1024 + 1))
        self.assertEqual(self.estados(grande), [("00-1030-55.png", "muy_pesada")])

    def test_la_clave_sale_del_nombre_sin_carpeta_ni_extension(self):
        self.assertEqual(fotos_masivas.clave_de("fotos\\00-1030-55.jpeg"), "00-1030-55")
        self.assertEqual(fotos_masivas.clave_de("  A_10 .png"), "A_10")


class PantallaDeFotos(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.producto = fabrica.producto("00-1030-55")

    def test_la_pantalla_pide_direccion_o_administracion(self):
        for rol, codigo in (("direccion", 200), ("administracion", 200), ("almacen", 403), ("ventas", 403)):
            self.client.force_login(self.usuario(rol, f"{rol}-f@prueba.mx"))
            self.assertEqual(self.client.get(reverse("catalogos:importar_fotos")).status_code, codigo, rol)

    def test_cargar_varias_y_ver_el_resultado(self):
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        r = self.client.post(reverse("catalogos:importar_fotos"), {"fotos": [archivo("00-1030-55.png"), archivo("XX.png")]})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "1 de 2 fotos asociadas.")
        self.assertContains(r, "No hay un producto con esa clave")
        self.assertTrue(FichaProducto.objects.get(producto=self.producto).imagen)

    def test_el_menu_de_importar_la_ofrece(self):
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        self.assertContains(self.client.get(reverse("catalogos:importar")), reverse("catalogos:importar_fotos"))
