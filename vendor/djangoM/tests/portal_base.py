"""Lo común de las pruebas de djangom.portal: dos clientes (A y B) con cuenta, ventas y un archivo cada uno, y personal."""

import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import TipoDocumento
from djangom.contactos.models import Contacto
from djangom.permisos import registro
from djangom.portal import recursos, referencia, servicios
from djangom.portal.models import CuentaPortal
from djangom.portal.sesion import nombre_cookie
from djangom.ventas.models import Estado, Venta

User = get_user_model()
CLAVE = "una-clave-larga-de-prueba"
PDF = b"%PDF-1.4 prueba"
HTML = b"<!doctype html><html><script>alert(1)</script></html>"
AJUSTES = {
    **settings.DJANGOM,
    "PORTAL_URL_BASE": "https://portal.ejemplo.test/portal",
    "PORTAL_CORREO_SEGUNDO_PLANO": False,
    "ADJUNTOS_MODELOS": ["djangom_contactos.contacto", "djangom_ventas.venta"],
}
TODOS = ("ventas", "estado_cuenta", "documentos", "solicitudes")

portal = override_settings(
    ROOT_URLCONF="tests.portal_urls",
    LOGIN_URL="/entrar/",
    DJANGOM=AJUSTES,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)


def pdf(nombre="acta.pdf", contenido=PDF, tipo="application/pdf"):
    return SimpleUploadedFile(nombre, contenido, content_type=tipo)


def sin_csrf(respuesta) -> bytes:
    """El cuerpo sin el token de CSRF, que cambia en cada respuesta: lo demás debe ser idéntico byte por byte."""
    return re.sub(rb'name="csrfmiddlewaretoken" value="[^"]+"', b"", respuesta.content)


def enlace_de(correo) -> str:
    """La ruta del enlace dentro de un correo, sin el dominio."""
    return re.search(r"https://portal\.ejemplo\.test(/portal/enlace/\S+/)", correo.body).group(1)


@portal
class Base(TestCase):
    con_recursos = TODOS

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        cls.addClassCleanup(recursos.restaurar, recursos.copia())
        recursos.restaurar({})
        with override_settings(DJANGOM=AJUSTES):
            referencia.activar(*cls.con_recursos)
        permisos.registrar_rol("portal_edita", "Portal", {"portal": "editar", "contactos": "editar", "adjuntos": "editar"})
        permisos.registrar_rol("portal_lee", "Portal lectura", {"portal": "ver", "contactos": "ver"})
        permisos.registrar_rol("sin_portal", "Sin portal", {"contactos": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = cls._usuario("ana", "portal_edita")
        cls.lalo = cls._usuario("lalo", "portal_lee")
        cls.nora = cls._usuario("nora", "sin_portal")
        cls.contacto_a = Contacto.objects.create(nombre="Cliente A")
        cls.contacto_b = Contacto.objects.create(nombre="Cliente B")
        cls.a = cls._cuenta(cls.contacto_a, "a@cliente.test")
        cls.b = cls._cuenta(cls.contacto_b, "b@cliente.test")
        cls.venta_a = Venta.objects.create(folio="COT-A", cliente=cls.contacto_a, estado=Estado.ACEPTADA,
                                           notas_internas="SECRETO-INTERNO-A")  # fmt: skip
        cls.venta_b = Venta.objects.create(folio="COT-B", cliente=cls.contacto_b, estado=Estado.ACEPTADA)
        cls.tipo = TipoDocumento.objects.create(nombre="Comprobante", extensiones="pdf")
        cls.archivo_a = adjuntos.subir(cls.venta_a, pdf("factura-a.pdf"), cls.ana)
        cls.archivo_b = adjuntos.subir(cls.venta_b, pdf("factura-b.pdf"), cls.ana)
        servicios.marcar_visible(cls.archivo_a, cls.ana)
        servicios.marcar_visible(cls.archivo_b, cls.ana)

    @classmethod
    def _usuario(cls, nombre, rol):
        usuario = User.objects.create_user(nombre, f"{nombre}@ejemplo.test", CLAVE)
        permisos.asignar_rol(usuario, rol)
        return usuario

    @classmethod
    def _cuenta(cls, contacto, correo):
        return CuentaPortal.objects.create(contacto=contacto, correo=correo, contrasena=make_password(CLAVE))

    def entrar(self, correo="a@cliente.test", contrasena=CLAVE, cliente=None):
        return (cliente or self.client).post("/portal/entrar/", {"correo": correo, "contrasena": contrasena})

    def cookie(self):
        return self.client.cookies[nombre_cookie()]
