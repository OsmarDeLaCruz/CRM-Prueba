"""djangom.pos: las pantallas de referencia, con el flujo del lector de código. Nuevo, sin proyecto de origen."""

import uuid
from io import BytesIO

from django.urls import reverse
from openpyxl import load_workbook

from djangom.auditoria import Evento, registrar
from djangom.pagos.models import Pago
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import Caja, EstadoMostrador, VentaMostrador
from tests.pos_base import Base, D


class CobroTests(Base):
    def setUp(self):
        self.client.force_login(self.cajero)
        self.turno = self.abrir()
        self.url = reverse("djangom_pos:cobrar", args=[self.turno.pk])

    def pasar(self, respuesta, codigo, piezas="1"):
        """Lo que hace el lector: el código y Enter sobre el formulario de agregar, con lo que trae la pantalla."""
        c = respuesta.context
        return self.client.post(self.url, {
            "clave": c["clave"], "codigo": [x["codigo"] for x in c["lineas"]],
            "cantidad": [x["cantidad"] for x in c["lineas"]], "buscar": codigo, "piezas": piezas,
        })  # fmt: skip

    def cobrar(self, respuesta, **pagos):
        c = respuesta.context
        return self.client.post(self.url, {
            "clave": c["clave"], "accion": "cobrar", "codigo": [x["codigo"] for x in c["lineas"]],
            "cantidad": [x["cantidad"] for x in c["lineas"]], **pagos,
        })  # fmt: skip

    def test_el_lector_agrega_suma_y_el_foco_vuelve_al_codigo(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'name="buscar" autocomplete="off" autofocus')
        r = self.pasar(r, "T-1")
        r = self.pasar(r, "t-1")
        r = self.pasar(r, "S-9", "2")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["lineas"], [{"codigo": "T-1", "cantidad": "2"}, {"codigo": "S-9", "cantidad": "2"}])
        self.assertEqual(r.context["venta"].total, D("292"))
        self.assertContains(r, "Cobrar $292.00")
        self.assertContains(r, 'name="buscar" autocomplete="off" autofocus')

    def test_codigo_desconocido_sugiere_por_nombre(self):
        r = self.pasar(self.client.get(self.url), "Tornil")
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "No hay un producto con el código", status_code=422)
        self.assertEqual(r.context["sugeridos"], [self.tornillo])
        self.assertEqual(r.context["lineas"], [])

    def test_quitar(self):
        r = self.pasar(self.client.get(self.url), "T-1")
        r = self.pasar(r, "S-9")
        c = r.context
        r = self.client.post(self.url, {
            "clave": c["clave"], "codigo": [x["codigo"] for x in c["lineas"]],
            "cantidad": [x["cantidad"] for x in c["lineas"]], "quitar": "0",
        })  # fmt: skip
        self.assertEqual([x["codigo"] for x in r.context["lineas"]], ["S-9"])

    def test_cantidad_mala_no_agrega(self):
        r = self.pasar(self.client.get(self.url), "T-1", "-1")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.context["lineas"], [])

    def test_cobra_con_varias_formas_y_muestra_el_cambio(self):
        r = self.pasar(self.client.get(self.url), "T-1", "2")
        r = self.cobrar(r, pago_01="200", pago_04="32", referencia_04="v-9")
        hecha = VentaMostrador.objects.get()
        self.assertRedirects(r, reverse("djangom_pos:venta", args=[hecha.pk]) + "?nueva=1")
        self.assertEqual(Pago.objects.get(forma_pago="04").referencia, "v-9")
        r = self.client.get(reverse("djangom_pos:venta", args=[hecha.pk]) + "?nueva=1")
        self.assertContains(r, "Nueva venta")

    def test_doble_envio_cobra_una_vez(self):
        r = self.pasar(self.client.get(self.url), "T-1", "2")
        primera = self.cobrar(r, pago_01="232")
        segunda = self.cobrar(r, pago_01="232")
        self.assertEqual(primera.url, segunda.url)
        self.assertEqual(VentaMostrador.objects.count(), 1)
        self.assertEqual(Pago.objects.count(), 1)

    def test_si_falla_conserva_lo_capturado(self):
        r = self.pasar(self.client.get(self.url), "T-1", "2")
        r2 = self.cobrar(r, pago_01="1")
        self.assertEqual(r2.status_code, 422)
        self.assertContains(r2, "Faltan", status_code=422)
        self.assertEqual(r2.context["clave"], r.context["clave"])
        self.assertEqual(r2.context["lineas"], r.context["lineas"])
        self.assertContains(r2, 'value="1"', status_code=422)
        self.assertFalse(VentaMostrador.objects.exists())

    def test_sin_existencia_avisa(self):
        r = self.pasar(self.client.get(self.url), "T-1", "11")
        r = self.cobrar(r, pago_01="5000")
        self.assertContains(r, "No alcanza", status_code=422)

    def test_turno_cerrado_no_cobra(self):
        pos.cerrar_turno(self.turno, self.cajero, {"01": "500"})
        self.assertRedirects(self.client.get(self.url), reverse("djangom_pos:turno", args=[self.turno.pk]))


