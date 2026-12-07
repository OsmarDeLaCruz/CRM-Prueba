"""Base de las pruebas de djangom.embudo: roles, usuarios, dos contactos y las etapas sembradas por la migración 0002
(Nueva 10 %, Calificada 25 %, Propuesta enviada 50 %, Negociación 75 %, Ganada, Perdida)."""

from datetime import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from djangom import permisos
from djangom.contactos import servicios as contactos
from djangom.embudo import servicios
from djangom.embudo.models import Etapa, MotivoPerdida
from djangom.permisos import registro

User = get_user_model()
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
# Las pruebas enlazan un Encargo (tests.app_prueba) como documento cualquiera, además de la venta. Sin permiso extra
# para crear el documento: el Encargo no es una venta (el defecto, ventas.editar, se prueba en test_embudo_seguridad).
AJUSTES = {
    "ADJUNTOS_MODELOS": ["djangom_embudo.oportunidad"],
    "EMBUDO_DOCUMENTOS_MODELOS": ["app_prueba.encargo", "djangom_ventas.venta"],
    "EMBUDO_PERMISO_DOCUMENTO": "",
}


def momento(anio, mes, dia, hora=10) -> datetime:
    return timezone.make_aware(datetime(anio, mes, dia, hora))


@override_settings(ROOT_URLCONF="tests.embudo_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("consulta", "Consulta", {"embudo": "ver", "contactos": "ver"})
        permisos.registrar_rol(
            "vendedor", "Vendedor", {"embudo": "editar", "contactos": "editar", "actividades": "editar"}
        )
        permisos.registrar_rol(
            "jefe", "Jefe",
            {"embudo": "administrar", "contactos": "administrar", "actividades": "administrar", "adjuntos": "editar"},
        )  # fmt: skip
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefe = cls.usuario("jefe", "jefe", "Ana", "Jefa")
        cls.vendedor = cls.usuario("vendedor", "vendedor", "Beto", "Ventas")
        cls.otro_vendedor = cls.usuario("otro", "vendedor", "Carla", "Ruiz")
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")
        cls.cliente = contactos.crear(cls.jefe, {"tipo": "empresa", "nombre": "Cliente Norte"})
        cls.otro_cliente = contactos.crear(cls.jefe, {"tipo": "empresa", "nombre": "Cliente Sur"})
        cls.e = {e.nombre: e for e in Etapa.objects.all()}
        cls.precio = MotivoPerdida.objects.get(nombre="Precio")

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def crear(self, titulo="Equipo para planta", usuario=None, **campos):
        datos = {"titulo": titulo, "contacto": self.cliente, "monto": Decimal("10000"), **campos}
        return servicios.crear(usuario or self.jefe, datos)
