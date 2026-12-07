"""Base de las pruebas de djangom.compras: roles, un proveedor con el RFC de los XML de tests/cfdi, productos y órdenes
listas para recibir. Sin pruebas propias.

RFC con forma real del SAT que no son de nadie: el proveedor PRV020202CD3 y la empresa EMP010101AB2 (receptor de los
CFDI de ejemplo).
"""

from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.catalogo.models import Producto
from djangom.compras import servicios
from djangom.compras.servicios import DatosPartida
from djangom.contactos import servicios as contactos
from djangom.permisos import registro

User = get_user_model()
D = Decimal
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
CFDI = Path(__file__).resolve().parent / "cfdi"
RFC_EMPRESA = "EMP010101AB2"
RFC_PROVEEDOR = "PRV020202CD3"
# Sin inventario salvo en las pruebas de esa integración: djangom.inventario está instalado en la suite.
AJUSTES = {
    "COMPRAS_INVENTARIO": False, "COMPRAS_RFC_EMPRESA": RFC_EMPRESA, "CATALOGO_PERMISO_BUSCAR": "compras.ver",
    "VENTAS_INVENTARIO": False, "PERIODO_ANIO_MIN": 2020,
    "ADJUNTOS_MODELOS": ["djangom_compras.facturaproveedor"],
    "ADJUNTOS_EXTENSIONES": ["pdf", "xml", "jpg", "png"],
}  # fmt: skip


def xml(nombre: str = "factura.xml", reemplazos: dict | None = None) -> bytes:
    """Los bytes del XML de ejemplo de tests/cfdi, con reemplazos de texto {"viejo": "nuevo"} si se dan."""
    texto = (CFDI / nombre).read_text(encoding="utf-8")
    for viejo, nuevo in (reemplazos or {}).items():
        texto = texto.replace(viejo, nuevo)
    return texto.encode("utf-8")


def partida(prod=None, cantidad="1", costo=None, **datos) -> DatosPartida:
    return DatosPartida(
        producto=prod, cantidad=D(cantidad), costo_unitario=None if costo is None else D(costo), **datos
    )


@override_settings(ROOT_URLCONF="tests.compras_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class Base(TestCase):
    """Roles: consulta (compras.ver), comprador (compras.editar), gerente (compras y pagos administrar) y tesorero
    (pagos.administrar y compras.ver)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        lectura = {"contactos": "ver", "catalogo": "ver"}
        permisos.registrar_rol("consulta", "Consulta", {**lectura, "compras": "ver"})
        permisos.registrar_rol("comprador", "Comprador", {**lectura, "compras": "editar", "adjuntos": "editar"})
        permisos.registrar_rol(
            "gerente", "Gerente",
            {"contactos": "administrar", "catalogo": "ver", "compras": "administrar", "pagos": "administrar",
             "adjuntos": "editar"},
        )  # fmt: skip
        permisos.registrar_rol("tesorero", "Tesorero", {**lectura, "compras": "ver", "pagos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.gerente = cls.usuario("gerente", "gerente", "Ana", "Gerente")
        cls.comprador = cls.usuario("comprador", "comprador", "Beto", "Compras")
        cls.otro = cls.usuario("otro", "comprador", "Carla", "Ruiz")
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.tesorero = cls.usuario("tesorero", "tesorero", "Elsa", "Tesorería")
        cls.proveedor = contactos.crear(cls.gerente, {
            "tipo": "empresa", "nombre": "Proveedora de Ejemplo", "rfc": RFC_PROVEEDOR, "regimen_fiscal": "601",
            "cp_fiscal": "44100", "es_cliente": False, "es_proveedor": True, "correo": "ventas@proveedora.test",
        })  # fmt: skip
        cls.otro_proveedor = contactos.crear(cls.gerente, {
            "tipo": "empresa", "nombre": "Otra Proveedora", "rfc": "OTR030303EF4", "regimen_fiscal": "601",
            "cp_fiscal": "64000", "es_cliente": False, "es_proveedor": True,
        })  # fmt: skip
        cls.cliente = contactos.crear(cls.gerente, {"tipo": "persona", "nombre": "Solo Cliente"})
        cls.tornillo = Producto.objects.create(
            codigo="T-1", nombre="Tornillo", precio=D("100"), costo=D("50"), unidad_texto="pieza"
        )
        cls.libro = Producto.objects.create(codigo="L-1", nombre="Libro", precio=D("80"), costo=D("40"), iva="0")
        cls.flete = Producto.objects.create(
            codigo="S-1", nombre="Flete", tipo="servicio", inventariable=False, precio=D("0"), costo=D("1000"),
            retiene_iva=D("0.04"),
        )  # fmt: skip

    @staticmethod
    def usuario(nombre, rol, first_name="", last_name=""):
        u = User.objects.create_user(nombre, password="x", first_name=first_name, last_name=last_name)
        permisos.asignar_rol(u, rol)
        return u

    def orden(self, partidas=None, usuario=None, **datos):
        datos.setdefault("proveedor", self.proveedor)
        if partidas is None:
            partidas = [partida(self.tornillo, "10")]
        return servicios.guardar_borrador(None, usuario or self.comprador, datos, partidas)

    def enviada(self, partidas=None, usuario=None, **datos):
        return servicios.enviar(self.orden(partidas, usuario, **datos), usuario or self.comprador)

    def recibida(self, cantidad="10", **datos):
        """Una orden de 10 tornillos a $50 (más IVA: $580) con `cantidad` recibida."""
        orden = self.enviada(**datos)
        servicios.recibir(orden, self.comprador, {orden.partidas.get().pk: D(cantidad)})
        orden.refresh_from_db()
        return orden
