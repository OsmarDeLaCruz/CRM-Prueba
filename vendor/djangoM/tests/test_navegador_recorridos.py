"""Recorridos con mouse y teclado de Playwright sobre pantallas reales de djangoM (tests/navegador_urls.py): diálogos,
autocompletar, captura de partidas, vista previa del cobro y actividades. El arrastre del tablero está en
tests/test_navegador.py; lo demás lo cubre el barrido. Corren con DJANGOM_NAVEGADOR=1."""

import re

from django.test import override_settings

from djangom.actividades.models import Actividad
from djangom.contactos.models import Contacto
from djangom.pruebas import navegador
from djangom.ventas.models import Venta
from tests.test_navegador import AJUSTES, _ConPermisos, sembrar_basico


@override_settings(ROOT_URLCONF="tests.navegador_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class RecorridosTests(_ConPermisos, navegador.EnNavegador):
    def setUp(self):
        super().setUp()
        self.jefa = sembrar_basico()
        self.cliente = Contacto.objects.get(nombre="Ejemplo Industrial")

    def test_captura_con_autocompletar_partida_y_totales(self):
        p = self.abrir("/ventas/nueva/", self.jefa)
        self.esperar_listo("form[data-dm-documento-captura]", "documentos/captura")

        # Cliente con el autocompletar de djangom/ui: teclear, bajar con la flecha y elegir con Enter.
        campo = p.locator("#id_cliente")
        campo.press_sequentially("Ejemplo", delay=30)
        p.locator("#id_cliente_lista [role=option]").first.wait_for()
        campo.press("ArrowDown")
        campo.press("Enter")
        self.assertEqual(p.locator("#id_cliente_valor").input_value(), str(self.cliente.pk))
        self.assertEqual(campo.input_value(), "Ejemplo Industrial")

        # Partida nueva con el botón, producto con su buscador y cantidad: el servidor recalcula los totales.
        antes = p.locator("[data-dm-documento-renglon]:not([hidden])").count()
        p.locator("[data-dm-documento-agregar]").click()
        renglones = p.locator("[data-dm-documento-renglon]:not([hidden])")
        self.assertEqual(renglones.count(), antes + 1)
        renglon = renglones.last
        buscar = renglon.locator("input[name$='-buscar']")
        buscar.press_sequentially("Torn", delay=30)
        renglon.locator("[role=option]").first.click()
        renglon.locator("input[name$='-cantidad']").fill("3")
        # 3 × $100 más IVA del 16 %.
        p.locator(".dm-documento-total dd").filter(has_text="348").wait_for()
        self.assertIn("300", renglon.locator("[data-dm-documento-importe]").inner_text())

    def test_dialogo_abre_con_foco_y_cierra_con_esc(self):
        venta = Venta.objects.get()
        p = self.abrir(f"/ventas/{venta.pk}/", self.jefa)
        p.locator(".dm-documento-mas summary").click()  # el botón vive en el menú «Más»
        boton = p.locator("[data-dm-abrir='dm-ventas-cancelar']")
        boton.click()
        dialogo = p.locator("dialog#dm-ventas-cancelar")
        self.assertTrue(dialogo.evaluate("(d) => d.open"))
        # El foco entra al diálogo (y luego vuelve a su abridor) en el siguiente cuadro: se espera, no se lee de inmediato.
        p.wait_for_function("() => !!document.activeElement.closest('dialog#dm-ventas-cancelar')")
        p.keyboard.press("Escape")
        p.wait_for_function("() => !document.querySelector('dialog#dm-ventas-cancelar').open")
        # El menú «Más» se cerró al abrir el diálogo: el foco vuelve a su summary, que sí se ve.
        p.wait_for_function("() => document.activeElement === document.querySelector('.dm-documento-mas > summary')")

    def test_cobro_pinta_la_vista_previa_al_teclear(self):
        p = self.abrir(f"/pagos/cobrar/?cliente={self.cliente.pk}&moneda=MXN", self.jefa)
        self.esperar_listo("form[data-dm-cobro-previa]", "pagos/cobro")
        p.locator("[name=monto]").press_sequentially("100", delay=30)
        reparto = p.locator("#dm-pagos-reparto")
        reparto.filter(has_text=re.compile(r"100")).wait_for()
        self.assertTrue(reparto.inner_text().strip())

    def test_actividad_se_completa_en_su_dialogo(self):
        actividad = Actividad.objects.get()
        p = self.abrir("/actividades/", self.jefa)
        p.get_by_title("Completar con resultado y siguiente paso").first.click()
        dialogo = p.locator("dialog[data-dm-dialogo-caja]")
        dialogo.locator("form").wait_for()
        self.assertTrue(dialogo.evaluate("(d) => d.open"))
        dialogo.locator("textarea, input[type=text]").first.fill("Contestó; pide cotización")
        with p.expect_navigation():
            dialogo.locator("[type=submit]").first.click()
        actividad.refresh_from_db()
        self.assertEqual(actividad.estado, "hecha")