class HistorialPorObjetoTests(Base):
    """Auditoría de seguridad run-1, 2026-11-15 (djangom.pos.vistas.registros_de-sin-filtro-por-objeto): el detalle
    de un turno o de una venta muestra solo la bitácora de ese objeto, no la de todos los turnos o ventas."""

    def test_el_detalle_de_un_turno_no_trae_la_bitacora_de_otro(self):
        uno = self.abrir()
        pos.cerrar_turno(uno, self.cajero, {"01": D("500")})
        dos = self.abrir()
        self.client.force_login(self.supervisor)
        for turno in (uno, dos):
            registros = list(self.client.get(reverse("djangom_pos:turno", args=[turno.pk])).context["registros"])
            self.assertTrue(registros)
            self.assertEqual({r.object_id for r in registros}, {str(turno.pk)})

    def test_el_detalle_de_una_venta_no_trae_la_bitacora_de_otra(self):
        turno = self.abrir()
        uno = self.vender(turno)
        dos = self.vender(turno)
        for venta in (uno, dos):
            registrar(venta, self.supervisor, Evento.NOTA, nota=f"Factura de {venta.pk}.")
        self.client.force_login(self.supervisor)
        for venta in (uno, dos):
            registros = list(self.client.get(reverse("djangom_pos:venta", args=[venta.pk])).context["registros"])
            self.assertTrue(registros)
            self.assertEqual({r.object_id for r in registros}, {str(venta.pk)})


