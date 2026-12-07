"""La cotización alimenta el CRM sola (punto 4 de las pruebas del 5 nov) y un componente «requiere compra» genera su
solicitud al aceptar (punto 18)."""

from decimal import Decimal as D
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from djangom.embudo import servicios as embudo
from djangom.embudo.models import MotivoPerdida, Oportunidad, TipoEtapa
from djangom.ventas.models import Venta

from abasto.models import PartidaSolicitud, SolicitudCompra
from almacen.models import FichaProducto, Marca
from comercial import forecast
from comercial import servicios as s
from comercial.models import Cotizacion, EstadoCotizacion, FichaOportunidad, PartidaCotizacion
from comercial.servicios_crm import oportunidad_de
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion.models import EstadoMaterial, MaterialOT

E = EstadoCotizacion


class Escenario(Base):
    def setUp(self):
        self.etapas = fabrica.etapas()
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600")
        marca = Marca.objects.create(nombre="Goulds")
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"marca": marca})
        self.bomba.refresh_from_db()

    def cotizacion(self, usuario=None, vendedor=None, precio="50000", **extra):
        return s.guardar_cotizacion(
            None, usuario or self.direccion, razon_social=self.coe,
            datos={"cliente": self.cliente, "vendedor": vendedor or self.vendedor, **extra},
            partidas=[{"producto": self.bomba, "cantidad": 2, "precio_unitario": precio}],
        )  # fmt: skip

    def enviada(self, **kwargs):
        return s.cambiar_estado(self.cotizacion(**kwargs), self.direccion, E.ENVIADA)

    def aceptar(self, cot, accion="ninguna"):
        return s.convertir(cot, self.direccion, oc_cliente="OC-1",
                           acciones=[{"partida": p, "accion": accion} for p in cot.venta.partidas.all()])  # fmt: skip


class AltaDeOportunidad(Escenario):
    def test_cotizacion_nueva_crea_su_oportunidad_con_los_datos_de_la_cotizacion(self):
        cot = self.cotizacion(descuento_porcentaje=D("10"))
        o = Oportunidad.objects.get()
        self.assertEqual(o.contacto, self.cliente)
        self.assertEqual(o.responsable, self.vendedor)
        self.assertEqual(FichaOportunidad.objects.get(pk=o.pk).razon_social, self.coe)
        self.assertEqual(o.monto, D("90000.00"))
        self.assertEqual(o.moneda, cot.venta.moneda)
        self.assertEqual(o.documento, cot.venta)
        self.assertTrue(o.etapa.abierta)

    def test_editar_el_borrador_actualiza_el_monto_sin_crear_otra(self):
        cot = self.cotizacion()
        s.guardar_cotizacion(cot, self.direccion, datos={},
                             partidas=[{"producto": self.bomba, "cantidad": 1, "precio_unitario": "70000"}])  # fmt: skip
        self.assertEqual(Oportunidad.objects.get().monto, D("70000.00"))

    def test_una_oportunidad_capturada_a_mano_conserva_su_monto(self):
        cot = self.cotizacion()
        manual = s.crear_oportunidad(self.vendedor, razon_social=self.coe, datos={
            "titulo": "A mano", "contacto": self.cliente, "monto": D("1234"), "etapa": self.etapas["Primera llamada"]})
        s.ligar_cotizacion(manual, self.vendedor, cot)
        s.guardar_cotizacion(cot, self.direccion, datos={},
                             partidas=[{"producto": self.bomba, "cantidad": 1, "precio_unitario": "70000"}])  # fmt: skip
        self.assertEqual(Oportunidad.objects.get().monto, D("1234"))

    def test_nueva_version_no_crea_otra_y_sigue_ligada(self):
        cot = self.enviada()
        nueva = s.nueva_version(cot, self.direccion, confirmar=True)
        o = Oportunidad.objects.get()
        self.assertEqual(o.documento, nueva.venta)
        self.assertEqual(oportunidad_de(nueva), o)

    def test_duplicar_no_crea_otra_y_aceptar_la_copia_gana_la_misma(self):
        cot = self.enviada()
        copia = s.duplicar_cotizacion(cot, self.direccion)
        self.assertEqual(Oportunidad.objects.count(), 1)
        self.assertEqual(Oportunidad.objects.get().documento, cot.venta)
        copia = s.cambiar_estado(copia, self.direccion, E.ENVIADA)
        self.aceptar(copia)
        o = Oportunidad.objects.get()
        self.assertTrue(o.etapa.ganada)
        self.assertEqual(o.documento, copia.venta)

    def test_segunda_cotizacion_aceptada_de_la_misma_oportunidad_es_otra_venta_ganada(self):
        cot = self.enviada()
        copia = s.cambiar_estado(s.duplicar_cotizacion(cot, self.direccion), self.direccion, E.ENVIADA)
        self.aceptar(cot)
        self.aceptar(copia)
        self.assertEqual(Oportunidad.objects.filter(etapa__tipo=TipoEtapa.GANADA).count(), 2)
        cot, copia = Cotizacion.objects.get(pk=cot.pk), Cotizacion.objects.get(pk=copia.pk)
        self.assertEqual({oportunidad_de(cot).documento, oportunidad_de(copia).documento}, {cot.venta, copia.venta})

    def test_copia_con_otro_cliente_tiene_su_propia_oportunidad(self):
        cot = self.cotizacion()
        copia = s.duplicar_cotizacion(cot, self.direccion)
        otro = fabrica.cliente("Minera Tapalpa")
        s.guardar_cotizacion(copia, self.direccion, datos={"cliente": otro}, partidas=s._partidas_de(copia.venta))
        self.assertEqual(Oportunidad.objects.count(), 2)
        self.assertEqual(oportunidad_de(cot).contacto, self.cliente)
        self.assertEqual(oportunidad_de(Cotizacion.objects.get(pk=copia.pk)).contacto, otro)

    def test_cambiar_el_cliente_del_borrador_lleva_su_oportunidad_automatica(self):
        cot = self.cotizacion()
        otro = fabrica.cliente("Minera Tapalpa")
        s.guardar_cotizacion(cot, self.direccion, datos={"cliente": otro}, partidas=s._partidas_de(cot.venta))
        self.assertEqual(Oportunidad.objects.get().contacto, otro)

    def test_sin_etapas_configuradas_la_cotizacion_igual_se_guarda(self):
        from djangom.embudo.models import Etapa

        Etapa.objects.all().delete()
        cot = self.cotizacion()
        self.assertIsNone(oportunidad_de(cot))
        self.assertFalse(Oportunidad.objects.exists())


