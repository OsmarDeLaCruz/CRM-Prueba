"""djangom.pruebas.navegador sobre las pantallas de djangoM: el barrido de todo el URLconf de tests/navegador_urls.py y la
regresión de Creativo (2026-11-12: una tarjeta con `data-pedido` tumbó el JS del formulario de pedidos y con él el
arrastre del tablero; 1626 pruebas de servidor en verde). Corren con DJANGOM_NAVEGADOR=1."""

from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from djangom import permisos
from djangom.actividades import servicios as actividades
from djangom.catalogo.models import Producto
from djangom.compras import servicios as compras
from djangom.compras.servicios import DatosPartida as DatosCompra
from djangom.contactos import servicios as contactos
from djangom.embudo import servicios as embudo
from djangom.gastos import servicios as gastos
from djangom.permisos import registro
from djangom.proyectos import servicios as proyectos
from djangom.pruebas import navegador
from djangom.servicio import servicios as servicio
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta
from djangom.ventas.servicios import DatosPartida
from tests.app_prueba.models import Encargo
from tests.test_tablero import registrar as registrar_encargos

User = get_user_model()
AJUSTES = {"VENTAS_INVENTARIO": False, "AUTOMATIZACIONES_FLUJOS_AL_MIGRAR": False}


def siembra_de_migraciones():
    """Lo que siembran las migraciones (etapas del embudo y de producción, estados de servicio): TransactionTestCase
    vacía la base tras cada prueba y solo la primera clase lo vería."""
    from django.apps import apps
    from django.db import connection

    editor = SimpleNamespace(connection=connection)
    for modulo in ("embudo", "servicio", "produccion"):
        import_module(f"djangom.{modulo}.migrations.0002_sembrar").sembrar(apps, editor)


def sembrar_basico():
    """Un poco de todo lo que tiene pantalla de detalle: cliente, productos, un pedido y encargos del tablero."""
    siembra_de_migraciones()
    jefa = User.objects.create_superuser("jefa", "jefa@ejemplo.test", "x", first_name="Ana")
    cliente = contactos.crear(jefa, {
        "tipo": "empresa", "nombre": "Ejemplo Industrial", "rfc": "EJE010101AB1", "regimen_fiscal": "601",
        "cp_fiscal": "44100", "uso_cfdi": "G03", "correo": "compras@ejemplo.test",
    })  # fmt: skip
    tornillo = Producto.objects.create(codigo="T-1", nombre="Tornillo", precio=Decimal("100"), costo=Decimal("60"))
    Producto.objects.create(codigo="L-1", nombre="Libro", precio=Decimal("50"), iva="0")
    borrador = ventas.guardar_borrador(
        None, jefa, {"cliente": cliente}, [DatosPartida(producto=tornillo, cantidad=Decimal("2"))]
    )
    ventas.aceptar(borrador, jefa)
    proveedor = contactos.crear(jefa, {"tipo": "empresa", "nombre": "Proveedora Ejemplo", "es_cliente": False,
                                       "es_proveedor": True})  # fmt: skip
    compras.guardar_borrador(
        None, jefa, {"proveedor": proveedor}, [DatosCompra(producto=tornillo, cantidad=Decimal("5"))]
    )
    embudo.crear(jefa, {"titulo": "Equipo para planta", "contacto": cliente, "monto": Decimal("10000")})
    servicio.crear(jefa, {"contacto": cliente, "asunto": "No enciende"})
    proyectos.crear_proyecto(jefa, cliente, "Proyecto Norte", responsable=jefa)
    categoria = gastos.crear_categoria(jefa, {"nombre": "Papelería", "exige_comprobante": False})
    gastos.crear(
        jefa, {"categoria": categoria, "concepto": "Taxi", "fecha": timezone.localdate(), "importe": Decimal("116")}
    )
    actividades.crear(jefa, titulo="Llamar al cliente", vence=timezone.localdate(), objeto=cliente)
    for alta, (titulo, etapa) in enumerate([("Uno", "nuevo"), ("Dos", "nuevo"), ("Tres", "en_curso")]):
        Encargo.objects.create(titulo=titulo, etapa=etapa, alta=alta, responsable=jefa)
    return jefa


class _ConPermisos:
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        registrar_encargos()
        super().setUpClass()