class PantallasTests(Base):
    def test_turnos_abrir_y_cerrar(self):
        self.client.force_login(self.cajero)
        r = self.client.get(reverse("djangom_pos:turnos"))
        self.assertContains(r, "Abrir turno")
        r = self.client.post(reverse("djangom_pos:abrir"), {"caja": self.caja.pk, "fondo": "100"})
        turno = self.caja.turnos.get()
        self.assertRedirects(r, reverse("djangom_pos:cobrar", args=[turno.pk]))
        r = self.client.get(reverse("djangom_pos:turnos"))
        self.assertContains(r, turno.folio)
        detalle = reverse("djangom_pos:turno", args=[turno.pk])
        self.assertContains(self.client.get(detalle), "Cerrar el turno")
        self.client.post(reverse("djangom_pos:movimiento", args=[turno.pk]), {
            "tipo": "entrada", "monto": "50", "motivo": "Morralla", "clave": str(uuid.uuid4()),
        })  # fmt: skip
        r = self.client.post(reverse("djangom_pos:cerrar", args=[turno.pk]), {"contado_01": ""}, follow=True)
        self.assertContains(r, "Escribe lo contado")
        turno.refresh_from_db()
        self.assertTrue(turno.abierto)
        r = self.client.post(reverse("djangom_pos:cerrar", args=[turno.pk]), {"contado_01": "149"}, follow=True)
        turno.refresh_from_db()
        self.assertFalse(turno.abierto)
        self.assertContains(r, "-1.00")
        self.assertNotContains(r, "Entrada o retiro de efectivo")

    def test_revertir_movimiento(self):
        self.client.force_login(self.cajero)
        turno = self.abrir()
        m = pos.registrar_movimiento(turno, self.cajero, "entrada", "5", "Morralla")
        self.client.post(reverse("djangom_pos:revertir_movimiento", args=[m.pk]))
        self.assertEqual(turno.movimientos.count(), 2)

    def test_cajas_alta_y_edicion(self):
        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(reverse("djangom_pos:cajas")), "Caja 1")
        self.assertEqual(self.client.get(reverse("djangom_pos:caja_nueva")).status_code, 200)
        r = self.client.post(
            reverse("djangom_pos:caja_nueva"),
            {"nombre": "Caja 2", "almacen": self.tienda.pk, "moneda": "MXN", "activa": "on"},
        )
        self.assertRedirects(r, reverse("djangom_pos:cajas"))
        nueva = Caja.objects.get(nombre="Caja 2")
        r = self.client.post(
            reverse("djangom_pos:caja", args=[nueva.pk]),
            {"nombre": "Caja dos", "almacen": self.tienda.pk, "moneda": "MXN"},
        )
        self.assertRedirects(r, reverse("djangom_pos:cajas"))
        nueva.refresh_from_db()
        self.assertEqual((nueva.nombre, nueva.activa), ("Caja dos", False))

    def test_ventas_ticket_cancelar_y_devolver(self):
        turno = self.abrir()
        uno = self.vender(turno, cobros=[Recibido("01", D("300"))])
        dos = self.vender(turno)
        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(reverse("djangom_pos:ventas")), str(uno.venta))
        self.assertContains(self.client.get(reverse("djangom_pos:venta", args=[uno.pk])), "Devolver toda la venta")
        self.assertContains(self.client.get(reverse("djangom_pos:ticket", args=[uno.pk])), "68.00")
        self.client.post(reverse("djangom_pos:cancelar", args=[uno.pk]), {"motivo": "Mal"})
        self.client.post(reverse("djangom_pos:devolver", args=[dos.pk]), {"motivo": "Regresó", "forma_pago": "01"})
        uno.refresh_from_db()
        dos.refresh_from_db()
        self.assertEqual((uno.estado, dos.estado), (EstadoMostrador.CANCELADA, EstadoMostrador.DEVUELTA))
        self.assertNotContains(self.client.get(reverse("djangom_pos:venta", args=[uno.pk])), "Devolver toda la venta")

    def test_excel_de_no_facturadas(self):
        turno = self.abrir()
        uno = self.vender(turno, cobros=[Recibido("04", D("32")), Recibido("01", D("200"))])
        self.vender(turno)
        pos.marcar_facturadas([turno.ventas.exclude(pk=uno.pk).get()], self.supervisor, "G-1")
        self.client.force_login(self.mirador)
        r = self.client.get(reverse("djangom_pos:exportar"), {"no_facturadas": "1"})
        self.assertEqual(r.status_code, 200)
        hoja = load_workbook(BytesIO(r.content)).active
        textos = [str(c.value) for fila in hoja.iter_rows() for c in fila if c.value is not None]
        self.assertTrue(any("Efectivo: 200.00" in t for t in textos), textos)
        self.assertIn(uno.venta.folio_pedido, textos)
        self.assertNotIn("G-1", textos)

    def test_permisos_de_las_pantallas(self):
        turno = self.abrir()
        hecha = self.vender(turno)
        self.client.force_login(self.mirador)
        self.assertEqual(self.client.get(reverse("djangom_pos:turnos")).status_code, 200)
        self.assertNotContains(self.client.get(reverse("djangom_pos:turnos")), "Abrir turno")
        for url in (reverse("djangom_pos:cobrar", args=[turno.pk]), reverse("djangom_pos:cajas")):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(
            self.client.post(reverse("djangom_pos:cancelar", args=[hecha.pk]), {"motivo": "m"}).status_code, 403
        )
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_pos:turnos")).status_code, 403)
        self.client.force_login(self.mirador)
        self.assertEqual(self.client.get(reverse("djangom_pos:turno", args=[turno.pk + 99])).status_code, 404)