class Aceptar(Escenario):
    def test_aceptar_marca_ganada(self):
        cot = self.enviada()
        self.aceptar(cot)
        o = Oportunidad.objects.get()
        self.assertTrue(o.etapa.ganada)
        self.assertIsNotNone(o.fecha_cierre)

    def test_aceptar_una_perdida_la_vuelve_ganada(self):
        cot = self.enviada()
        from djangom.embudo import servicios as embudo

        embudo.perder(Oportunidad.objects.get(), self.direccion, MotivoPerdida.objects.get_or_create(nombre="Precio")[0])
        self.aceptar(cot)
        self.assertTrue(Oportunidad.objects.get().etapa.ganada)

    def test_sin_etapa_ganada_aceptar_no_se_bloquea(self):
        cot = self.enviada()
        self.etapas["Ganada"].activa = False
        self.etapas["Ganada"].save()
        self.aceptar(cot)
        self.assertEqual(Cotizacion.objects.get(pk=cot.pk).estado, E.ACEPTADA)
        self.assertTrue(Oportunidad.objects.get().etapa.abierta)


class Ligar(Escenario):
    def manual(self):
        return s.crear_oportunidad(self.vendedor, razon_social=self.coe, datos={
            "titulo": "A mano", "contacto": self.cliente, "monto": D("1000"), "etapa": self.etapas["Primera llamada"]})

    def test_ligar_a_una_manual_absorbe_la_automatica_sin_historia(self):
        cot = self.cotizacion()
        manual = self.manual()
        s.ligar_cotizacion(manual, self.vendedor, cot)
        self.assertEqual(Oportunidad.objects.get(), manual)
        self.assertEqual(oportunidad_de(Cotizacion.objects.get(pk=cot.pk)), manual)

    def test_ligar_no_borra_una_automatica_con_seguimientos(self):
        cot = self.cotizacion()
        s.registrar_seguimiento(oportunidad_de(cot), self.vendedor, tipo="llamada", descripcion="Hablamos")
        with self.assertRaisesMessage(ValidationError, "ya está en la oportunidad"):
            s.ligar_cotizacion(self.manual(), self.vendedor, cot)
        self.assertEqual(Oportunidad.objects.count(), 2)

    def test_desligar_suelta_la_cotizacion(self):
        cot = self.cotizacion()
        o = oportunidad_de(cot)
        s.ligar_cotizacion(o, self.vendedor, None)
        self.assertIsNone(oportunidad_de(Cotizacion.objects.get(pk=cot.pk)))

    def test_desde_la_oportunidad_elegida_no_crea_otra(self):
        manual = self.manual()
        cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, oportunidad=manual.pk,
                                   datos={"cliente": self.cliente},
                                   partidas=[{"producto": self.bomba, "cantidad": 1}])  # fmt: skip
        self.assertEqual(Oportunidad.objects.get(), manual)
        self.assertEqual(Oportunidad.objects.get().documento, cot.venta)

    def test_oportunidad_elegida_de_otro_cliente_no_se_liga(self):
        manual = self.manual()
        otro = fabrica.cliente("Minera Tapalpa")
        cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, oportunidad=manual.pk,
                                   datos={"cliente": otro}, partidas=[{"producto": self.bomba, "cantidad": 1}])  # fmt: skip
        self.assertNotEqual(cot.oportunidad, manual)
        self.assertEqual(cot.oportunidad.contacto, otro)


