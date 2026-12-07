"""djangom.adjuntos.firmas con audio y video: cada formato por sus bytes, los disfraces y cómo se sirven.

Hallazgo de canal_telegram (2026-11-04): las notas de voz entrantes quedaban rechazadas aunque el CRM agregara la extensión."""

import io

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom.adjuntos import firmas, servicios
from djangom.adjuntos.servicios import ArchivoRechazado
from tests.test_adjuntos import AJUSTES, HTML, Base, subido

OGG = b"OggS\x00\x02" + b"\x00" * 8 + b"\x01\x02\x03\x04" + b"\x00" * 9 + b"\x01\x13OpusHead"
MP3_ID3 = b"ID3\x04\x00\x00\x00\x00\x00\x21" + b"\x00" * 33 + b"\xff\xfb\x90\x64"
MP3_SIN_ETIQUETA = b"\xff\xfb\x90\x64" + b"\x00" * 32
AAC = b"\xff\xf1\x50\x80\x02\x1f\xfc" + b"\x00" * 16
M4A = b"\x00\x00\x00\x1cftypM4A \x00\x00\x02\x00M4A isommp42"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
TRES_GP = b"\x00\x00\x00\x14ftyp3gp4\x00\x00\x03\x00isom"
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 \x10\x00\x00\x00"
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm\x42\x87\x81\x04"
MKV = b"\x1a\x45\xdf\xa3\xa3\x42\x86\x81\x01\x42\x82\x88matroska\x42\x87\x81\x04"
AMR = b"#!AMR\n\x3c\x91\x17\x16\xbe\x66\x78\x00"
TEXTO_EN_UTF16 = "<html>hola</html>".encode("utf-16")

TODOS = ["ogg", "oga", "opus", "mp3", "aac", "wav", "amr", "m4a", "mp4", "m4v", "3gp", "3g2", "webm", "weba", "mkv", "mka",
         "heic", "webp", "pdf"]  # fmt: skip


