"""Datos y base comunes de tests/test_catalogo.py y tests/test_catalogo_vistas.py (sin pruebas propias)."""

import io
from datetime import timedelta
from decimal import Decimal

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from djangom import permisos
from djangom.catalogo import servicios
from djangom.catalogo.models import Categoria, ListaPrecios, PrecioEnLista, Producto
from djangom.permisos import registro

User = get_user_model()
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
D = Decimal
HOY = timezone.localdate()
AYER = HOY - timedelta(days=1)
MANANA = HOY + timedelta(days=1)


def libro(filas, encabezados) -> bytes:
    wb = openpyxl.Workbook()
    hoja = wb.active
    hoja.append(encabezados)
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


def producto(codigo="P-1", precio="100", **datos) -> Producto:
    datos.setdefault("nombre", f"Producto {codigo}")
    return Producto.objects.create(codigo=codigo, precio=D(precio), **datos)


def renglon(lista, prod, *, precio=None, descuento=None, desde="1") -> PrecioEnLista:
    """Directo al modelo, sin validar: las pruebas de precio_de también arman casos que la validación no deja."""
    return PrecioEnLista.objects.create(
        lista=lista, producto=prod, cantidad_minima=D(desde),
        precio=None if precio is None else D(precio), descuento=None if descuento is None else D(descuento),
    )  # fmt: skip


@override_settings(ROOT_URLCONF="tests.catalogo_urls", LOGIN_URL="/entrar/")
class Base(TestCase):
    """Roles: consulta (ver), captura (editar) y jefe (administrar el catálogo)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("catalogo", "Catálogo")
        permisos.registrar_modulo("adjuntos", "Adjuntos")
        permisos.registrar_rol("consulta", "Consulta", {"catalogo": "ver"})
        permisos.registrar_rol("captura", "Captura", {"catalogo": "editar", "adjuntos": "editar"})
        permisos.registrar_rol("jefe", "Jefatura", {"catalogo": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.captura = cls.usuario("captura", "captura")
        cls.jefe = cls.usuario("jefe", "jefe")
        cls.papeleria = Categoria.objects.create(nombre="Papelería", orden=1)
        cls.tarjetas = Categoria.objects.create(nombre="Tarjetas", padre=cls.papeleria)
        cls.servicios_cat = Categoria.objects.create(nombre="Servicios", orden=2)

    @classmethod
    def usuario(cls, nombre, rol=None):
        u = User.objects.create_user(nombre, first_name=nombre.capitalize())
        if rol:
            permisos.asignar_rol(u, rol)
        return u

    def lista(self, nombre="Mayoreo", **datos) -> ListaPrecios:
        return ListaPrecios.objects.create(nombre=nombre, **datos)

    def crear(self, **datos) -> Producto:
        datos.setdefault("codigo", "A-1")
        datos.setdefault("nombre", "Artículo")
        return servicios.crear_producto(datos, self.captura)