class Pantallas(Escenario):
    def test_aparece_en_crm_y_ganadas(self):
        self.client.force_login(self.vendedor)
        cot = self.enviada()
        lista = reverse("comercial:crm")
        self.assertContains(self.client.get(lista), f"Cotización {cot.folio}")
        self.aceptar(cot)
        self.assertNotContains(self.client.get(lista), f"Cotización {cot.folio}")
        self.assertContains(self.client.get(lista, {"estado": "ganada"}), f"Cotización {cot.folio}")

    def test_forecast_por_marca_de_la_cotizacion(self):
        self.client.force_login(self.direccion)
        self.enviada()
        r = self.client.get(reverse("comercial:forecast"))
        self.assertContains(r, "Goulds")
        self.assertNotContains(r, "Sin marca")

    def test_marca_de_los_componentes_en_una_partida_libre(self):
        cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo armado", "cantidad": 1, "precio_unitario": "9000",
                                              "tipo": "equipo", "componentes": [
                                                  {"descripcion": "Base", "cantidad": 1},
                                                  {"descripcion": "Bomba", "cantidad": 1, "marca": "Durco"}]}])  # fmt: skip
        partida = cot.venta.partidas.get()
        self.assertEqual(PartidaCotizacion.objects.get(partida=partida).marca, "Durco")
        s.guardar_componentes(cot, self.direccion, partida, [{"descripcion": "Bomba", "cantidad": 1, "marca": "KSB"}])
        self.assertEqual(PartidaCotizacion.objects.get(partida=partida).marca, "KSB")

    def test_resumen_del_forecast_evalua_la_marca(self):
        self.enviada()
        from comercial import crm

        ops = list(Oportunidad.objects.select_related("etapa", "ficha"))
        ligadas = crm.ligadas(ops)
        r = forecast.resumen(ops, D("5000"), marcas=forecast.marcas_mxn(ligadas, crm.importes(ligadas.values())))
        self.assertEqual(r.entran[0].motivo_forecast.marca, "Goulds")

    def test_editor_con_oportunidad_no_crea_otra(self):
        manual = s.crear_oportunidad(self.vendedor, razon_social=self.coe, datos={
            "titulo": "A mano", "contacto": self.cliente, "monto": D("1000"), "etapa": self.etapas["Primera llamada"]})
        self.client.force_login(self.direccion)
        r = self.client.post(reverse("comercial:cotizacion_nueva"), {
            "razon_social": self.coe.pk, "cliente": self.cliente.pk, "vendedor": self.vendedor.pk, "moneda": "MXN",
            "oportunidad": manual.pk, "vigencia_dias": "7", "lugar_entrega": "LAB", "aplica_iva": "on", "tasa_iva": "16",
            "fecha": "2026-11-05", "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0",
            "partidas-0-producto": self.bomba.pk, "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "1000",
            "partidas-0-ORDER": "1"})  # fmt: skip
        self.assertEqual(r.status_code, 302, getattr(r, "content", b"")[:0])
        self.assertEqual(Oportunidad.objects.get(), manual)
        self.assertEqual(oportunidad_de(Cotizacion.objects.get()), manual)


