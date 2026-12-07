"""djangom.adjuntos: tipo real por firmas, revisión, versiones, expediente, descarga protegida y la UI del include.

Portadas de cimejal (ExpedienteTests de crm/tests/test_empresas.py), ya sobre cualquier registro y no solo Empresa:
subir ligado a un documento del checklist lo deja entregado, subir varios a la vez, extensión no permitida (exe y
html, también por fetch con 400 y «no permitido»), archivo de más de 20 MB, PDF en línea y lo demás como adjunto,
descarga sin sesión al login, 404 si falta el archivo físico, y el hallazgo 32: `r.close()` en una prueba dispara
request_finished y cierra la conexión de la base (en Postgres rompía las pruebas siguientes); se consume el contenido.
Del dropzone de cimejal (app.js, `data-dropzone`) queda que sin JS el input sigue dentro de la zona y se sube con el
botón. El hallazgo 30 (borrar con el storage caído daba 500) no aplica: aquí nada se borra, se archiva.

Nuevas: «PDF» que es HTML, ejecutable y SVG con código; contenido que no corresponde a la extensión; tamaño máximo;
nombre con acentos (NFC y RFC 5987) y path traversal; SHA-256; versiones; expediente con faltantes y vencidos;
descarga ajena = 404; URL firmada con un storage simulado; archivo huérfano si la transacción falla.

De hatch-crm 2026-10-27, descargar documentos del cliente (DescargasTests): botón «Descargar» con `?descargar=1` en
cada fila y en el checklist; «Descargar todos (.zip)» con nombres repetidos desduplicados, sin archivados ni versiones
viejas, 404 sobre lo ajeno, 403 sin el módulo, tope de MB que vuelve al panel con aviso y nombre con `../` saneado.
"""

import hashlib
import io
import os
import re
import shutil
import tempfile
import unicodedata
import zipfile
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages import get_messages
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, permisos
from djangom.adjuntos import firmas, servicios
from djangom.adjuntos.models import Adjunto, TipoDocumento
from djangom.adjuntos.servicios import ArchivoRechazado
from djangom.auditoria import Evento, historial
from djangom.permisos import registro
from tests.app_prueba.models import Ficha, Linea, Persona

User = get_user_model()
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
TEMPORAL = tempfile.mkdtemp(prefix="djangom_adjuntos_")

PDF = b"%PDF-1.4 prueba"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
HTML = b"<!DOCTYPE html><html><body><script>alert(document.cookie)</script></body></html>"


def subido(nombre="acta.pdf", contenido=PDF, tipo="application/pdf"):
    return SimpleUploadedFile(nombre, contenido, content_type=tipo)


def zip_con(*nombres) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in nombres:
            z.writestr(n, "x")
    return buf.getvalue()


class AlmacenFirmado(FileSystemStorage):
    """Como S3Storage de django-storages: `querystring_auth` y url(name, parameters, expire)."""

    querystring_auth = True
    pedidas: list = []

    def url(self, name, parameters=None, expire=None, http_method=None):
        AlmacenFirmado.pedidas.append({"name": name, "parameters": parameters, "expire": expire})
        return f"https://bucket.ejemplo/{name}?X-Amz-Expires={expire}&X-Amz-Signature=abc"


class AlmacenSinExpira(FileSystemStorage):
    """querystring_auth encendido pero url() sin `expire`: no es un storage que firme."""

    querystring_auth = True


def almacen(backend="django.core.files.storage.FileSystemStorage"):
    return {"default": {"BACKEND": backend, "OPTIONS": {"location": TEMPORAL}}}


AJUSTES = {"ADJUNTOS_MODELOS": ["app_prueba.ficha"]}


def archivos_en_disco() -> list[str]:
    return [os.path.join(r, f) for r, _, fs in os.walk(TEMPORAL) for f in fs]


