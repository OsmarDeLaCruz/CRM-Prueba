"""Base de las pruebas de djangom.proyectos: roles, un equipo y dos proyectos de contactos distintos.

`jefa` administra; `beto` lleva el proyecto Norte; `carla` es miembro de Norte; `dani` lleva Sur. Los tres últimos tienen el
rol limitado (`editar`). `lectora` solo ve lo suyo y no tiene nada.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from djangom import permisos
from djangom.contactos import servicios as contactos
from djangom.permisos import registro
from djangom.proyectos import servicios

User = get_user_model()
HOY = date(2026, 6, 15)


def h(texto) -> Decimal:
    return Decimal(str(texto))


@override_settings(ROOT_URLCONF="tests.proyectos_urls", LOGIN_URL="/entrar/", DJANGOM={})
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        mismos = {"contactos": "ver", "actividades": "editar"}
        permisos.registrar_rol("consulta", "Consulta", {"proyectos": "ver", **mismos})
        permisos.registrar_rol("equipo", "Equipo", {"proyectos": "editar", **mismos})
        permisos.registrar_rol("jefe", "Jefe", {"proyectos": "administrar", "contactos": "administrar",
                                                "actividades": "administrar"})  # fmt: skip
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefa = cls.usuario("jefa", "jefe", "Ana", "Jefa")
        cls.beto = cls.usuario("beto", "equipo", "Beto", "Uno")
        cls.carla = cls.usuario("carla", "equipo", "Carla", "Dos")
        cls.dani = cls.usuario("dani", "equipo", "Dani", "Tres")
        cls.lectora = cls.usuario("lectora", "consulta", "Eva", "Cuatro")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")
        cls.norte = contactos.crear(cls.jefa, {"tipo": "empresa", "nombre": "Cliente Norte"})
        cls.sur = contactos.crear(cls.jefa, {"tipo": "empresa", "nombre": "Cliente Sur"})
        cls.p_norte = servicios.crear_proyecto(cls.jefa, cls.norte, "Proyecto Norte", responsable=cls.beto,
                                               miembros=[cls.carla])  # fmt: skip
        cls.p_sur = servicios.crear_proyecto(cls.jefa, cls.sur, "Proyecto Sur", responsable=cls.dani)
        cls.hoy = timezone.localdate()

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def paquete(self, proyecto=None, horas="10", inicio=None, vence=None):
        return servicios.crear_paquete(proyecto or self.p_norte, self.jefa, h(horas), inicio or date(2020, 1, 1), vence)

    def horas(self, proyecto=None, usuario=None, horas="1", fecha=None, **campos):
        proyecto = proyecto or self.p_norte
        usuario = usuario or self.beto
        return servicios.registrar_horas(proyecto, usuario, fecha or self.hoy, h(horas), **campos)
