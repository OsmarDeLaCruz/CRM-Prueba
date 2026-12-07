"""Base de las pruebas de djangom.ventas: roles, usuarios, un cliente con dirección y productos con su configuración
fiscal. Sin pruebas propias.

RFC con forma real del SAT que no es de nadie (EJE010101AB1), como en tests/contactos_base.py.
"""

from contextlib import contextmanager
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.db.models import QuerySet
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.permisos import registro
from djangom.ventas import servicios
from djangom.ventas.servicios import DatosPartida

User = get_user_model()
D = Decimal
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
# Sin inventario salvo en las pruebas de esa integración (test_ventas_documentos): djangom.inventario está instalado
# en la suite y sin almacén las reservas fallarían.
AJUSTES = {"CATALOGO_PERMISO_BUSCAR": "ventas.ver", "VENTAS_INVENTARIO": False}
HONORARIOS = {"iva": "16", "retiene_iva": D("0.106667"), "retiene_isr": D("0.10")}


def producto(codigo, precio, **datos) -> Producto:
    datos.setdefault("nombre", f"Producto {codigo}")
    return Producto.objects.create(codigo=codigo, precio=D(precio), **datos)


def partida(prod=None, cantidad="1", precio=None, **datos) -> DatosPartida:
    return DatosPartida(
        producto=prod, cantidad=D(cantidad), precio_unitario=None if precio is None else D(precio), **datos
    )


@contextmanager
def ocultar_primera(modelo):
    """La primera consulta `.first()` sobre `modelo` no encuentra nada: así ve el mundo una transacción que empezó
    antes de que otra guardara (la carrera de dos envíos del mismo formulario, sin hilos)."""
    real, pendiente = QuerySet.first, [True]

    def first(qs):
        if qs.model is modelo and pendiente:
            pendiente.clear()
            return None
        return real(qs)

    with mock.patch.object(QuerySet, "first", first):
        yield


@override_settings(ROOT_URLCONF="tests.ventas_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    """Roles: consulta (ver), vendedor (editar) y gerente (administrar ventas)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("consulta", "Consulta", {"ventas": "ver", "contactos": "ver"})
        permisos.registrar_rol(
            "vendedor", "Vendedor", {"ventas": "editar", "contactos": "editar", "catalogo": "ver", "adjuntos": "editar"}
        )
        permisos.registrar_rol("gerente", "Gerente", {"ventas": "administrar", "contactos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.gerente = cls.usuario("gerente", "gerente", "Ana", "Gerente")
        cls.vendedor = cls.usuario("vendedor", "vendedor", "Beto", "Ventas")
        cls.otro = cls.usuario("otro", "vendedor", "Carla", "Ruiz")
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.cliente = contactos.crear(cls.gerente, {
            "tipo": "empresa", "nombre": "Ejemplo Industrial", "rfc": "EJE010101AB1", "regimen_fiscal": "601",
            "cp_fiscal": "44100", "uso_cfdi": "G03", "correo": "compras@ejemplo.test",
        })  # fmt: skip
        cls.direccion = contactos.agregar_direccion(cls.cliente, cls.gerente, {
            "tipo": "entrega", "calle": "Av. Juárez", "numero_exterior": "100", "colonia": "Centro", "cp": "44100",
            "municipio": "Guadalajara", "estado": "JAL", "principal": True,
        })  # fmt: skip
        cls.tornillo = producto("T-1", "100", nombre="Tornillo", costo=D("60"), unidad_texto="pieza")
        cls.libro = producto("L-1", "50", nombre="Libro", iva="0")
        cls.consulta_medica = producto(
            "S-1", "30", nombre="Consulta", tipo="servicio", inventariable=False, iva="exento"
        )
        cls.asesoria = producto("S-2", "10000", nombre="Asesoría", tipo="servicio", inventariable=False, **HONORARIOS)

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def venta(self, partidas=None, usuario=None, **datos):
        datos.setdefault("cliente", self.cliente)
        if partidas is None:
            partidas = [partida(self.tornillo, "2")]
        return servicios.guardar_borrador(None, usuario or self.vendedor, datos, partidas)

    def pedido(self, partidas=None, usuario=None, **datos):
        return servicios.aceptar(self.venta(partidas, usuario, **datos), usuario or self.vendedor)