class ComandoLigar(Escenario):
    def correr(self, *args):
        salida = StringIO()
        call_command("ligar_cotizaciones", *args, stdout=salida)
        return salida.getvalue()

    def sueltas(self):
        """Cotizaciones de antes de esta función: sin oportunidad, y con partidas sin marca."""
        borrador = self.cotizacion()
        enviada = self.enviada()
        aceptada = self.enviada()
        self.aceptar(aceptada)
        cancelada = s.cambiar_estado(self.cotizacion(), self.direccion, E.CANCELADA, motivo="No va")
        reemplazada = self.enviada()
        vigente = s.nueva_version(reemplazada, self.direccion, confirmar=True)
        Oportunidad.objects.all().delete()
        PartidaCotizacion.objects.update(marca="")
        return borrador, enviada, aceptada, cancelada, vigente

    def test_liga_una_vez_y_es_idempotente(self):
        borrador, enviada, aceptada, cancelada, vigente = self.sueltas()
        self.assertIn("simulación", self.correr("--simular"))
        self.assertFalse(Oportunidad.objects.exists())
        self.correr()
        self.assertEqual(Oportunidad.objects.count(), 4)
        o = oportunidad_de(Cotizacion.objects.get(pk=aceptada.pk))
        self.assertTrue(o.etapa.ganada)
        self.assertEqual(o.fecha_cierre, Cotizacion.objects.get(pk=aceptada.pk).convertida_en.date())
        self.assertEqual(o.responsable, self.vendedor)
        self.assertIsNone(oportunidad_de(Cotizacion.objects.get(pk=cancelada.pk)))
        self.assertEqual(oportunidad_de(Cotizacion.objects.get(pk=vigente.pk)).documento, vigente.venta)
        self.assertEqual(PartidaCotizacion.objects.filter(partida__venta=borrador.venta).first().marca, "Goulds")
        self.correr()
        self.assertEqual(Oportunidad.objects.count(), 4)

    def test_respeta_la_oportunidad_ya_ligada_a_mano_y_la_gana(self):
        cot = self.enviada()
        self.aceptar(cot)
        Oportunidad.objects.all().delete()
        Cotizacion.objects.update(oportunidad=None)
        manual = s.crear_oportunidad(self.vendedor, razon_social=self.coe, datos={
            "titulo": "A mano", "contacto": self.cliente, "monto": D("1000"), "etapa": self.etapas["Primera llamada"]})
        s.ligar_cotizacion(manual, self.vendedor, Cotizacion.objects.get(pk=cot.pk))
        Cotizacion.objects.update(oportunidad=None)
        self.correr()
        o = Oportunidad.objects.get()
        self.assertEqual(o, manual)
        self.assertTrue(o.etapa.ganada)
        self.assertEqual(o.monto, D("1000"))

    def test_cotizaciones_sin_vendedor_no_truenan_y_quedan_sin_responsable(self):
        self.sueltas()
        Venta.objects.update(vendedor=None)
        self.correr()
        self.assertTrue(Oportunidad.objects.exists())
        self.assertFalse(Oportunidad.objects.exclude(responsable=None).exists())


class ComponenteRequiereCompra(Escenario):
    def setUp(self):
        super().setUp()
        self.cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente}, partidas=[
            {"producto": self.bomba, "cantidad": 3, "precio_unitario": "1000"},
            {"descripcion": "Equipo armado", "cantidad": 2, "precio_unitario": "9000", "tipo": "equipo", "componentes": [
                {"descripcion": "Bomba Durco (no inventariada)", "cantidad": 1, "requiere_compra": True},
                {"descripcion": "Base de acero", "cantidad": 1},
            ]},
        ])  # fmt: skip
        self.cot = s.cambiar_estado(self.cot, self.direccion, E.ENVIADA)
        catalogo, armado = self.cot.venta.partidas.order_by("orden")
        self.resultado = s.convertir(self.cot, self.direccion, oc_cliente="OC-1", acciones=[
            {"partida": catalogo, "accion": "compra"}, {"partida": armado, "accion": "ot"}])  # fmt: skip
        self.ot = self.resultado["ordenes_trabajo"][0]

    def material(self, descripcion):
        return MaterialOT.objects.get(orden_trabajo=self.ot, descripcion=descripcion)

    def test_genera_solicitud_junto_con_la_de_catalogo(self):
        self.assertEqual(SolicitudCompra.objects.count(), 2)
        self.assertEqual(len(self.resultado["solicitudes_compra"]), 2)
        partida = PartidaSolicitud.objects.get(material_ot__descripcion="Bomba Durco (no inventariada)")
        self.assertIsNone(partida.producto)
        self.assertEqual(partida.cantidad, D("2"))
        self.assertEqual(partida.solicitud.cotizacion, self.cot)
        self.assertEqual(partida.solicitud.orden_trabajo, self.ot)
        self.assertEqual(self.material("Bomba Durco (no inventariada)").estado, EstadoMaterial.REQUIERE_COMPRA)
        self.assertEqual(self.material("Base de acero").estado, EstadoMaterial.PENDIENTE)

    def test_pedir_despues_no_duplica(self):
        operacion.solicitar_compra_ot(self.ot, self.direccion)
        self.assertEqual(PartidaSolicitud.objects.filter(material_ot__descripcion__startswith="Bomba Durco").count(), 1)
        self.assertEqual(PartidaSolicitud.objects.filter(material_ot__descripcion="Base de acero").count(), 1)
        with self.assertRaisesMessage(ValidationError, "No hay material faltante"):
            operacion.solicitar_compra_ot(self.ot, self.direccion)

    def test_nueva_version_cancela_sin_tropezar(self):
        s.nueva_version(Cotizacion.objects.get(pk=self.cot.pk), self.direccion, confirmar=True)
        self.assertFalse(SolicitudCompra.objects.exclude(estado="cancelada").exists())

    def test_componente_de_catalogo_con_existencia_no_se_pide(self):
        sello = fabrica.producto("00-2040-11", existencia=5)
        cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente}, partidas=[
            {"descripcion": "Otro equipo", "cantidad": 1, "precio_unitario": "9000", "tipo": "equipo", "componentes": [
                {"producto": sello, "descripcion": "Sello", "cantidad": 2, "requiere_compra": True}]}])  # fmt: skip
        cot = s.cambiar_estado(cot, self.direccion, E.ENVIADA)
        resultado = s.convertir(cot, self.direccion, oc_cliente="OC-2",
                                acciones=[{"partida": cot.venta.partidas.get(), "accion": "ot"}])  # fmt: skip
        self.assertEqual(resultado["solicitudes_compra"], [])


