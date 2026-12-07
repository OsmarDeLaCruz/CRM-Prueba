"""Base de las pruebas de djangom.gastos. Sin pruebas propias.

`jefa` y `gerente` aprueban; `ana` y `beto` son empleados, cada quien ve lo suyo; `lectora` solo lee. RFC de los XML de
tests/cfdi: emisor PRV020202CD3 y receptor EMP010101AB2, que no son de nadie.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.contactos import servicios as contactos
from djangom.gastos import servicios
from djangom.permisos import registro

User = get_user_model()
D = Decimal
CFDI = Path(__file__).resolve().parent / "cfdi"
UUID = "6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B"
RFC_EMPRESA = "EMP010101AB2"
RFC_PROVEEDOR = "PRV020202CD3"
FECHA = date(2026, 10, 5)
AJUSTES = {
    "GASTOS_RFC_EMPRESA": RFC_EMPRESA,
    "PERIODO_ANIO_MIN": 2020,
    "ADJUNTOS_EXTENSIONES": ["pdf", "xml", "jpg", "png"],
}


def xml(nombre: str = "factura.xml", reemplazos: dict | None = None) -> bytes:
    texto = (CFDI / nombre).read_text(encoding="utf-8")
    for viejo, nuevo in (reemplazos or {}).items():
        texto = texto.replace(viejo, nuevo)
    return texto.encode("utf-8")


def pdf(nombre: str = "ticket.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(nombre, b"%PDF-1.4 ticket de prueba", content_type="application/pdf")


@override_settings(ROOT_URLCONF="tests.gastos_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("consulta", "Consulta", {"gastos": "ver", "contactos": "ver"})
        permisos.registrar_rol("empleado", "Empleado", {"gastos": "editar", "contactos": "ver"})
        permisos.registrar_rol("aprueba", "Aprueba", {"gastos": "administrar", "contactos": "administrar", "pagos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefa = cls.usuario("jefa", "aprueba", "Ana", "Jefa")
        cls.gerente = cls.usuario("gerente", "aprueba", "Gil", "Gerente")
        cls.ana = cls.usuario("ana", "empleado", "Ana", "Uno")
        cls.beto = cls.usuario("beto", "empleado", "Beto", "Dos")
        cls.lectora = cls.usuario("lectora", "consulta", "Eva", "Tres")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")
        cls.viaticos = servicios.crear_categoria(cls.jefa, {"nombre": "Viáticos", "tope": D("1000.00")})
        cls.papeleria = servicios.crear_categoria(cls.jefa, {"nombre": "Papelería", "exige_comprobante": False})
        cls.proveedor = contactos.crear(cls.jefa, {
            "tipo": "empresa", "nombre": "Proveedora", "rfc": RFC_PROVEEDOR, "regimen_fiscal": "601", "cp_fiscal": "44100",
            "es_cliente": False, "es_proveedor": True,
        })  # fmt: skip

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def gasto(self, usuario=None, **datos):
        """Un borrador de `papeleria`, que no exige comprobante: $116 con IVA incluido, de Ana."""
        campos = {"categoria": self.papeleria, "concepto": "Taxi", "fecha": FECHA, "importe": D("116.00"), **datos}
        return servicios.crear(usuario or self.ana, campos)

    def enviado(self, usuario=None, **datos):
        return servicios.enviar(self.gasto(usuario, **datos), usuario or self.ana)

    def aprobado(self, usuario=None, **datos):
        return servicios.aprobar(self.enviado(usuario, **datos), self.jefa)