class ClasesTests(SimpleTestCase):
    def clase(self, contenido: bytes) -> str:
        return firmas.detectar(io.BytesIO(contenido))

    def test_cada_formato(self):
        casos = {
            "ogg": [OGG], "mp3": [MP3_ID3, MP3_SIN_ETIQUETA], "aac": [AAC], "m4a": [M4A], "mp4": [MP4], "3gp": [TRES_GP],
            "wav": [WAV], "webm": [WEBM], "mkv": [MKV], "amr": [AMR],
        }  # fmt: skip
        for clase, contenidos in casos.items():
            for contenido in contenidos:
                with self.subTest(contenido=contenido[:12]):
                    self.assertEqual(self.clase(contenido), clase)

    def test_mp4_frente_a_heic(self):
        self.assertEqual(self.clase(MP4), "mp4")
        self.assertEqual(self.clase(HEIC), "heic")
        # Marca principal desconocida: deciden las compatibles.
        self.assertEqual(self.clase(b"\x00\x00\x00\x18ftypXAVC\x00\x00\x00\x00mp42iso2"), "mp4")
        self.assertEqual(self.clase(b"\x00\x00\x00\x18ftypzzzz\x00\x00\x00\x00mif1heic"), "heic")

    def test_marcas_que_nadie_conoce_no_se_aceptan(self):
        self.assertEqual(self.clase(b"\x00\x00\x00\x14ftypzzzz\x00\x00\x00\x00yyyy"), "desconocido")

    def test_wav_frente_a_webp(self):
        self.assertEqual(self.clase(WAV), "wav")
        self.assertEqual(self.clase(WEBP), "webp")
        self.assertEqual(self.clase(b"RIFF\x24\x00\x00\x00AVI LIST\x00"), "desconocido")

    def test_mp3_frente_a_aac_y_jpeg(self):
        """Los tres empiezan con FF: la capa separa a MP3 de ADTS, y D8 no llega a ser sincronía."""
        self.assertEqual(self.clase(MP3_SIN_ETIQUETA), "mp3")
        self.assertEqual(self.clase(AAC), "aac")
        self.assertEqual(self.clase(b"\xff\xd8\xff\xe0" + b"\x00" * 16), "jpeg")

    def test_ebml_con_otro_doctype_no_se_acepta(self):
        self.assertEqual(self.clase(b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84abcd\x00"), "desconocido")

    def test_cabeceras_invalidas_no_son_audio(self):
        for contenido in (
            b"OggS\x01\x02" + b"\x00" * 30,  # versión de Ogg que no existe
            b"OggS\x00\x02\x00",  # página cortada
            b"ID3\x09\x00\x00\x00\x00\x00\x00",  # versión de ID3 que no existe
            b"ID3\x04\x00\x00\x80\x80\x80\x80",  # tamaño que no es syncsafe
            b"\xff\xfb\xf0\x00",  # índice de tasa de bits reservado
            b"\xff\xfb\x9c\x00",  # frecuencia reservada
            b"\xff\xf1\x74\x80\x02\x1f\x00",  # tasa de ADTS reservada
            b"\xff\xf1\x50\x80\x00\x00\x00",  # marco de ADTS más chico que su cabecera
        ):
            with self.subTest(contenido=contenido):
                self.assertEqual(self.clase(contenido), "desconocido")

    def test_texto_en_utf16_no_se_confunde_con_mp3(self):
        """`FF FE` cuadra con la sincronía de MPEG capa I."""
        self.assertEqual(TEXTO_EN_UTF16[:2], b"\xff\xfe")
        self.assertEqual(self.clase(TEXTO_EN_UTF16), "desconocido")

    def test_texto_con_la_firma_al_frente_sigue_siendo_lo_que_es(self):
        for contenido in (
            b"OggS<html><script>alert(1)</script>",
            b"ID3<script>alert(1)</script>",
            b"RIFFaaaaWAVE<script>alert(1)</script>",
            b"aaaaftypisom<script>alert(1)</script>",
            b"\xff\xfb\xa0<script>alert(1)</script>",
        ):
            with self.subTest(contenido=contenido[:12]):
                self.assertEqual(self.clase(contenido), "html")

    def test_solo_la_firma_exacta_de_amr_se_exceptua(self):
        for contenido in (
            b"#!/bin/sh\nrm -rf /",
            b"#!AMR",
            b"#!AMR\n",
            b"#!AMR\necho hola\n",
            b"#!AMR\n#!/bin/sh\nrm -rf /\n",
            b"#!AMRx\n\x00\x00",
            b"#!AMR /bin/sh\n\x00\x00",
            b"#!AMR-WB\n\x00\x00",
            b"#!amr\n\x00\x00",
        ):
            with self.subTest(contenido=contenido):
                self.assertEqual(self.clase(contenido), "ejecutable")

    def test_extension_de_un_medio_sin_nombre(self):
        casos = {
            "audio/ogg; codecs=opus": "ogg", "audio/mpeg": "mp3", "audio/aac": "aac", "audio/amr": "amr", "AUDIO/MP4": "m4a",
            "video/mp4": "mp4", "video/3gpp": "3gp", "video/webm": "webm", "application/pdf": None, "": None,
            "audio/raro": None,
        }  # fmt: skip
        for mime, extension in casos.items():
            with self.subTest(mime=mime):
                self.assertEqual(firmas.extension_de_mime(mime), extension)


@override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": TODOS})
class RevisarMediosTests(Base):
    def rechazo(self, nombre, contenido) -> ArchivoRechazado:
        with self.assertRaises(ArchivoRechazado) as ctx:
            servicios.revisar(subido(nombre, contenido, "audio/ogg"))
        return ctx.exception

    def test_tipo_servido_de_cada_extension(self):
        casos = [
            ("voz.ogg", OGG, "audio/ogg"), ("voz.oga", OGG, "audio/ogg"), ("voz.opus", OGG, "audio/ogg"),
            ("a.mp3", MP3_ID3, "audio/mpeg"), ("a.mp3", MP3_SIN_ETIQUETA, "audio/mpeg"), ("a.aac", AAC, "audio/aac"),
            ("a.wav", WAV, "audio/wav"), ("a.amr", AMR, "audio/amr"),
            ("a.m4a", M4A, "audio/mp4"), ("a.m4a", MP4, "audio/mp4"), ("a.mp4", M4A, "audio/mp4"),
            ("v.mp4", MP4, "video/mp4"), ("v.m4v", MP4, "video/mp4"), ("v.3gp", TRES_GP, "video/3gpp"),
            ("v.3gp", MP4, "video/3gpp"), ("v.3g2", TRES_GP, "video/3gpp2"), ("v.mp4", TRES_GP, "video/mp4"),
            ("v.webm", WEBM, "video/webm"), ("a.weba", WEBM, "audio/webm"),
            ("v.mkv", MKV, "video/x-matroska"), ("a.mka", MKV, "audio/x-matroska"),
        ]  # fmt: skip
        for nombre, contenido, mime in casos:
            with self.subTest(nombre=nombre, contenido=contenido[:12]):
                self.assertEqual(servicios.revisar(subido(nombre, contenido, "text/html")).mime, mime)

    def test_disfraces_peligrosos(self):
        ejecutable = b"MZ\x90\x00" + b"\x00" * 60
        for nombre, contenido, motivo in (
            ("voz.ogg", HTML, "página web"), ("v.mp4", HTML, "página web"), ("a.mp3", HTML, "página web"),
            ("voz.ogg", ejecutable, "programa"), ("v.mp4", ejecutable, "programa"),
            ("voz.ogg", b"\x7fELF\x02\x01\x00", "programa"), ("voz.amr", b"#!/bin/sh\nrm -rf /\n", "programa"),
            ("voz.amr", b"#!AMR\nrm -rf /\n", "programa"), ("voz.ogg", b"OggS<script>alert(1)</script>", "página web"),
        ):  # fmt: skip
            with self.subTest(nombre=nombre, contenido=contenido[:8]):
                e = self.rechazo(nombre, contenido)
                self.assertEqual(e.code, "contenido")
                self.assertIn(motivo, e.messages[0])

    def test_extension_que_no_corresponde_a_la_firma(self):
        for nombre, contenido in (
            ("voz.ogg", MP4), ("a.mp3", OGG), ("a.aac", MP3_SIN_ETIQUETA), ("a.mp3", AAC), ("a.wav", WEBP), ("a.webp", WAV),
            ("v.mp4", HEIC), ("foto.heic", MP4), ("v.webm", MKV), ("v.mkv", WEBM), ("a.amr", OGG), ("acta.pdf", OGG),
            ("a.m4a", OGG), ("a.3gp", M4A),
        ):  # fmt: skip
            with self.subTest(nombre=nombre):
                self.assertIn("no corresponde", self.rechazo(nombre, contenido).messages[0])


class ValorDeFabricaTests(Base):
    def test_no_se_amplio_y_sin_la_extension_no_se_acepta(self):
        for extension in ("ogg", "mp3", "aac", "wav", "amr", "m4a", "mp4", "3gp", "webm", "mkv"):
            self.assertNotIn(extension, servicios.EXTENSIONES)
        with self.assertRaises(ArchivoRechazado) as ctx:
            servicios.revisar(subido("voz.ogg", OGG, "audio/ogg"))
        self.assertEqual(ctx.exception.code, "extension")


@override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": TODOS})
class DescargaDeMediosTests(Base):
    def test_siempre_como_adjunto_y_con_la_proteccion_de_siempre(self):
        for nombre, contenido, mime in (("voz.ogg", OGG, "audio/ogg"), ("v.mp4", MP4, "video/mp4"), ("a.amr", AMR, "audio/amr")):
            with self.subTest(nombre=nombre):
                adjunto = servicios.subir(self.ficha, subido(nombre, contenido, "text/html"), self.ana)
                self.assertFalse(adjunto.en_linea)
                r = self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]))
                self.assertEqual(r.status_code, 200)
                self.assertTrue(r["Content-Disposition"].startswith("attachment"))
                self.assertEqual(r["Content-Type"], mime)
                self.assertEqual(r["X-Content-Type-Options"], "nosniff")
                self.assertEqual(r["Cache-Control"], "private, no-store")
                self.assertEqual(b"".join(r.streaming_content), contenido)
