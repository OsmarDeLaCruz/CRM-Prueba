"""Base de las pruebas de djangom.servicio: roles, usuarios, dos contactos y los estados y políticas sembrados por la
migración 0002 (media: 8 h para responder y 48 h para resolver)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from djangom import acciones, permisos
from djangom.contactos import servicios as contactos
from djangom.permisos import registro
from djangom.servicio import servicios
from djangom.servicio.models import Estado

User = get_user_model()
AJUSTES = {"ADJUNTOS_MODELOS": ["djangom_servicio.ticket"]}


@override_settings(ROOT_URLCONF="tests.servicio_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("lector", "Lector", {"servicio": "ver", "contactos": "ver"})
        permisos.registrar_rol("agente", "Agente", {"servicio": "editar", "contactos": "ver", "adjuntos": "editar"})
        permisos.registrar_rol(
            "jefe",
            "Jefe",
            {"servicio": "administrar", "contactos": "administrar", "adjuntos": "editar", "auditoria": "ver"},
        )
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefa = cls.usuario("jefa", "jefe", "Ana", "Jefa")
        cls.beto = cls.usuario("beto", "agente", "Beto", "Soporte")
        cls.carla = cls.usuario("carla", "agente", "Carla", "Ruiz")
        cls.lector = cls.usuario("lector", "lector")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")
        cls.cliente = contactos.crear(cls.jefa, {"tipo": "empresa", "nombre": "Cliente Norte"})
        cls.otro_cliente = contactos.crear(cls.jefa, {"tipo": "empresa", "nombre": "Cliente Sur"})
        cls.e = {e.grupo: e for e in Estado.objects.all()}

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def ticket(self, asunto="No enciende", **campos):
        return servicios.crear(self.jefa, {"contacto": self.cliente, "asunto": asunto, **campos})

    def correr(self, nombre, usuario, datos=None, **kw):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp", **kw)

    def hace_horas(self, horas):
        return timezone.now() - timedelta(hours=horas)