@override_settings(STORAGES=almacen(), DJANGOM=AJUSTES, ROOT_URLCONF="tests.adjuntos_urls", LOGIN_URL="/entrar/")
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("adjuntos", "Adjuntos")
        permisos.registrar_modulo("fichas", "Fichas", modelos=[Ficha, Persona])  # el módulo dueño (T1-01)
        permisos.registrar_rol("captura", "Captura", {"adjuntos": "editar", "fichas": "editar"})
        permisos.registrar_rol("consulta", "Consulta", {"adjuntos": "ver", "fichas": "ver"})
        permisos.registrar_rol("archivo", "Archivo", {"adjuntos": "editar"})  # adjuntos sin el módulo dueño
        permisos.registrar_rol("lee_fichas", "Lee fichas", {"adjuntos": "editar", "fichas": "ver"})

        @permisos.registrar_alcance(Ficha)
        def fichas_visibles(usuario, qs):
            if permisos.rol_de(usuario).clave == "captura":
                return qs.filter(responsable=usuario)
            return qs

        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMPORAL, ignore_errors=True)
        os.makedirs(TEMPORAL, exist_ok=True)

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = cls.usuario("ana", "captura")
        cls.beto = cls.usuario("beto", "captura")
        cls.lector = cls.usuario("lector", "consulta")
        cls.sin_rol = User.objects.create_user("nadie")
        linea = Linea.objects.create(nombre="Línea")
        cls.ficha = Ficha.objects.create(titulo="Ficha de Ana", linea=linea, responsable=cls.ana)
        cls.ajena = Ficha.objects.create(titulo="Ficha de Beto", linea=linea, responsable=cls.beto)
        ct = ContentType.objects.get_for_model(Ficha)
        cls.acta = TipoDocumento.objects.create(nombre="Acta constitutiva", requerido=True, orden=1)
        cls.ine = TipoDocumento.objects.create(nombre="Identificación", requerido=True, orden=2, vigencia_dias=365)
        cls.domicilio = TipoDocumento.objects.create(nombre="Comprobante de domicilio", requerido=True, orden=3)
        cls.foto = TipoDocumento.objects.create(nombre="Fotografía", orden=4, extensiones="jpg, png")
        for t in (cls.acta, cls.ine, cls.domicilio, cls.foto):
            t.modelos.add(ct)
        cls.de_persona = TipoDocumento.objects.create(nombre="Solo personas", requerido=True)
        cls.de_persona.modelos.add(ContentType.objects.get_for_model(Persona))

    @classmethod
    def usuario(cls, nombre, rol=None):
        u = User.objects.create_user(nombre)
        if rol:
            permisos.asignar_rol(u, rol)
        return u

    def setUp(self):
        # Cada prueba empieza con el storage vacío: el rollback de TestCase no borra archivos.
        shutil.rmtree(TEMPORAL, ignore_errors=True)
        os.makedirs(TEMPORAL)
        self.client.force_login(self.ana)

    def url_subir(self, ficha=None):
        ficha = ficha or self.ficha
        return reverse("djangom_adjuntos:subir", args=[ContentType.objects.get_for_model(Ficha).pk, ficha.pk])

    def subir(self, ficha=None, **datos):
        datos.setdefault("archivos", subido())
        return self.client.post(self.url_subir(ficha), datos)


# --- Tipo real por firmas ------------------------------------------------------------------------------


class FirmasTests(TestCase):
    def clase(self, contenido: bytes) -> str:
        return firmas.detectar(io.BytesIO(contenido))

    def test_reconoce_cada_formato(self):
        casos = {
            "pdf": PDF,
            "png": PNG,
            "jpeg": JPEG,
            "gif": b"GIF89a" + b"\x00" * 8,
            "webp": b"RIFF\x00\x00\x00\x00WEBPVP8 ",
            "heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00",
            "ole": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8,
            "docx": zip_con("[Content_Types].xml", "word/document.xml"),
            "xlsx": zip_con("[Content_Types].xml", "xl/workbook.xml"),
            "pptx": zip_con("[Content_Types].xml", "ppt/presentation.xml"),
            "zip": zip_con("notas.txt"),
            "texto": "nombre,monto\nJosé Peña,100\n".encode(),
            "svg": b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>',
        }
        for clase, contenido in casos.items():
            with self.subTest(clase=clase):
                self.assertEqual(self.clase(contenido), clase)

    def test_csv_de_excel_en_windows_1252_es_texto(self):
        self.assertEqual(self.clase("Peña;Ñoño;€\r\n".encode("cp1252")), "texto")

    def test_peligrosos(self):
        casos = {
            "html": [HTML, b"  <HTML><body>hola", b"texto\n<iframe src=x>", b"<a href='javascript:alert(1)'>x</a>"],
            "ejecutable": [b"MZ\x90\x00", b"\x7fELF\x02\x01", b"#!/bin/sh\nrm -rf /", b"\xcf\xfa\xed\xfe\x07"],
            "svg_script": [
                b"<svg><script>alert(1)</script></svg>",
                b'<svg onload="alert(1)"></svg>',
                b"<?xml version='1.0'?><svg><foreignObject><body/></foreignObject></svg>",
            ],
        }
        for clase, contenidos in casos.items():
            for contenido in contenidos:
                with self.subTest(contenido=contenido):
                    self.assertEqual(self.clase(contenido), clase)

    def test_html_despues_del_primer_bloque_se_encuentra(self):
        contenido = b"a,b\n" * 300_000 + b"<script>alert(1)</script>"  # 1.2 MB: más de un bloque de lectura
        self.assertEqual(self.clase(contenido), "html")

    def test_binario_desconocido_y_zip_roto(self):
        self.assertEqual(self.clase(b"\x00\x01\x02\x03binario"), "desconocido")
        self.assertEqual(self.clase(b"PK\x03\x04roto"), "desconocido")

    def test_svg_con_codigo_que_las_expresiones_no_veian(self):
        """Consejo 2026-10-16: el traslape de 64 bytes entre bloques de 1 MB no cubre los huecos que el XML permite
        (`onload` + 2 MB de espacios + `=`); tampoco un prefijo (`<h:script>`) ni una referencia (`&#106;avascript:`)."""
        ns = b'xmlns="http://www.w3.org/2000/svg"'
        casos = [
            b"<svg " + ns + b"><rect onload" + b" " * (2 * 1024 * 1024) + b'="alert(1)"/></svg>',
            b"<svg "
            + ns
            + b"><a"
            + b"".join(b' a%d="y"' % i for i in range(150_000))
            + b' href="data:text/html,x"><rect/></a></svg>',
            b"<svg " + ns + b' xmlns:h="http://www.w3.org/1999/xhtml"><h:script>alert(1)</h:script></svg>',
            b"<svg " + ns + b'><a href="&#106;avascript:alert(1)"><rect/></a></svg>',
            b"<svg " + ns + b'><a><set attributeName="href" to="data:text/html,x"/></a></svg>',
            b'<?xml-stylesheet type="text/xsl" href="x.xsl"?><svg ' + ns + b"/>",
        ]
        for contenido in casos:
            with self.subTest(contenido=contenido[:80]):
                self.assertEqual(self.clase(contenido), "svg_script")

    def test_svg_mal_formado_o_con_entidades_no_se_acepta(self):
        for contenido in (
            b"<svg><rect></svg>",
            b'<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><svg>&b;</svg>',
        ):
            with self.subTest(contenido=contenido):
                self.assertEqual(self.clase(contenido), "desconocido")

    def test_deja_el_archivo_al_principio(self):
        f = io.BytesIO(zip_con("[Content_Types].xml", "word/document.xml"))
        firmas.detectar(f)
        self.assertEqual(f.tell(), 0)


