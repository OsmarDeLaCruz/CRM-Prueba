"""Base de las pruebas de djangom.comisiones: roles, dos comisionistas y una fuente doble que da lo que la prueba le ponga.

`jefa` administra; `ana` y `beto` ven solo lo suyo. Las fechas son de un año pasado y fijo: todo mes ya terminó y se puede
cerrar. La fuente «prueba» hace de cualquier giro; la de referencia sobre cobros se prueba en test_comisiones_cobros.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom import acciones, permisos
from djangom.comisiones import fuentes, servicios
from djangom.comisiones.fuentes import Base as BaseDeFuente
from djangom.comisiones.models import Comision
from djangom.permisos import registro

User = get_user_model()
D = Decimal
ENERO = date(2025, 1, 1)
FEBRERO = date(2025, 2, 1)
MARZO = date(2025, 3, 1)


class Doble:
    """Una fuente en memoria: lo que está en `bases` existe y lo que está en `revertidas` se revirtió."""

    def __init__(self):
        self.bases: list[BaseDeFuente] = []
        self.revertidas: dict[str, date] = {}

    def dar_bases(self, desde, hasta, organizacion):
        return [b for b in self.bases if desde <= b.fecha <= hasta and b.categoria != f"no-{organizacion}"]

    def dar_revertidas(self, claves):
        return {c: f for c, f in self.revertidas.items() if c in claves}


@override_settings(ROOT_URLCONF="tests.comisiones_urls", LOGIN_URL="/entrar/", DJANGOM={})
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("comisionista", "Comisionista", {"comisiones": "ver"})
        permisos.registrar_rol("jefe_comisiones", "Jefe", {"comisiones": "administrar", "auditoria": "ver", "pagos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefa = cls.usuario("jefa", "jefe_comisiones", "Jefa", "Uno")
        cls.ana = cls.usuario("ana", "comisionista", "Ana", "Dos")
        cls.beto = cls.usuario("beto", "comisionista", "Beto", "Tres")
        cls.sin_rol = User.objects.create_user("sinrol", password="x")

    def setUp(self):
        self.doble = Doble()
        fuentes._FUENTES["prueba"] = fuentes.Fuente("prueba", "Prueba", self.doble.dar_bases, self.doble.dar_revertidas)
        self.addCleanup(fuentes._FUENTES.pop, "prueba")

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def base(self, clave="a", fecha=date(2025, 1, 15), monto="1000", persona=None, **campos):
        persona = persona or self.ana
        b = BaseDeFuente(clave, fecha, D(monto), persona.pk, referencia=f"Ref {clave}", **campos)
        self.doble.bases.append(b)
        return b

    def regla(self, porcentaje="10", desde=date(2020, 1, 1), hasta=None, nombre="General", **campos):
        datos = {"nombre": nombre, "porcentaje": D(porcentaje), "vigente_desde": desde, "vigente_hasta": hasta, **campos}
        return servicios.crear_regla(datos, self.jefa)

    def regla_fija(self, monto="250", desde=date(2020, 1, 1), nombre="Fija", **campos):
        return servicios.crear_regla(
            {"nombre": nombre, "modo": "monto", "monto": D(monto), "vigente_desde": desde, **campos}, self.jefa
        )

    def calcular(self, mes=ENERO, usuario=None):
        return servicios.calcular(mes, usuario or self.jefa)

    def cerrar(self, mes=ENERO, usuario=None):
        return servicios.cerrar_periodo(mes, usuario or self.jefa)

    def neto(self, **filtro) -> Decimal:
        return sum((c.monto for c in Comision.objects.filter(**filtro)), D("0"))

    def correr(self, nombre, usuario, datos=None, **kw):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp", **kw)
