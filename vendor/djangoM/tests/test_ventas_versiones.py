"""Versiones de cotización: ventas.nueva_version y la oportunidad del embudo que la sigue.

T2-08, coebsa `comercial/servicios.py:227-262` (nueva_version) y 2f139db (desligar suelta versiones y copias).
Los casos de coherencia de coebsa que aplican aquí: folio `<base>-V<n>` sin encadenar sufijos, la anterior reemplazada
y sin más transiciones, una sola hija por versión, la copia fuera de la cadena, la oportunidad que sigue a la versión
nueva y la desligada que ya no la sigue.
"""

from django.db import IntegrityError, transaction
from django.urls import reverse

from djangom import acciones
from djangom.acciones.models import Ejecucion, Evento
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Oportunidad
from djangom.ventas import servicios
from djangom.ventas.models import Estado, Venta
from djangom.ventas.servicios import TransicionInvalida
from djangom.ventas.vistas import disponibles
from tests.ventas_base import Base, D, partida


class VersionesTest(Base):
    def enviada(self, **datos):
        return servicios.enviar(self.venta([partida(self.tornillo, "2"), partida(self.libro, "3")], **datos),
                                self.vendedor)  # fmt: skip

    def test_v2_con_folio_padre_y_los_precios_de_la_enviada(self):
        v1 = self.enviada()
        self.tornillo.precio = D("130")
        self.tornillo.save()
        v2 = servicios.nueva_version(v1, self.otro)
        v1.refresh_from_db()
        self.assertEqual((v2.folio, v2.version, v2.padre, v2.estado), (f"{v1.folio}-V2", 2, v1, Estado.BORRADOR))
        self.assertEqual(v1.estado, Estado.REEMPLAZADA)
        self.assertEqual(v2.vendedor, self.vendedor, "la versión sigue siendo del vendedor de la cotización")
        self.assertEqual(v2.total, v1.total, "es la misma negociación: no toma el precio de hoy")
        self.assertEqual(
            list(v2.partidas.values_list("producto", "cantidad", "precio_unitario")),
            list(v1.partidas.values_list("producto", "cantidad", "precio_unitario")),
        )

    def test_una_cotizacion_enviada_no_tiene_pagos_que_mover(self):
        """Auditoría 2b sobre T2-08: ¿quedan pagos colgados de la reemplazada? No pueden existir: una cotización enviada
        no es exigible (pagos.fuentes: `aceptada_el` vacío, y ACEPTADA no vuelve a ENVIADA), así que djangom.pagos le
        niega el cobro; un anticipo va al contacto, no a la venta, y lo toma la versión que se acepte."""
        from django.core.exceptions import ValidationError

        from djangom.pagos import servicios as pagos
        from djangom.pagos.models import Pago

        v1 = self.enviada()
        self.assertIsNone(v1.aceptada_el)
        with self.assertRaisesMessage(ValidationError, "no tiene saldo"):
            pagos.registrar_cobro(self.cliente, D("100"), documentos=[(v1, D("100"))], usuario=self.vendedor)
        anticipo = pagos.registrar_cobro(self.cliente, D("100"), anticipo=True, usuario=self.vendedor)
        v2 = servicios.nueva_version(v1, self.vendedor)
        self.assertFalse(Pago.objects.filter(venta__in=[v1, v2]).exists())
        self.assertTrue(Pago.objects.filter(pk__in=[p.pk for p in anticipo], venta__isnull=True).exists())

    def test_la_reemplazada_no_admite_otra_version_ni_cambios(self):
        v1 = self.enviada()
        servicios.nueva_version(v1, self.vendedor)
        with self.assertRaises(TransicionInvalida):
            servicios.nueva_version(v1, self.vendedor)
        self.assertEqual(Venta.objects.filter(padre=v1).count(), 1)
        for paso in (servicios.enviar, servicios.reabrir, servicios.aceptar):
            with self.subTest(paso=paso.__name__), self.assertRaises(TransicionInvalida):
                paso(v1, self.vendedor)
        with self.assertRaises(TransicionInvalida):
            servicios.cancelar(v1, self.vendedor, "Ya no")
        with self.assertRaises(TransicionInvalida):
            servicios.guardar_borrador(v1, self.vendedor, {"notas": "x"}, None)

    def test_v3_lleva_el_folio_de_la_primera(self):
        v1 = self.enviada()
        v2 = servicios.enviar(servicios.nueva_version(v1, self.vendedor), self.vendedor)
        v3 = servicios.nueva_version(v2, self.vendedor)
        self.assertEqual((v3.folio, v3.version, v3.padre, v3.folio_base), (f"{v1.folio}-V3", 3, v2, v1.folio))

    def test_borrador_pedido_y_cancelada_no_tienen_version(self):
        cancelada = servicios.cancelar(self.venta(), self.vendedor, "No")
        for venta in (self.venta(), self.pedido(), cancelada):
            with self.subTest(estado=venta.estado), self.assertRaises(TransicionInvalida):
                servicios.nueva_version(venta, self.vendedor)
        self.assertFalse(Venta.objects.exclude(version=1).exists())

    def test_la_copia_de_una_version_es_otra_cotizacion(self):
        v2 = servicios.nueva_version(self.enviada(), self.vendedor)
        copia = servicios.duplicar(v2, self.vendedor)
        self.assertEqual((copia.version, copia.padre), (1, None))
        self.assertNotIn("-V", copia.folio)

    def test_la_base_no_acepta_version_sin_padre(self):
        v = self.venta()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Venta.objects.filter(pk=v.pk).update(version=2)

    def test_reemplazada_sin_botones_de_escritura(self):
        v1 = self.enviada()
        self.assertTrue(disponibles(v1, True, True)["nueva_version"])
        servicios.nueva_version(v1, self.vendedor)
        v1.refresh_from_db()
        botones = disponibles(v1, True, True)
        self.assertEqual({k for k, v in botones.items() if v}, {"duplicar"})

    def test_accion_y_pantalla(self):
        v1 = self.enviada()
        hecho = acciones.ejecutar("ventas.nueva_version", self.vendedor, {"id": v1.pk, "nota": "Pidió 3"}, via="mcp")
        self.assertEqual(hecho.valor.padre, v1)
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, "ventas.version_nueva")
        salida = acciones.ejecutar("ventas.detalle", self.vendedor, {"id": hecho.valor.pk}, via="mcp").salida
        self.assertEqual((salida["version"], salida["version_anterior"]), (2, v1.pk))
        v2 = servicios.enviar(hecho.valor, self.vendedor)
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(reverse("djangom_ventas:nueva_version", args=[v2.pk]))
        v3 = Venta.objects.get(padre=v2)
        self.assertRedirects(respuesta, reverse("djangom_ventas:editar", args=[v3.pk]), fetch_redirect_response=False)