# --- Revisión -------------------------------------------------------------------------------------------


class RevisarTests(Base):
    def rechazo(self, archivo, tipo=None) -> ArchivoRechazado:
        with self.assertRaises(ArchivoRechazado) as ctx:
            servicios.revisar(archivo, tipo)
        return ctx.exception

    def test_pdf_que_es_html(self):
        e = self.rechazo(subido("factura.pdf", HTML))
        self.assertEqual(e.code, "contenido")
        self.assertIn("página web", e.messages[0])

    def test_ejecutable_y_svg_con_codigo_aunque_la_extension_se_permita(self):
        self.assertIn("programa", self.rechazo(subido("manual.pdf", b"MZ\x90\x00" + b"\x00" * 60)).messages[0])
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": ["svg"]}):
            self.assertIn("SVG con código", self.rechazo(subido("logo.svg", b"<svg onload='x()'/>")).messages[0])
            limpio = servicios.revisar(subido("logo.svg", b"<svg><rect/></svg>"))
            self.assertEqual(limpio.mime, "image/svg+xml")

    def test_contenido_que_no_corresponde_a_la_extension(self):
        e = self.rechazo(subido("foto.pdf", JPEG))
        self.assertIn("no corresponde a un archivo .pdf", e.messages[0])
        # El tipo que se guarda sale de los bytes, no del Content-Type que mandó el navegador.
        r = servicios.revisar(subido("foto.jpg", JPEG, tipo="application/pdf"))
        self.assertEqual(r.mime, "image/jpeg")

    def test_extension_no_permitida_global_y_del_tipo(self):
        self.assertEqual(self.rechazo(subido("script.exe", b"MZ")).code, "extension")
        e = self.rechazo(subido("acta.pdf"), self.foto)
        self.assertIn("para «Fotografía»", e.messages[0])
        self.assertIn("jpg, png", e.messages[0])
        self.assertEqual(servicios.revisar(subido("cara.png", PNG), self.foto).mime, "image/png")

    def test_tamano_maximo(self):
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_MAX_MB": 1}):
            justo = PDF + b"0" * (1024 * 1024 - len(PDF))
            self.assertEqual(servicios.revisar(subido("justo.pdf", justo)).tamano, 1024 * 1024)
            e = self.rechazo(subido("grande.pdf", justo + b"0"))
            self.assertEqual((e.code, e.messages[0]), ("tamano", "«grande.pdf» pesa más de 1 MB."))
        self.assertEqual(self.rechazo(subido("vacio.pdf", b"")).code, "vacio")

    def test_nombre_con_acentos_y_path_traversal(self):
        partida = unicodedata.normalize("NFD", "Acta constitución.pdf")  # como lo manda macOS
        casos = {
            "../../etc/Acta constitución.pdf": "Acta constitución.pdf",
            "C:\\fakepath\\Acta constitución.pdf": "Acta constitución.pdf",
            partida: "Acta constitución.pdf",
            "..": "archivo",
            "a\x00b\nc.pdf": "abc.pdf",
            "x" * 300 + ".pdf": "x" * 251 + ".pdf",
        }
        for crudo, limpio in casos.items():
            with self.subTest(crudo=crudo[:40]):
                self.assertEqual(servicios.nombre_seguro(crudo), limpio)

    def test_ruta_aleatoria_sin_el_nombre_y_dentro_del_storage(self):
        adjunto = servicios.subir(self.ficha, subido("../../Juan Pérez CURP.pdf"), self.ana)
        self.assertEqual(adjunto.nombre, "Juan Pérez CURP.pdf")
        self.assertRegex(adjunto.archivo.name, r"^adjuntos/\d{4}/\d{2}/[0-9a-f]{32}\.pdf$")
        ruta = os.path.realpath(adjunto.archivo.path)
        self.assertTrue(ruta.startswith(os.path.realpath(TEMPORAL) + os.sep))

    def test_hash(self):
        a = servicios.subir(self.ficha, subido("a.pdf"), self.ana)
        b = servicios.subir(self.ficha, subido("b.pdf"), self.ana)
        self.assertEqual(a.sha256, hashlib.sha256(PDF).hexdigest())
        self.assertEqual(a.sha256, b.sha256)
        self.assertEqual((a.tamano, a.mime), (len(PDF), "application/pdf"))


# --- Subir, versiones y archivar ------------------------------------------------------------------------


