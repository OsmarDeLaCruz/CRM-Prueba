"""Base de las pruebas de djangom.contactos: roles, usuarios y un contacto de cada tipo.

RFC con forma real del SAT (no son de nadie): persona moral de 12 caracteres (EJE010101AB1), persona física de 13
(PEGJ800101AB1) y los genéricos del Anexo 20.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.contactos import servicios
from djangom.permisos import registro

User = get_user_model()
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
RFC_MORAL = "EJE010101AB1"
RFC_FISICA = "PEGJ800101AB1"
AJUSTES = {"ADJUNTOS_MODELOS": ["djangom_contactos.contacto"]}


def empresa(**campos) -> dict:
    datos = {"tipo": "empresa", "nombre": "Ejemplo Industrial, S.A. de C.V.", "rfc": RFC_MORAL, "regimen_fiscal": "601"}
    datos.update({"cp_fiscal": "44100", **campos})
    return datos


def persona(**campos) -> dict:
    return {"tipo": "persona", "nombre": "Juana Pérez Gómez", **campos}


@override_settings(ROOT_URLCONF="tests.contactos_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("consulta", "Consulta", {"contactos": "ver"})
        permisos.registrar_rol("vendedor", "Vendedor", {"contactos": "editar", "adjuntos": "editar"})
        permisos.registrar_rol("jefe", "Jefe", {"contactos": "administrar", "adjuntos": "editar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefe = cls.usuario("jefe", "jefe", "Ana", "Jefa")
        cls.vendedor = cls.usuario("vendedor", "vendedor", "Beto", "Ventas")
        cls.otro_vendedor = cls.usuario("otro", "vendedor", "Carla", "Ruiz")
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def crear(self, datos=None, usuario=None, etiquetas=None, **campos):
        return servicios.crear(usuario or self.jefe, {**(datos or empresa()), **campos}, etiquetas)
