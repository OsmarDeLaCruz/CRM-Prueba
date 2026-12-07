"""Importación desde Supabase, bloque 8: archivos de los buckets (fotos, firmas, documentos)."""

import hashlib
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase, override_settings
from djangom.adjuntos.models import Adjunto

from almacen.models import FichaProducto
from comercial.models import PartidaCotizacion
from nucleo.tests.test_importar_supabase_3 import VEND, u
from nucleo.tests.test_importar_supabase_7 import FILAS as FILAS_7
from operacion.models import Equipo, Remision

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63fcffff3f0005fe02fea7f4c19c0000000049454e44ae426082")
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
REM1 = u(1, 22)
CLI = u(2)

ARCHIVOS = {
    ("productos", "dueno/foto.png"): PNG,
    ("productos", "dueno/foto-copia.png"): PNG,         # mismo contenido que la anterior
    ("productos", "partidas/a.jpeg"): JPG,
    ("productos", "partidas/a-repetida.jpeg"): JPG,
    ("productos", "sin-uso.png"): PNG + b"x",           # nadie la usa
    ("firmas", "equipos/acta/firma-cliente.png"): PNG,
    ("firmas", f"remisiones/{REM1}/firma-1.png"): PNG + b"firma",   # la remisión no guardó su ruta
    ("documentos", "clientes/x/orden.pdf"): PDF,
}

FILAS = {
    **FILAS_7,
    "productos": [{**FILAS_7["productos"][0], "imagen_url": "dueno/foto-copia.png"}],
    "cotizacion_partidas": [{**p, "imagen_url": "partidas/a-repetida.jpeg" if i == 0 else "partidas/a.jpeg"}
                            for i, p in enumerate(FILAS_7["cotizacion_partidas"][:2])] + FILAS_7["cotizacion_partidas"][2:],
    "equipos": [{**FILAS_7["equipos"][0], "firma_cliente_url": "equipos/acta/firma-cliente.png"}],
    "cliente_documentos": [{"id": u(1, 60), "cliente_id": u(2), "nombre": "Orden de compra.pdf", "ruta": "clientes/x/orden.pdf",
                            "tipo_mime": "application/pdf", "tamano_bytes": len(PDF), "created_at": "2026-10-30T19:49:45+00:00",
                            "created_by": VEND}],
}


class ImportarBloque8(TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        datos = self.base / "datos"
        datos.mkdir()
        for tabla, filas in FILAS.items():
            (datos / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        inventario, vistos = {}, {}
        for (bucket, ruta), contenido in ARCHIVOS.items():
            destino = self.base / "storage" / bucket / ruta
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(contenido)
            sha = hashlib.sha256(contenido).hexdigest()
            inventario.setdefault(bucket, []).append({"ruta": ruta, "bytes": len(contenido), "sha256": sha, "duplicado_de": vistos.get(sha)})
            vistos.setdefault(sha, f"{bucket}/{ruta}")
        (self.base / "storage" / "inventario.json").write_text(json.dumps(inventario), encoding="utf-8")
        self.media = Path(tempfile.mkdtemp())
        self.conf = override_settings(MEDIA_ROOT=self.media, STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                                                                         "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
        self.conf.enable()
        self.addCleanup(self.conf.disable)
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user("vende", "vende@prueba.mx", "x")
        self.importar("6")
        self.importar("7", fallar=False)
        self.salida = self.importar("8")

    def importar(self, bloque, fallar=True):
        salida = StringIO()
        try:
            call_command("importar_supabase", "--origen", str(self.base / "datos"), "--bloque", bloque, stdout=salida)
        except Exception:
            if fallar:
                raise
        return salida.getvalue()

    def archivos_copiados(self):
        return sorted(str(p.relative_to(self.media)).replace("\\", "/") for p in self.media.rglob("*") if p.is_file())

    def test_foto_de_producto_y_de_partida(self):
        ficha = FichaProducto.objects.get(producto__codigo="P-1")
        self.assertRegex(ficha.imagen.name, r"^productos/[0-9a-f]{16}\.png$")
        self.assertEqual((self.media / ficha.imagen.name).read_bytes(), PNG)
        imagenes = list(PartidaCotizacion.objects.exclude(imagen="").values_list("imagen", flat=True))
        self.assertEqual(len(imagenes), 2)
        self.assertEqual(len(set(imagenes)), 1)  # las dos partidas comparten un solo archivo, no dos copias
        self.assertRegex(imagenes[0], r"^partidas/[0-9a-f]{16}\.jpeg$")

    def test_firma_del_acta_y_la_de_la_remision_que_no_guardo_su_ruta(self):
        acta = Equipo.objects.get()
        self.assertRegex(acta.firma_cliente.name, r"^firmas/equipos/[0-9a-f]{16}\.png$")
        remision = Remision.objects.get(pk__in=Remision.objects.filter(folio="COE-REM-1576"))
        self.assertRegex(remision.firma.name, r"^firmas/remisiones/[0-9a-f]{16}\.png$")
        self.assertEqual((self.media / remision.firma.name).read_bytes(), PNG + b"firma")

    def test_documento_como_adjunto_con_su_fecha(self):
        adjunto = Adjunto.objects.get()
        self.assertEqual((adjunto.nombre, adjunto.mime, adjunto.tamano, adjunto.object_id, str(adjunto.subido_en.date())),
                         ("Orden de compra.pdf", "application/pdf", len(PDF), str(adjunto.objeto.pk), "2026-10-30"))
        self.assertEqual(adjunto.sha256, hashlib.sha256(PDF).hexdigest())
        self.assertRegex(adjunto.archivo.name, r"^adjuntos/\d{4}/\d{2}/[0-9a-f]{32}\.pdf$")

    def test_solo_se_copia_lo_que_alguien_usa_y_una_vez_por_contenido(self):
        copiados = self.archivos_copiados()
        self.assertEqual(len(copiados), 5)  # foto, jpeg, firma del acta, firma de la remisión y PDF: sin copias repetidas
        self.assertEqual(sum(c.startswith("productos/") for c in copiados), 1)
        self.assertIn("Archivo sin registro, no se importa: productos/sin-uso.png", self.salida)
        self.assertNotIn("foto-copia.png (", self.salida)  # un duplicado de lo usado no se reporta como sobrante

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (self.archivos_copiados(), Adjunto.objects.count())
        self.importar("8")
        self.assertEqual(antes, (self.archivos_copiados(), Adjunto.objects.count()))