class ServiciosTests(Base):
    def test_subir_audita_y_guarda_quien(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta, descripcion="Original")
        self.assertEqual(
            (adjunto.objeto, adjunto.subido_por, adjunto.version, adjunto.actual), (self.ficha, self.ana, 1, True)
        )
        [r] = historial(adjunto)
        self.assertEqual((r.evento, r.origen, r.usuario), (Evento.CREADO, "adjuntos", self.ana))
        self.assertEqual(r.cambios["tipo"][1]["texto"], "Acta constitutiva")

    def test_tipo_que_no_aplica_al_modelo(self):
        with self.assertRaises(ArchivoRechazado) as ctx:
            servicios.subir(self.ficha, subido(), self.ana, tipo=self.de_persona)
        self.assertEqual(ctx.exception.code, "tipo")
        self.assertFalse(Adjunto.objects.exists())

    def test_tipos_para_con_filtro_del_proyecto(self):
        """cimejal `TipoDocumento.para`: tipos por tipo de persona; aquí el proyecto da la función."""
        filtro = lambda objeto, qs: qs.exclude(nombre="Fotografía")  # noqa: E731
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_TIPOS_PARA": filtro}):
            nombres = list(servicios.tipos_para(self.ficha).values_list("nombre", flat=True))
        self.assertEqual(nombres, ["Acta constitutiva", "Identificación", "Comprobante de domicilio"])
        TipoDocumento.objects.create(nombre="Para todos")
        self.assertIn("Para todos", servicios.tipos_para(self.ficha).values_list("nombre", flat=True))

    def test_varios_todos_o_ninguno(self):
        with self.assertRaises(ArchivoRechazado):
            servicios.subir_varios(self.ficha, [subido("a.pdf"), subido("b.pdf", HTML)], self.ana)
        self.assertFalse(Adjunto.objects.exists())
        self.assertEqual(archivos_en_disco(), [])

    def test_si_la_transaccion_falla_no_queda_archivo_huerfano(self):
        with mock.patch("djangom.adjuntos.servicios.registrar", side_effect=RuntimeError("base caída")):
            with self.assertRaises(RuntimeError):
                servicios.subir(self.ficha, subido(), self.ana)
        self.assertFalse(Adjunto.objects.exists())
        self.assertEqual(archivos_en_disco(), [])

    def test_version(self):
        v1 = servicios.subir(self.ficha, subido("acta-1998.pdf"), self.ana, tipo=self.acta)
        v2 = servicios.reemplazar(v1, subido("acta-2024.pdf", PDF + b" nueva"), self.beto)
        v1.refresh_from_db()
        self.assertEqual((v2.version, v2.reemplaza, v2.grupo, v2.tipo, v2.actual), (2, v1, v1.grupo, self.acta, True))
        self.assertFalse(v1.actual)
        self.assertTrue(v1.archivo.storage.exists(v1.archivo.name))  # la anterior se conserva
        self.assertEqual(list(servicios.versiones(v2)), [v2, v1])
        self.assertEqual(historial(v1).first().estado_valor, "False")
        self.assertIn("Reemplaza la versión 1", historial(v2).first().nota)
        with self.assertRaises(ArchivoRechazado):
            servicios.reemplazar(v1, subido("otra.pdf"), self.ana)  # solo la vigente
        self.assertEqual(len(archivos_en_disco()), 2)
        self.assertEqual(servicios.expediente(self.ficha).filas[0].adjunto, v2)

    def test_archivar_no_borra(self):
        v1 = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        v2 = servicios.reemplazar(v1, subido("v2.pdf"), self.ana)
        servicios.archivar(v2, self.ana, nota="Era de otra ficha")
        self.assertEqual(set(Adjunto.objects.values_list("archivado", flat=True)), {True})
        self.assertTrue(v2.archivo.storage.exists(v2.archivo.name))
        self.assertEqual(historial(v2).first().evento, Evento.ARCHIVADO)
        self.assertEqual(list(servicios.adjuntos_de(self.ficha)), [])
        self.assertEqual(servicios.expediente(self.ficha).filas[0].estado, "faltante")
        with self.assertRaises(ArchivoRechazado):
            servicios.reemplazar(v2, subido("v3.pdf"), self.ana)


class ExpedienteTests(Base):
    def test_faltantes_y_vencidos(self):
        hoy = timezone.localdate()
        servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        servicios.subir(self.ficha, subido("dom.pdf"), self.ana, tipo=self.domicilio, vence=hoy - timedelta(days=1))
        servicios.subir(self.ajena, subido("ine.pdf"), self.beto, tipo=self.ine)  # de otra ficha: no cuenta
        exp = servicios.expediente(self.ficha)
        estados = {f.tipo.nombre: f.estado for f in exp.filas}
        self.assertEqual(
            estados,
            {"Acta constitutiva": "presente", "Identificación": "faltante", "Comprobante de domicilio": "vencido",
             "Fotografía": "opcional"},
        )  # fmt: skip
        self.assertEqual([f.tipo for f in exp.presentes], [self.acta])
        self.assertEqual([f.tipo for f in exp.faltantes], [self.ine])
        self.assertEqual([f.tipo for f in exp.vencidos], [self.domicilio])
        self.assertFalse(exp.completo)
        self.assertNotIn("Solo personas", estados)  # tipo de otro modelo
        # El día del vencimiento todavía vale.
        self.assertEqual(servicios.expediente(self.ficha, hoy=hoy - timedelta(days=1)).filas[2].estado, "presente")

    def test_vigencia_del_tipo_y_expediente_completo(self):
        hoy = timezone.localdate()
        ine = servicios.subir(self.ficha, subido("ine.pdf"), self.ana, tipo=self.ine)
        self.assertEqual(ine.vence, hoy + timedelta(days=365))
        servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        servicios.subir(self.ficha, subido("dom.pdf"), self.ana, tipo=self.domicilio)
        exp = servicios.expediente(self.ficha)
        self.assertTrue(exp.completo)
        self.assertEqual(servicios.expediente(self.ficha, hoy=hoy + timedelta(days=366)).vencidos[0].tipo, self.ine)

    def test_dos_consultas(self):
        servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        ContentType.objects.get_for_model(Ficha)  # la caché de ContentType ya está llena en un proyecto real
        with self.assertNumQueries(2):
            servicios.expediente(self.ficha)