class DesligarConSuFamilia(Escenario):
    def manual(self):
        return s.crear_oportunidad(self.vendedor, razon_social=self.coe, datos={
            "titulo": "A mano", "contacto": self.cliente, "monto": D("1000"), "etapa": self.etapas["Primera llamada"]})

    def familia(self):
        cot = self.enviada()
        version = s.nueva_version(cot, self.direccion, confirmar=True)
        copia = s.duplicar_cotizacion(version, self.direccion)
        o = oportunidad_de(Cotizacion.objects.get(pk=version.pk))
        self.assertEqual(Cotizacion.objects.filter(oportunidad=o).count(), 3)
        return o, Cotizacion.objects.get(pk=copia.pk)

    def test_desligar_no_deja_versiones_ni_copias_apuntando(self):
        o, _ = self.familia()
        s.ligar_cotizacion(o, self.vendedor, None)
        self.assertFalse(Cotizacion.objects.filter(oportunidad=o).exists())

    def test_la_copia_de_lo_desligado_se_puede_ligar_a_otra(self):
        o, copia = self.familia()
        FichaOportunidad.objects.filter(pk=o.pk).update(proxima_accion="Llamar")
        s.ligar_cotizacion(o, self.vendedor, None)
        otra = self.manual()
        s.ligar_cotizacion(otra, self.vendedor, Cotizacion.objects.get(pk=copia.pk))
        self.assertEqual(oportunidad_de(Cotizacion.objects.get(pk=copia.pk)), otra)


class CambiarClienteDeLoAutomatico(Escenario):
    def cambiar_cliente(self, cot):
        otro = fabrica.cliente("Minera Tapalpa")
        s.guardar_cotizacion(cot, self.direccion, datos={"cliente": otro}, partidas=s._partidas_de(cot.venta))
        return otro, oportunidad_de(Cotizacion.objects.get(pk=cot.pk))

    def test_oportunidad_cerrada_no_queda_con_otro_cliente(self):
        cot = self.cotizacion()
        cerrada = oportunidad_de(cot)
        embudo.perder(cerrada, self.direccion, MotivoPerdida.objects.get_or_create(nombre="Precio")[0])
        otro, actual = self.cambiar_cliente(Cotizacion.objects.get(pk=cot.pk))
        self.assertNotEqual(actual.pk, cerrada.pk)
        self.assertEqual(actual.contacto, otro)
        cerrada.refresh_from_db()
        self.assertEqual(cerrada.contacto, self.cliente)

    def test_oportunidad_que_ya_no_la_muestra_no_queda_con_otro_cliente(self):
        cot = self.cotizacion()
        anterior = oportunidad_de(cot)
        embudo.enlazar_documento(anterior, self.direccion, None)
        otro, actual = self.cambiar_cliente(Cotizacion.objects.get(pk=cot.pk))
        self.assertNotEqual(actual.pk, anterior.pk)
        self.assertEqual(actual.contacto, otro)
