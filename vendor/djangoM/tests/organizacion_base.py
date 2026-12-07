"""Base de las pruebas de djangom.organizacion: dos razones sociales y quién trabaja en cuál. Sin pruebas propias.

Sobre la base de pagos, que trae al cliente y los productos: `uno` solo en A, `dos` solo en B, `ambos` en las dos, `ajeno`
en ninguna y `jefa` con todo. Los RFC tienen la forma del SAT y no son de nadie.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings

from djangom import permisos
from djangom.compras import servicios as compras
from djangom.compras.servicios import DatosPartida
from djangom.contactos import servicios as contactos
from djangom.organizacion.models import Membresia, Organizacion
from djangom.pagos import servicios as pagos
from djangom.permisos import registro
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta

from .pagos_base import AJUSTES_PAGOS, partida
from .pagos_base import Base as PagosBase

AJUSTES = {**AJUSTES_PAGOS, "COMPRAS_INVENTARIO": False, "CATALOGO_PERMISO_BUSCAR": "compras.ver"}
NIVELES = {"ventas": "editar", "contactos": "ver", "catalogo": "ver", "compras": "editar", "pagos": "administrar",
           "organizacion": "ver"}  # fmt: skip
ACTIVA = {"MIDDLEWARE": [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "djangom.organizacion.middleware.OrganizacionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]}  # fmt: skip


def organizacion(nombre: str, **datos) -> Organizacion:
    return Organizacion.objects.create(nombre=nombre, **datos)


@override_settings(ROOT_URLCONF="tests.organizacion_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class SinOrganizaciones(PagosBase):
    """Los roles y usuarios, sin ninguna organización ni membresía."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("operador", "Operador", NIVELES)
        permisos.registrar_rol("administra", "Administra", {**NIVELES, "organizacion": "administrar"})
        permisos.registrar_rol("direccion", "Dirección", todo=True)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.uno = cls.usuario("uno", "operador")
        cls.dos = cls.usuario("dos", "operador")
        cls.ambos = cls.usuario("ambos", "operador")
        cls.ajeno = cls.usuario("ajeno", "operador")
        cls.jefa = cls.usuario("jefa", "direccion")
        cls.proveedora = contactos.crear(cls.gerente, {
            "tipo": "empresa", "nombre": "Proveedora", "es_cliente": False, "es_proveedor": True,
        })  # fmt: skip

    @classmethod
    def _jefa(cls):
        # Otra instancia: el rol en caché no se deja copiar, y Django copia los atributos de setUpTestData en cada prueba.
        return get_user_model().objects.get(pk=cls.jefa.pk)

    @classmethod
    def pedido_en(cls, org, libros="2", usuario=None, cliente=None):
        """Un pedido de `libros` × $50 en la organización `org`."""
        usuario = usuario or cls._jefa()
        datos = {"cliente": cliente or cls.cliente}
        venta = ventas.guardar_borrador(None, usuario, datos, [partida(cls.libro, libros)], organizacion=org)
        return ventas.aceptar(venta, usuario)

    @classmethod
    def orden_en(cls, org, usuario=None):
        partidas = [DatosPartida(producto=cls.tornillo, cantidad=Decimal("1"), costo_unitario=Decimal("50"))]
        return compras.guardar_borrador(
            None, usuario or cls._jefa(), {"proveedor": cls.proveedora}, partidas, organizacion=org
        )

    @classmethod
    def cobro(cls, documentos, monto="100", **datos):
        datos.setdefault("usuario", cls._jefa())
        return pagos.registrar_cobro(cls.cliente, Decimal(monto), documentos=documentos, forma_pago="03", **datos)


class DosOrganizaciones(SinOrganizaciones):
    def huerfano(self, libros="2"):
        """Un pedido sin organización: lo que quedó de antes de abrir la primera."""
        venta = self.pedido_en(self.b, libros)
        Venta.objects.filter(pk=venta.pk).update(organizacion=None)
        venta.refresh_from_db()
        return venta

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.a = organizacion("Alfa", razon_social="Alfa SA", rfc="ALF010101AB1", regimen="601", cp="44100",
                             prefijo_folios="ALF")  # fmt: skip
        cls.b = organizacion("Beta", razon_social="Beta SA", rfc="BET010101AB1", regimen="601", cp="64000")
        for usuario, org in ((cls.uno, cls.a), (cls.dos, cls.b), (cls.ambos, cls.a), (cls.ambos, cls.b)):
            Membresia.objects.create(usuario=usuario, organizacion=org)