# --- Vistas -------------------------------------------------------------------------------------------


class VistasTests(Base):
    def test_subir_ligado_al_checklist_lo_marca_entregado(self):
        r = self.subir(tipo=self.acta.pk, descripcion="Acta 1998", next=f"/fichas/{self.ficha.pk}/")
        self.assertRedirects(r, f"/fichas/{self.ficha.pk}/#dm-adjuntos", fetch_redirect_response=False)
        adjunto = Adjunto.objects.get()
        self.assertEqual((adjunto.nombre, adjunto.tamano, adjunto.subido_por), ("acta.pdf", len(PDF), self.ana))
        self.assertTrue(adjunto.archivo.storage.exists(adjunto.archivo.name))
        self.assertEqual(servicios.expediente(self.ficha).filas[0].estado, "presente")

    def test_subir_varios_archivos(self):
        self.subir(archivos=[subido("a.pdf"), subido("foto.jpg", JPEG, "image/jpeg")])
        self.assertEqual(servicios.adjuntos_de(self.ficha).count(), 2)

    def test_extension_no_permitida(self):
        self.subir(archivos=subido("script.exe", b"MZ", "application/octet-stream"))
        self.assertFalse(Adjunto.objects.exists())
        r = self.client.post(self.url_subir(), {"archivos": subido("pagina.html", b"<h1>", "text/html")}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("no permitido", r.json()["error"])
        self.assertFalse(Adjunto.objects.exists())

    def test_pdf_falso_por_fetch(self):
        r = self.client.post(self.url_subir(), {"archivos": subido("factura.pdf", HTML)}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("página web", r.json()["error"])
        self.assertEqual(archivos_en_disco(), [])

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=None)
    def test_archivo_mayor_a_20_mb(self):
        self.subir(archivos=subido("grande.pdf", PDF + b"0" * (20 * 1024 * 1024)))
        self.assertFalse(Adjunto.objects.exists())

    def test_descargar_pdf_en_linea_y_otros_como_adjunto(self):
        adjunto = servicios.subir(self.ficha, subido("Acta constitución.pdf"), self.ana)
        url = reverse("djangom_adjuntos:descargar", args=[adjunto.pk])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertTrue(r["Content-Disposition"].startswith("inline"))
        self.assertIn("filename*=utf-8''Acta%20constituci%C3%B3n.pdf", r["Content-Disposition"])
        self.assertEqual((r["Content-Type"], r["X-Content-Type-Options"]), ("application/pdf", "nosniff"))
        self.assertEqual(r["Cache-Control"], "private, no-store")
        r = self.client.get(url + "?descargar=1")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        # Hallazgo 32: r.close() dispara request_finished y cierra la conexión de la prueba (en Postgres rompe las
        # pruebas siguientes). Consumir el contenido cierra la respuesta sin tocar la conexión.
        conexion = connections["default"]
        with mock.patch.object(conexion, "close", wraps=conexion.close) as cerrar:
            b"".join(r.streaming_content)
        cerrar.assert_not_called()

    def test_texto_siempre_como_adjunto(self):
        adjunto = servicios.subir(self.ficha, subido("notas.txt", b"hola", "text/html"), self.ana)
        r = self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]))
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        self.assertEqual(r["Content-Type"], "text/plain")
        b"".join(r.streaming_content)

    def test_descarga_sin_sesion_redirige_a_login(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana)
        self.client.logout()
        r = self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/entrar/"))

    def test_descarga_404_si_falta_el_archivo_fisico(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana)
        adjunto.archivo.storage.delete(adjunto.archivo.name)
        self.assertEqual(self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk])).status_code, 404)

    def test_descarga_ajena_es_404(self):
        de_beto = servicios.subir(self.ajena, subido(), self.beto)
        url = reverse("djangom_adjuntos:descargar", args=[de_beto.pk])
        self.assertEqual(self.client.get(url).status_code, 404)  # Ana no ve la ficha de Beto
        self.assertEqual(self.client.get(reverse("djangom_adjuntos:descargar", args=[99999])).status_code, 404)
        self.client.force_login(self.lector)  # su rol ve todas las fichas
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        b"".join(r.streaming_content)
        self.client.force_login(self.sin_rol)  # sin el módulo: 403 antes de buscar nada
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_modelo_fuera_de_adjuntos_modelos_es_404(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana)
        with override_settings(DJANGOM={"ADJUNTOS_MODELOS": []}):
            self.assertEqual(self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk])).status_code, 404)
            self.assertEqual(self.subir().status_code, 404)
        self.assertEqual(Adjunto.objects.count(), 1)

    def test_subir_a_ficha_ajena_o_sin_permiso_de_editar(self):
        self.assertEqual(self.subir(self.ajena).status_code, 404)
        self.client.force_login(self.lector)
        self.assertEqual(self.subir().status_code, 403)
        self.assertFalse(Adjunto.objects.exists())
        self.assertEqual(self.client.get(self.url_subir()).status_code, 405)

    def test_reemplazar_y_archivar_por_la_vista(self):
        v1 = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        r = self.client.post(
            reverse("djangom_adjuntos:reemplazar", args=[v1.pk]), {"archivo": subido("v2.pdf")}, **FETCH
        )
        self.assertEqual(r.json(), {"ok": True, "mensaje": "«v2.pdf» es la versión 2."})
        v2 = Adjunto.objects.get(actual=True)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.post(reverse("djangom_adjuntos:archivar", args=[v2.pk])).status_code, 404)
        self.client.force_login(self.ana)
        self.client.post(reverse("djangom_adjuntos:archivar", args=[v2.pk]))
        self.assertEqual(Adjunto.objects.filter(archivado=True).count(), 2)


