"""Acuerdos de la reunión del 6 de noviembre en Compras: «Exportar backlog (Excel)» junto a «Exportar las elegidas», y
Almacén fuera del módulo."""

from decimal import Decimal as D
from io import BytesIO

from django.urls import reverse
from openpyxl import load_workbook

from abasto import servicios as s
from abasto.models import Autorizador, EstadoSolicitud
from nucleo.models import AjustePermisos
from nucleo.tests import fabrica
from nucleo.tests.base import Base


def hoja(respuesta) -> list[dict]:
    """Las filas del Excel como dicts por encabezado."""
    filas = [list(f) for f in load_workbook(BytesIO(respuesta.content)).active.iter_rows(values_only=True)]
    cabeza = next(i for i, f in enumerate(filas) if "Pendiente" in f)
    return [dict(zip(filas[cabeza], f, strict=True)) for f in filas[cabeza + 1:] if f[0]]


class Backlog(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.jefe = self.usuario("direccion", "jefe@prueba.mx")
        Autorizador.objects.create(usuario=self.jefe, monto_maximo=D("1000000"))
        self.proveedor = fabrica.proveedor()
        self.motor = fabrica.producto("00-5010-20", costo="3000")
        self.sello = fabrica.producto("00-2040-10", costo="150")
        fabrica.almacen()
        self.client.force_login(self.compras)

    def orden(self, razon, partidas, *, enviar=True):
        solicitud = s.crear_solicitud(self.compras, razon_social=razon, partidas=partidas)
        solicitud = s.cambiar_estado_solicitud(solicitud, self.jefe, EstadoSolicitud.AUTORIZADA)
        orden = s.oc_desde_solicitudes(self.compras, razon_social=razon, proveedor=self.proveedor,
                                       solicitudes=[solicitud])  # fmt: skip
        if enviar:
            s.autorizar_oc(orden, self.jefe)
            orden = s.enviar_oc(orden, self.jefe)
        return orden

    def backlog(self):
        r = self.client.get(reverse("compras:ordenes_exportar"), {"backlog": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])
        return hoja(r)

    def test_los_dos_botones_estan_en_la_lista(self):
        r = self.client.get(reverse("compras:ordenes"))
        self.assertContains(r, "Exportar backlog (Excel)")
        self.assertContains(r, reverse("compras:ordenes_exportar") + "?backlog=1")

    def test_una_fila_por_partida_pendiente_de_lo_ya_enviado(self):
        enviada = self.orden(self.coe, [{"producto": self.motor, "cantidad": 4}, {"producto": self.sello, "cantidad": 10}])
        borrador = self.orden(self.coe, [{"producto": self.sello, "cantidad": 7}], enviar=False)
        motor, sello = enviada.partidas.order_by("posicion", "pk")
        s.recibir_oc(enviada, self.compras, {motor.pk: D("1"), sello.pk: D("10")})  # el sello llegó completo
        filas = self.backlog()
        self.assertEqual([(f["Orden"], f["Código"]) for f in filas], [(enviada.folio, "00-5010-20")])
        fila = filas[0]
        self.assertEqual((fila["Pedido"], fila["Recibido"], fila["Pendiente"]), (4, 1, 3))
        self.assertEqual(fila["Importe pendiente"], 9000)
        self.assertNotIn(borrador.folio, {f["Orden"] for f in filas})  # un borrador todavía no es backlog

    def test_orden_recibida_completa_sale_del_backlog(self):
        orden = self.orden(self.coe, [{"producto": self.motor, "cantidad": 2}])
        self.assertEqual(len(self.backlog()), 1)
        s.recibir_oc(orden, self.compras, {orden.partidas.get().pk: D("2")})
        self.assertEqual(self.backlog(), [])

    def test_sigue_la_empresa_activa_y_no_los_filtros_de_la_lista(self):
        from nucleo.empresa import SESION_EMPRESA

        coe = self.orden(self.coe, [{"producto": self.motor, "cantidad": 2}])
        cdm = self.orden(self.cdm, [{"producto": self.sello, "cantidad": 5}])
        r = self.client.get(reverse("compras:ordenes_exportar"), {"backlog": "1", "estado": "cancelada", "q": "nada"})
        self.assertEqual({f["Orden"] for f in hoja(r)}, {coe.folio, cdm.folio})
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        self.assertEqual({f["Orden"] for f in self.backlog()}, {cdm.folio})

    def test_el_excel_de_la_lista_sigue_igual(self):
        orden = self.orden(self.coe, [{"producto": self.motor, "cantidad": 2}])
        r = self.client.get(reverse("compras:ordenes_exportar"))
        libro = load_workbook(BytesIO(r.content)).active
        textos = {c for fila in libro.iter_rows(values_only=True) for c in fila if isinstance(c, str)}
        self.assertIn(orden.folio, textos)
        self.assertIn("Autorización", textos)
        self.assertNotIn("Pendiente", textos)


class AlmacenFueraDeCompras(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.almacen = self.usuario("almacen", "almacen@prueba.mx")
        self.client.force_login(self.almacen)

    def test_ni_pantallas_ni_menu(self):
        for nombre in ("compras:ordenes", "compras:solicitudes", "compras:ordenes_exportar"):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 403, nombre)
        r = self.client.get(reverse("inicio"))
        self.assertNotContains(r, reverse("compras:ordenes"))
        self.assertNotContains(r, reverse("compras:solicitudes"))
        self.assertContains(r, reverse("almacen:inventario"))  # lo suyo sigue

    def test_a_una_cuenta_se_le_puede_devolver_en_usuarios(self):
        AjustePermisos.objects.create(usuario=self.almacen, modulos={"ordenes_compra": "V"})
        self.assertEqual(self.client.get(reverse("compras:ordenes")).status_code, 200)
        self.assertContains(self.client.get(reverse("inicio")), reverse("compras:ordenes"))
