"""Base de las pruebas de djangom.pos: roles de caja, un almacén que no es el por defecto, existencias y una lista de precios.

Montos dorados: «Tornillo» a $100 + IVA 16 % = $116 por pieza, «Libro» a $50 sin IVA, «Caja mayoreo» de la lista con
«Tornillo» a $80 + IVA = $92.80. Sin datos de nadie.
"""

import uuid
from decimal import Decimal

from django.test import override_settings

from djangom import permisos
from djangom.catalogo.models import ListaPrecios, PrecioEnLista
from djangom.contactos import servicios as contactos
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen
from djangom.permisos import registro
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido

from .ventas_base import AJUSTES, D, producto
from .ventas_base import Base as VentasBase

AJUSTES_POS = {
    **AJUSTES,
    "VENTAS_INVENTARIO": True,
    "PERIODO_ANIO_MIN": 2020,
    "DOCUMENTOS_EMISOR": {"nombre": "Comercio Ejemplo"},
}


@override_settings(ROOT_URLCONF="tests.pos_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES_POS)
class Base(VentasBase):
    """Roles: mirador (pos.ver), cajero (pos.editar) y supervisor (pos.administrar)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("mirador", "Mirador", {"pos": "ver"})
        permisos.registrar_rol("cajero", "Cajero", {"pos": "editar"})
        permisos.registrar_rol("supervisor", "Supervisor", {"pos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.mirador = cls.usuario("mirador", "mirador")
        cls.cajero = cls.usuario("cajero", "cajero", "Dora", "Caja")
        cls.supervisor = cls.usuario("supervisor", "supervisor", "Elsa", "Super")
        cls.central = Almacen.objects.create(nombre="Central", clave="CEN", por_defecto=True)
        cls.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        cls.publico = contactos.crear(cls.gerente, {"tipo": "persona", "nombre": "Público en general"})
        cls.mayoreo = ListaPrecios.objects.create(nombre="Mayoreo")
        PrecioEnLista.objects.create(lista=cls.mayoreo, producto=cls.tornillo, precio=D("80"))
        inventario.entrada(cls.tornillo, cls.tienda, 10, D("60"), usuario=cls.gerente)
        inventario.entrada(cls.libro, cls.tienda, 5, D("20"), usuario=cls.gerente)
        cls.servicio = producto("S-9", "30", nombre="Envoltura", tipo="servicio", inventariable=False, iva="0")
        cls.caja = pos.guardar_caja(cls.supervisor, {"nombre": "Caja 1", "almacen": cls.tienda, "cliente": cls.publico})

    def abrir(self, fondo="500", caja=None):
        return pos.abrir_turno(caja or self.caja, self.cajero, fondo)

    def vender(self, turno, lineas=None, cobros=None, *, clave=None, **extra):
        lineas = lineas if lineas is not None else [pos.Linea(self.tornillo, D("2"))]
        cobros = cobros if cobros is not None else [Recibido("01", D("232"))]
        return pos.vender(turno, self.cajero, lineas, cobros, clave=clave or uuid.uuid4(), **extra)

    def existencia(self, prod=None, almacen=None) -> Decimal:
        return inventario.existencia(prod or self.tornillo, almacen or self.tienda)