@override_settings(STORAGES=almacen("tests.test_adjuntos.AlmacenFirmado"))
class UrlFirmadaTests(Base):
    def setUp(self):
        super().setUp()
        AlmacenFirmado.pedidas = []

    def test_redirige_a_url_firmada_de_corta_duracion(self):
        adjunto = servicios.subir(self.ficha, subido("Acta constitución.pdf"), self.ana)
        r = self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]) + "?descargar=1")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(f"https://bucket.ejemplo/{adjunto.archivo.name}?"))
        self.assertEqual(r["Cache-Control"], "private, no-store")
        [pedida] = AlmacenFirmado.pedidas
        self.assertEqual(pedida["expire"], 120)
        self.assertEqual(pedida["parameters"]["ResponseContentType"], "application/pdf")
        disposicion = pedida["parameters"]["ResponseContentDisposition"]
        self.assertTrue(disposicion.startswith("attachment"))
        self.assertIn("filename*=utf-8''Acta%20constituci%C3%B3n.pdf", disposicion)

    def test_segundos_del_ajuste_y_ajena_sin_firmar(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana)
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_URL_FIRMADA_SEG": 30}):
            self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]))
        self.assertEqual(AlmacenFirmado.pedidas[0]["expire"], 30)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk])).status_code, 404)
        self.assertEqual(len(AlmacenFirmado.pedidas), 1)  # a quien no ve la ficha no se le firma nada

    @override_settings(STORAGES=almacen("tests.test_adjuntos.AlmacenSinExpira"))
    def test_storage_sin_expire_se_sirve_por_django(self):
        adjunto = servicios.subir(self.ficha, subido(), self.ana)
        r = self.client.get(reverse("djangom_adjuntos:descargar", args=[adjunto.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PDF)


# --- UI -----------------------------------------------------------------------------------------------


class IncludeTests(Base):
    def pagina(self, usuario=None) -> str:
        if usuario:
            self.client.force_login(usuario)
        r = self.client.get(f"/fichas/{self.ficha.pk}/")
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_expediente_lista_versiones_y_zona(self):
        v1 = servicios.subir(self.ficha, subido("acta-vieja.pdf"), self.ana, tipo=self.acta)
        v2 = servicios.reemplazar(v1, subido("acta-nueva.pdf"), self.ana)
        servicios.subir(self.ficha, subido("dom.pdf"), self.ana, tipo=self.domicilio,
                        vence=timezone.localdate() - timedelta(days=3))  # fmt: skip
        html = self.pagina()
        self.assertIn('<span class="dm-chip" data-tono="aviso">1 de 3 requeridos</span>', html)
        self.assertRegex(html, r'data-estado="faltante">\s*<span class="dm-adjuntos-doc">Identificación')
        self.assertIn('data-tono="error">Vencido</span>', html)
        self.assertIn("venció el", html)
        self.assertIn(reverse("djangom_adjuntos:descargar", args=[v1.pk]) + "?descargar=1", html)
        self.assertIn("v2 <span", html)
        self.assertIn(f'action="{reverse("djangom_adjuntos:reemplazar", args=[v2.pk])}"', html)
        self.assertIn('data-etiqueta="Archivo"', html)

    def test_zona_funciona_sin_js(self):
        """cimejal `data-dropzone`: el input queda dentro del label y el form se envía con su botón."""
        html = self.pagina()
        zona = re.search(r"<label class=\"dm-adjuntos-zona\"[^>]*>(.*?)</label>", html, re.S)
        self.assertIsNotNone(zona)
        self.assertIn('type="file" name="archivos" multiple required', zona.group(1))
        self.assertIn('accept=".pdf,.jpg,.jpeg', zona.group(1))
        self.assertIn('enctype="multipart/form-data"', html)
        self.assertIn('<button class="dm-btn dm-btn-primario" type="submit">Subir</button>', html)
        self.assertIn(f'name="next" value="/fichas/{self.ficha.pk}/"', html)

    def test_lector_sin_formularios_y_sin_rol_nada(self):
        servicios.subir(self.ficha, subido(), self.ana)
        html = self.pagina(self.lector)
        self.assertIn("acta.pdf", html)
        self.assertNotIn("<form", html)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(f"/fichas/{self.ficha.pk}/").status_code, 404)

    def test_sin_archivos(self):
        self.assertIn('<p class="dm-vacio">Todavía no hay archivos.</p>', self.pagina())

    def test_pagina_propia_del_objeto(self):
        ct = ContentType.objects.get_for_model(Ficha).pk
        r = self.client.get(reverse("djangom_adjuntos:objeto", args=[ct, self.ficha.pk]))
        self.assertContains(r, "Documentos de Ficha de Ana")
        self.assertContains(r, "djangom/adjuntos/adjuntos.css")
        self.assertEqual(self.client.get(reverse("djangom_adjuntos:objeto", args=[ct, self.ajena.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("djangom_adjuntos:objeto", args=[ct, "no-es-id"])).status_code, 404)


class DescargasTests(Base):
    """hatch-crm 2026-10-27, descargar documentos del cliente."""

    def url_zip(self, ficha=None):
        ct = ContentType.objects.get_for_model(Ficha).pk
        return reverse("djangom_adjuntos:zip", args=[ct, (ficha or self.ficha).pk])

    def pagina(self) -> str:
        return self.client.get(f"/fichas/{self.ficha.pk}/").content.decode()

    def zip_de(self, r) -> zipfile.ZipFile:
        self.assertEqual(r.status_code, 200)
        return zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content)))

    def test_boton_descargar_en_cada_fila_y_en_el_checklist(self):
        con_tipo = servicios.subir(self.ficha, subido("acta.pdf"), self.ana, tipo=self.acta)
        suelto = servicios.subir(self.ficha, subido("otro.pdf"), self.ana)
        html = self.pagina()
        for a in (con_tipo, suelto):
            boton = f'href="{reverse("djangom_adjuntos:descargar", args=[a.pk])}?descargar=1" download aria-label="Descargar {a.nombre}"'
            self.assertIn(boton, html)
        self.assertEqual(html.count(f'aria-label="Descargar {con_tipo.nombre}"'), 2)  # tabla y checklist
        self.assertIn(f'href="{reverse("djangom_adjuntos:descargar", args=[suelto.pk])}">otro.pdf</a>', html)
        self.assertIn(f'href="{self.url_zip()}?next=/fichas/{self.ficha.pk}/">Descargar todos (.zip)</a>', html)

    def test_zip_solo_con_dos_o_mas(self):
        servicios.subir(self.ficha, subido(), self.ana)
        self.assertNotIn("Descargar todos", self.pagina())

    def test_zip_con_nombres_repetidos(self):
        servicios.subir(self.ficha, subido("acta.pdf"), self.ana)
        servicios.subir(self.ficha, subido("acta.pdf", b"%PDF-1.4 otra"), self.ana)
        servicios.subir(self.ficha, subido("ACTA.pdf"), self.ana)
        servicios.subir(self.ficha, subido("foto.png", PNG, "image/png"), self.ana)
        r = self.client.get(self.url_zip())
        self.assertEqual(r["Content-Type"], "application/zip")
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertIn('filename="Ficha de Ana - documentos.zip"', r["Content-Disposition"])
        self.assertEqual(r["Cache-Control"], "private, no-store")
        z = self.zip_de(r)
        self.assertEqual(z.namelist(), ["acta.pdf", "acta (2).pdf", "ACTA (3).pdf", "foto.png"])
        self.assertEqual((z.read("acta.pdf"), z.read("acta (2).pdf")), (PDF, b"%PDF-1.4 otra"))
        self.assertEqual(z.getinfo("foto.png").compress_type, zipfile.ZIP_DEFLATED)
        self.assertNotEqual(z.getinfo("foto.png").date_time[0], 1980)

    def test_zip_si_un_archivo_desaparece_al_leerlo(self):
        """Consejo 2026-10-27: el archivo pudo borrarse entre la revisión y la lectura; aviso, no 500."""
        servicios.subir(self.ficha, subido("a.pdf"), self.ana)
        servicios.subir(self.ficha, subido("b.pdf"), self.ana)
        with mock.patch("django.db.models.fields.files.FieldFile.open", side_effect=FileNotFoundError):
            r = self.client.get(self.url_zip(), follow=True)
        self.assertContains(r, "ya no está en el servidor")

    def test_zip_sin_archivados_ni_versiones_viejas(self):
        v1 = servicios.subir(self.ficha, subido("vieja.pdf"), self.ana, tipo=self.acta)
        servicios.reemplazar(v1, subido("nueva.pdf"), self.ana)
        servicios.archivar(servicios.subir(self.ficha, subido("archivado.pdf"), self.ana), self.ana)
        servicios.subir(self.ficha, subido("vigente.pdf"), self.ana)
        self.assertEqual(sorted(self.zip_de(self.client.get(self.url_zip())).namelist()), ["nueva.pdf", "vigente.pdf"])

    def test_zip_sin_documentos_ajeno_o_sin_permiso(self):
        self.assertEqual(self.client.get(self.url_zip()).status_code, 404)
        servicios.subir(self.ajena, subido(), self.beto)
        servicios.subir(self.ajena, subido("b.pdf"), self.beto)
        self.assertEqual(self.client.get(self.url_zip(self.ajena)).status_code, 404)  # Ana no ve la ficha de Beto
        self.client.force_login(self.lector)
        self.assertEqual(len(self.zip_de(self.client.get(self.url_zip(self.ajena))).namelist()), 2)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(self.url_zip(self.ajena)).status_code, 403)
        self.assertEqual(self.client.post(self.url_zip(self.ajena)).status_code, 405)

    def test_tope_excedido_vuelve_al_panel_con_aviso(self):
        servicios.subir(self.ficha, subido(), self.ana)
        servicios.subir(self.ficha, subido("b.pdf"), self.ana)
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_ZIP_MAX_MB": 0}):
            r = self.client.get(self.url_zip() + f"?next=/fichas/{self.ficha.pk}/")
        self.assertEqual((r.status_code, r["Location"]), (302, f"/fichas/{self.ficha.pk}/#dm-adjuntos"))
        avisos = [(m.level_tag, str(m)) for m in get_messages(r.wsgi_request)]
        self.assertEqual(avisos, [("error", "Los documentos pasan de 0 MB juntos: descárgalos uno por uno.")])

    def test_falta_un_archivo_fisico(self):
        a = servicios.subir(self.ficha, subido(), self.ana)
        servicios.subir(self.ficha, subido("b.pdf"), self.ana)
        a.archivo.storage.delete(a.archivo.name)
        r = self.client.get(self.url_zip())
        self.assertEqual(r.status_code, 302)
        self.assertIn("ya no está en el servidor", str(list(get_messages(r.wsgi_request))[0]))

    def test_nombre_con_ruta_saneado(self):
        a = servicios.subir(self.ficha, subido(), self.ana)
        servicios.subir(self.ficha, subido("b.pdf"), self.ana)
        Adjunto.objects.filter(pk=a.pk).update(nombre="../../etc/pass:wd.pdf")
        self.assertEqual(sorted(self.zip_de(self.client.get(self.url_zip())).namelist()), ["b.pdf", "pass_wd.pdf"])