@override_settings(ROOT_URLCONF="tests.navegador_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class BarridoTests(_ConPermisos, navegador.Barrido):
    excluir = {
        "djangom_bandeja:eventos": "flujo SSE que no termina: el cliente de pruebas se quedaría leyendo",
    }

    def usuario(self):
        return self.jefa

    def sembrar(self):
        permisos.sincronizar()
        self.jefa = sembrar_basico()

    def test_barrido(self):
        super().test_barrido()
        # El barrido sí abrió pantallas con JS de djangoM, no solo redirecciones.
        for ruta in (
            "/ventas/",
            "/ventas/nueva/",
            "/encargos/tablero/",
            "/pagos/cobrar/",
            "/contactos/",
            f"/ventas/{Venta.objects.get().pk}/",
        ):
            self.assertIn(ruta, self.abiertas)


# El arranque del segundo tablero (#dm-tablero-roto) truena: Sortable.create se envuelve antes de que cargue.
ROMPER_ROTO = """
Object.defineProperty(window, "Sortable", {
  configurable: true,
  set(real) {
    const create = real.create.bind(real);
    real.create = (el, opciones) => {
      if (el.closest("#dm-tablero-roto")) throw new Error("arranque roto a propósito");
      return create(el, opciones);
    };
    Object.defineProperty(window, "Sortable", { value: real, writable: true, configurable: true });
  },
});
"""


@override_settings(ROOT_URLCONF="tests.navegador_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class TableroConVecinosTests(_ConPermisos, navegador.EnNavegador):
    tolerar = (r"djangom tablero/tablero: .*arranque roto a propósito",)
    raices = {**navegador.RAICES, "tablero/tablero": "[data-dm-tablero]:not(#dm-tablero-roto)"}

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        self.jefa = sembrar_basico()

    def test_arrastra_y_guarda_con_vecinos_que_confunden(self):
        self.pagina.add_init_script(ROMPER_ROTO)
        self.abrir("/pruebas/tablero-con-vecinos/", self.jefa)
        # El roto se reportó y no quedó listo; el bueno sí, aunque esté antes en la página.
        self.assertTrue(any("arranque roto a propósito" in linea for linea in self.consola))
        roto = self.pagina.locator("#dm-tablero-roto")
        self.assertNotIn("tablero/tablero", roto.get_attribute("data-dm-listo") or "")
        tablero = self.esperar_listo("[data-dm-tablero]:not(#dm-tablero-roto)", "tablero/tablero")
        # El bloque con data-previa no es el formulario de cobro: cobro.js no lo toma.
        self.assertIsNone(self.pagina.locator("[data-pedido]").get_attribute("data-dm-listo"))

        encargo = Encargo.objects.get(titulo="Dos")
        tarjeta = tablero.locator(f'[data-dm-tarjeta="{encargo.pk}"]')
        destino = tablero.locator('[data-dm-columna="listo"] [data-dm-lista]')
        origen, meta = tarjeta.bounding_box(), destino.bounding_box()
        mouse = self.pagina.mouse
        mouse.move(origen["x"] + origen["width"] / 2, origen["y"] + origen["height"] / 2)
        mouse.down()
        pasos = 12
        for i in range(1, pasos + 1):
            mouse.move(
                origen["x"] + (meta["x"] + 40 - origen["x"]) * i / pasos,
                origen["y"] + (meta["y"] + 30 - origen["y"]) * i / pasos,
            )
            self.pagina.wait_for_timeout(20)
        mouse.up()

        self.pagina.wait_for_function(
            "(pk) => { const t = document.querySelector(`[data-dm-tarjeta='${pk}']`);"
            " return t && t.closest('[data-dm-columna]').dataset.dmColumna === 'listo' && !t.hasAttribute('aria-busy'); }",
            arg=str(encargo.pk),
        )
        encargo.refresh_from_db()
        self.assertEqual(encargo.etapa, "listo")
        # Tras recargar, sigue en «Listos»: lo guardó el servidor.
        self.abrir("/encargos/tablero/")
        columna = self.pagina.locator(f'[data-dm-tarjeta="{encargo.pk}"]').evaluate(
            "(t) => t.closest('[data-dm-columna]').dataset.dmColumna"
        )
        self.assertEqual(columna, "listo")