class VersionesEnElEmbudoTest(Base):
    """coebsa 2f139db: la oportunidad sigue a la versión vigente; desligarla suelta toda la cadena."""

    def oportunidad(self, venta, titulo="Equipo"):
        o = embudo.crear(self.gerente, {"titulo": titulo, "contacto": self.cliente})
        return embudo.enlazar_documento(o, self.gerente, venta)

    def enviada(self):
        return servicios.enviar(self.venta(), self.vendedor)

    def test_la_oportunidad_pasa_a_la_version_nueva(self):
        v1 = self.enviada()
        o = self.oportunidad(v1)
        v2 = servicios.nueva_version(v1, self.vendedor)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, v2)
        v3 = servicios.nueva_version(servicios.enviar(v2, self.vendedor), self.vendedor)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, v3)

    def test_desligar_suelta_la_cadena(self):
        v1 = self.enviada()
        o = self.oportunidad(v1)
        v2 = servicios.enviar(servicios.nueva_version(v1, self.vendedor), self.vendedor)
        embudo.enlazar_documento(o, self.gerente, None)
        v3 = servicios.nueva_version(v2, self.vendedor)
        o.refresh_from_db()
        self.assertEqual((o.documento_tipo, o.documento_id), (None, ""))
        otra = self.oportunidad(v3, "Otra")
        self.assertEqual(Oportunidad.objects.get(pk=otra.pk).documento, v3)

    def test_solo_mueve_lo_que_apunta_a_la_anterior(self):
        v1, ajena = self.enviada(), self.enviada()
        o, otra = self.oportunidad(v1), self.oportunidad(ajena, "Ajena")
        v2 = servicios.nueva_version(v1, self.vendedor)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, v2)
        self.assertEqual(Oportunidad.objects.get(pk=otra.pk).documento, ajena)