class GuardadoDirectoTests(Base):
    def test_contentfile_tambien_se_revisa(self):
        """Un proceso (importación, correo entrante) sube con ContentFile, sin request."""
        adjunto = servicios.subir(self.ficha, ContentFile(PNG, name="captura.png"))
        self.assertEqual((adjunto.mime, adjunto.subido_por), ("image/png", None))


class ModuloDelDuenoTests(Base):
    """T1-01, coebsa 01e8e2f (matriz de roles): con «adjuntos» y un dueño sin alcance propio, Compras, Almacén y Taller
    bajaban los documentos de proveedores con la URL. Ver la fila no basta: hace falta el módulo del modelo dueño."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.archivista = cls.usuario("archivista", "archivo")
        cls.lee_fichas = cls.usuario("lee_fichas", "lee_fichas")
        cls.raiz = User.objects.create_superuser("raiz", password=None)

    def setUp(self):
        super().setUp()
        self.adjunto = servicios.subir(self.ficha, subido(), self.ana)
        ct = ContentType.objects.get_for_model(Ficha).pk
        self.rutas = [
            ("get", reverse("djangom_adjuntos:objeto", args=[ct, self.ficha.pk])),
            ("get", reverse("djangom_adjuntos:descargar", args=[self.adjunto.pk])),
            ("get", reverse("djangom_adjuntos:zip", args=[ct, self.ficha.pk])),
            ("post", self.url_subir()),
            ("post", reverse("djangom_adjuntos:reemplazar", args=[self.adjunto.pk])),
            ("post", reverse("djangom_adjuntos:archivar", args=[self.adjunto.pk])),
        ]

    def estados(self, usuario):
        self.client.force_login(usuario)
        return [getattr(self.client, metodo)(url).status_code for metodo, url in self.rutas]

    def test_sin_el_modulo_dueno_todo_es_404(self):
        self.assertEqual(permisos.exigir(self.archivista, self.ficha), self.ficha)  # la fila sí la ve
        self.assertEqual(self.estados(self.archivista), [404] * 6)
        ref = servicios.ref_de(self.ficha)
        for nombre, datos in (
            ("adjuntos.listar", {"objeto": ref}),
            ("adjuntos.descargar", {"id": self.adjunto.pk}),
            ("adjuntos.subir", {"objeto": ref, "archivo": {"nombre": "a.pdf", "contenido": "JVBERi0="}}),
            ("adjuntos.archivar", {"id": self.adjunto.pk}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                acciones.ejecutar(nombre, self.archivista, datos, via="mcp")
        self.adjunto.refresh_from_db()
        self.assertFalse(self.adjunto.archivado)
        self.assertEqual(Adjunto.objects.count(), 1)

    def test_lectura_del_modulo_dueno_no_escribe(self):
        """«fichas.ver» basta para abrir y descargar; subir, reemplazar y archivar piden «fichas.editar»."""
        estados = self.estados(self.lee_fichas)
        self.assertEqual(estados[:2], [200, 200])
        self.assertNotEqual(estados[2], 404)
        self.assertEqual(estados[3:], [404, 404, 404])

    def test_el_ajuste_manda_y_sin_modulo_solo_el_administrador(self):
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_MODULO_POR_MODELO": {"App_Prueba.Ficha": "adjuntos"}}):
            self.assertEqual(self.estados(self.archivista)[:2], [200, 200])
        self.addCleanup(registro.restaurar, registro.copia())
        registro.modelos.clear()
        self.assertEqual(self.estados(self.lector)[:2], [404, 404])
        self.assertEqual(self.estados(self.raiz)[:2], [200, 200])
