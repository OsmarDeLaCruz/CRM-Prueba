"""Regresión de las pruebas del 5 de noviembre en compras: generar solo desde autorizadas, descuento fijo del proveedor,
costo real al recibir, entrega por partida, folio con prefijo de empresa y partida libre sin costo."""

from datetime import date
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from djangom.compras import servicios as compras
from djangom.compras.models import OrdenCompra, PartidaRecepcion
from djangom.inventario.models import Existencia

from abasto import servicios as s
from abasto.models import Autorizador, EstadoSolicitud, FichaOrdenCompra, FichaPartidaCompra, FichaProveedor
from almacen.models import FichaProducto
from almacen.servicios import almacen_de
from nucleo.tests import fabrica
from nucleo.tests.base import Base

S = EstadoSolicitud


class Comun(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.jefe = self.usuario("direccion", "jefe@prueba.mx")
        Autorizador.objects.create(usuario=self.jefe)
        self.proveedor = fabrica.proveedor()
        self.motor = fabrica.producto("00-5010-20", costo="3000")
        fabrica.almacen()
        self.client.force_login(self.compras)

    def solicitud(self, *, razon=None, partidas=None, autorizada=True):
        sol = s.crear_solicitud(self.compras, razon_social=razon or self.coe,
                                partidas=partidas or [{"producto": self.motor, "cantidad": 2}])  # fmt: skip
        return s.cambiar_estado_solicitud(sol, self.jefe, S.AUTORIZADA) if autorizada else sol

    def orden(self, sol=None, razon=None):
        return s.oc_desde_solicitudes(self.compras, razon_social=razon or self.coe, proveedor=self.proveedor,
                                      solicitudes=[sol or self.solicitud(razon=razon)])  # fmt: skip

    def enviada(self, sol=None):
        orden = self.orden(sol)
        s.autorizar_oc(orden, self.jefe)
        return s.enviar_oc(orden, self.compras)

    def captura(self, **extra):
        return {"razon_social": self.coe.pk, "proveedor": self.proveedor.pk, "fecha": "2026-10-20",
                "condicion": "contado", "moneda": "MXN", "tipo_cambio": "1", "partidas-TOTAL_FORMS": "1",
                "partidas-INITIAL_FORMS": "0", "partidas-0-buscar": self.motor.codigo, "partidas-0-cantidad": "1",
                "partidas-0-precio_unitario": "100", "partidas-0-ORDER": "1", **extra}  # fmt: skip

    def descuento_fijo(self, porcentaje="5"):
        FichaProveedor.objects.update_or_create(contacto=self.proveedor, defaults={"descuento_fijo": D(porcentaje)})


class GenerarSoloAutorizadas(Comun):
    def test_la_pantalla_solo_lista_autorizadas(self):
        pendiente = self.solicitud(autorizada=False)
        cotizando = s.cambiar_estado_solicitud(self.solicitud(autorizada=False), self.jefe, S.EN_COTIZACION)
        autorizada = self.solicitud()
        filas = self.client.get(reverse("compras:generar_oc")).context["filas"]
        self.assertEqual([f["s"].pk for f in filas], [autorizada.pk])
        self.assertNotIn(pendiente.pk, [f["s"].pk for f in filas])
        self.assertNotIn(cotizando.pk, [f["s"].pk for f in filas])

    def test_el_servidor_rechaza_una_no_autorizada(self):
        pendiente = self.solicitud(autorizada=False)
        with self.assertRaises(ValidationError):
            s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor,
                                   solicitudes=[pendiente])  # fmt: skip
        respuesta = self.client.post(reverse("compras:generar_oc"),
                                     {"solicitudes": [pendiente.pk], "proveedor": self.proveedor.pk})  # fmt: skip
        self.assertEqual(respuesta.status_code, 422)
        self.assertFalse(OrdenCompra.objects.exists())
        pendiente.refresh_from_db()
        self.assertEqual(pendiente.estado, S.PENDIENTE)

    def test_una_pendiente_entre_las_marcadas_no_se_salta_en_silencio(self):
        pendiente, autorizada = self.solicitud(autorizada=False), self.solicitud()
        respuesta = self.client.post(reverse("compras:generar_oc"), {
            "solicitudes": [pendiente.pk, autorizada.pk], "proveedor": self.proveedor.pk})  # fmt: skip
        self.assertEqual(respuesta.status_code, 422)
        self.assertContains(respuesta, pendiente.folio, status_code=422)
        self.assertFalse(OrdenCompra.objects.exists())

    def test_el_estado_viejo_en_memoria_no_cuela(self):
        sol = self.solicitud()
        vieja = type(sol).objects.get(pk=sol.pk)
        self.orden(sol)
        with self.assertRaises(ValidationError):
            s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor, solicitudes=[vieja])

    def test_no_salta_de_pendiente_a_en_compra(self):
        sol = self.solicitud(autorizada=False)
        self.assertFalse(sol.puede_pasar_a(S.EN_COMPRA))
        with self.assertRaises(ValidationError):
            s.cambiar_estado_solicitud(sol, self.jefe, S.EN_COMPRA)

    def test_una_pendiente_se_sigue_pudiendo_autorizar_y_generar(self):
        sol = self.solicitud(autorizada=False)
        self.client.post(reverse("compras:solicitud_estado", args=[sol.pk]), {"destino": "autorizada"})
        sol.refresh_from_db()
        self.assertEqual(sol.estado, S.AUTORIZADA)
        respuesta = self.client.post(reverse("compras:generar_oc"),
                                     {"solicitudes": [sol.pk], "proveedor": self.proveedor.pk})  # fmt: skip
        self.assertEqual(respuesta.status_code, 302)
        sol.refresh_from_db()
        self.assertEqual(sol.estado, S.EN_COMPRA)

    def test_la_orden_cancelada_regresa_la_solicitud_a_generar(self):
        sol = self.solicitud()
        s.cancelar_oc(self.orden(sol), self.compras, "Equivocada")
        filas = self.client.get(reverse("compras:generar_oc")).context["filas"]
        self.assertEqual([f["s"].pk for f in filas], [sol.pk])


class DescuentoFijo(Comun):
    def test_generar_desde_solicitud_lo_aplica(self):
        self.descuento_fijo()
        orden = self.orden()
        self.assertEqual(orden.partidas.get().descuento_porcentaje, D("5"))
        self.assertEqual(orden.descuento, D("300.00"))

    def test_captura_sin_descuento_escrito_toma_el_del_proveedor(self):
        self.descuento_fijo()
        self.client.post(reverse("compras:orden_nueva"), self.captura())
        self.assertEqual(OrdenCompra.objects.get().partidas.get().descuento_porcentaje, D("5"))

    def test_a_mano_manda_el_de_la_captura(self):
        self.descuento_fijo()
        self.client.post(reverse("compras:orden_nueva"), self.captura(**{"partidas-0-descuento_porcentaje": "3"}))
        self.assertEqual(OrdenCompra.objects.get().partidas.get().descuento_porcentaje, D("3"))

    def test_un_cero_a_mano_quita_el_descuento(self):
        self.descuento_fijo()
        self.client.post(reverse("compras:orden_nueva"), self.captura(**{"partidas-0-descuento_porcentaje": "0"}))
        self.assertEqual(OrdenCompra.objects.get().partidas.get().descuento_porcentaje, D("0"))

    def test_la_vista_previa_coincide_con_lo_que_se_guarda(self):
        self.descuento_fijo("10")
        respuesta = self.client.post(reverse("compras:orden_calcular"), self.captura())
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("-$10.00", respuesta.json()["totales"].replace("−", "-"))

    def test_la_edicion_no_lo_vuelve_a_imponer(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura())
        orden = OrdenCompra.objects.get()
        self.descuento_fijo()
        partida = orden.partidas.get()
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), self.captura(**{
            "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk, "partidas-0-producto": self.motor.pk}))  # fmt: skip
        self.assertEqual(orden.partidas.get().descuento_porcentaje, D("0"))

    def test_la_pantalla_lleva_los_descuentos_para_precargarlos(self):
        self.descuento_fijo("7.5")
        respuesta = self.client.get(reverse("compras:orden_nueva"))
        self.assertEqual(respuesta.context["descuentos"], {str(self.proveedor.pk): "7.5"})
        self.assertContains(respuesta, 'id="oc-descuentos"')
        self.assertContains(respuesta, "abasto/orden_captura")

    def test_editar_no_lleva_aviso_ni_precarga(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura())
        self.descuento_fijo("7.5")
        respuesta = self.client.get(reverse("compras:orden_editar", args=[OrdenCompra.objects.get().pk]))
        self.assertNotContains(respuesta, 'id="oc-descuentos"')
        self.assertNotContains(respuesta, "data-oc-aviso-descuento")

    def test_el_costo_de_inventario_sale_neto_del_descuento(self):
        self.descuento_fijo("10")
        orden = self.enviada()
        partida = orden.partidas.get()
        recepcion = s.recibir_oc(orden, self.compras, {partida.pk: D("2")})
        self.assertEqual(recepcion.partidas.get().costo_unitario, D("2700.0000"))


class CostoAlRecibir(Comun):
    def recibir(self, orden, **costos):
        partida = orden.partidas.get()
        return s.recibir_oc(orden, self.compras, {partida.pk: D("2")}, factura="A-1234",
                            costos={partida.pk: D(costos["costo"])})  # fmt: skip

    def test_el_costo_de_la_factura_alimenta_inventario_y_costeo(self):
        pieza = fabrica.producto("00-1", costo="100", existencia=2)
        sol = self.solicitud(partidas=[{"producto": pieza, "cantidad": 2}])
        orden = self.enviada(sol)
        partida = orden.partidas.get()
        total = orden.total
        recepcion = self.recibir(orden, costo="200")
        self.assertEqual(recepcion.partidas.get().costo_unitario, D("200.0000"))
        existencia = Existencia.objects.get(producto=pieza, almacen=almacen_de(self.coe))
        self.assertEqual(existencia.costo_promedio, D("150.0000"))
        pieza.refresh_from_db()
        self.assertEqual(pieza.costo, D("200.0000"))
        self.assertEqual(FichaProducto.objects.get(producto=pieza).costo_ultimo, D("200.0000"))
        # La orden que se le mandó al proveedor sigue con lo pactado; lo real queda en la recepción.
        partida.refresh_from_db()
        orden.refresh_from_db()
        self.assertEqual((partida.costo_unitario, orden.total), (D("100.0000"), total))

    def test_queda_en_el_historial(self):
        from djangom.auditoria import historial

        orden = self.enviada()
        self.recibir(orden, costo="3300")
        notas = " ".join(r.nota for r in historial(orden))
        self.assertIn("3,000", notas)
        self.assertIn("3,300", notas)
        self.assertIn("A-1234", notas)

    def test_respeta_descuento_y_tipo_de_cambio(self):
        self.descuento_fijo("10")
        orden = self.orden()
        OrdenCompra.objects.filter(pk=orden.pk).update(moneda="USD", tipo_cambio=D("20"))
        orden.refresh_from_db()
        s.autorizar_oc(orden, self.jefe)
        s.enviar_oc(orden, self.compras)
        recepcion = self.recibir(orden, costo="50")
        self.assertEqual(recepcion.partidas.get().costo_unitario, D("900.0000"))

    def test_sin_correccion_entra_al_costo_de_la_orden_y_no_anota_nada(self):
        from djangom.auditoria import historial

        orden = self.enviada()
        recepcion = self.recibir(orden, costo="3000")
        self.assertEqual(recepcion.partidas.get().costo_unitario, D("3000.0000"))
        self.assertFalse(historial(orden).filter(nota__contains="pasó de").exists())

    def test_una_recepcion_parcial_no_cambia_el_costo_de_la_siguiente(self):
        orden = self.enviada()
        partida = orden.partidas.get()
        s.recibir_oc(orden, self.compras, {partida.pk: D("1")}, costos={partida.pk: D("3300")})
        segunda = s.recibir_oc(orden, self.compras, {partida.pk: D("1")})
        self.assertEqual(segunda.partidas.get().costo_unitario, D("3000.0000"))
        self.assertEqual(
            sorted(PartidaRecepcion.objects.filter(partida=partida).values_list("costo_unitario", flat=True)),
            [D("3000.0000"), D("3300.0000")],
        )

    def test_un_costo_en_cero_o_negativo_no_pasa(self):
        orden = self.enviada()
        partida = orden.partidas.get()
        for costo in ("0", "-1"):
            with self.assertRaises(ValidationError) as error:
                s.recibir_oc(orden, self.compras, {partida.pk: D("2")}, costos={partida.pk: D(costo)})
            self.assertIn(f"costo_{partida.pk}", error.exception.message_dict)
        self.assertFalse(orden.recepciones.exists())
        partida.refresh_from_db()
        self.assertEqual(partida.costo_unitario, D("3000.0000"))

    def test_la_pantalla_captura_el_costo(self):
        orden = self.enviada()
        partida = orden.partidas.get()
        url = reverse("compras:orden_recibir", args=[orden.pk])
        self.assertContains(self.client.get(url), f'name="costo_{partida.pk}"')
        datos = {"fecha": str(timezone.localdate()), "medio": "paqueteria", f"cantidad_{partida.pk}": "2",
                 f"costo_{partida.pk}": "3300"}  # fmt: skip
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(orden.recepciones.get().partidas.get().costo_unitario, D("3300.0000"))

    def test_la_pantalla_marca_el_error_en_el_renglon(self):
        orden = self.enviada()
        partida = orden.partidas.get()
        url = reverse("compras:orden_recibir", args=[orden.pk])
        respuesta = self.client.post(url, {"fecha": str(timezone.localdate()), "medio": "paqueteria",
                                           f"cantidad_{partida.pk}": "2", f"costo_{partida.pk}": "0"})  # fmt: skip
        self.assertContains(respuesta, "mayor que cero", status_code=422)
        self.assertFalse(orden.recepciones.exists())


class EntregaPorPartida(Comun):
    def test_se_captura_edita_y_se_ve(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura(**{"partidas-0-tiempo_entrega": "4 semanas"}))
        orden = OrdenCompra.objects.get()
        partida = orden.partidas.get()
        self.assertEqual(FichaPartidaCompra.objects.get(partida=partida).tiempo_entrega, "4 semanas")
        editar = reverse("compras:orden_editar", args=[orden.pk])
        self.assertContains(self.client.get(editar), 'value="4 semanas"')
        self.assertContains(self.client.get(reverse("compras:orden_detalle", args=[orden.pk])), "4 semanas")
        pdf = self.client.get(reverse("compras:orden_pdf", args=[orden.pk]), {"html": 1})
        self.assertContains(pdf, "Entrega: 4 semanas")
        self.client.post(editar, self.captura(**{
            "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk, "partidas-0-producto": self.motor.pk,
            "partidas-0-tiempo_entrega": "Inmediato"}))  # fmt: skip
        self.assertEqual(FichaPartidaCompra.objects.get(partida=partida).tiempo_entrega, "Inmediato")

    def test_es_opcional_y_convive_con_el_general(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura(tiempo_entrega="6 semanas"))
        orden = OrdenCompra.objects.get()
        self.assertEqual(orden.coebsa.tiempo_entrega, "6 semanas")
        self.assertFalse(FichaPartidaCompra.objects.filter(partida__orden=orden).exists())
        self.assertNotContains(self.client.get(reverse("compras:orden_detalle", args=[orden.pk])), "Entrega:")

    def test_dos_partidas_con_tiempos_distintos_y_cambio_de_orden(self):
        otra = fabrica.producto("00-2", costo="50")
        self.client.post(reverse("compras:orden_nueva"), self.captura(**{
            "partidas-TOTAL_FORMS": "2", "partidas-0-ORDER": "2", "partidas-0-tiempo_entrega": "Segunda",
            "partidas-1-buscar": otra.codigo, "partidas-1-cantidad": "1", "partidas-1-precio_unitario": "10",
            "partidas-1-ORDER": "1", "partidas-1-tiempo_entrega": "Primera"}))  # fmt: skip
        fichas = {f.partida.producto_id: f.tiempo_entrega for f in FichaPartidaCompra.objects.select_related("partida")}
        self.assertEqual(fichas, {self.motor.pk: "Segunda", otra.pk: "Primera"})


class FolioConPrefijo(Comun):
    def test_generada_lleva_el_prefijo_de_su_empresa(self):
        anio = date.today().year
        self.assertEqual(self.orden().folio, f"COE-OC-{anio % 100:02d}-0001")
        self.assertEqual(self.orden().folio, f"COE-OC-{anio % 100:02d}-0002")
        libre = [{"producto": self.motor, "cantidad": 1}]
        cdm = self.orden(self.solicitud(razon=self.cdm, partidas=libre), razon=self.cdm)
        self.assertEqual(cdm.folio, f"CDM-OC-{anio % 100:02d}-0001")

    def test_capturada_toma_el_anio_de_la_orden(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura())
        self.assertEqual(OrdenCompra.objects.get().folio, "COE-OC-26-0001")

    def test_el_historial_dice_el_folio_verdadero(self):
        from djangom.auditoria import Evento, historial

        orden = self.orden()
        self.assertEqual(historial(orden).get(evento=Evento.CREADO).nota, f"Orden de compra {orden.folio}.")

    def test_la_orden_ya_emitida_conserva_su_folio(self):
        vieja = compras.guardar_borrador(None, self.compras, {"proveedor": self.proveedor, "comprador": self.compras},
                                         [compras.DatosPartida(producto=self.motor, cantidad=D("1"))])  # fmt: skip
        FichaOrdenCompra.objects.create(orden=vieja, razon_social=self.coe)
        self.assertTrue(vieja.folio.startswith("OC-"))
        partida = vieja.partidas.get()
        s.guardar_oc(vieja, self.compras, {"proveedor": self.proveedor},
                     [compras.DatosPartida(id=partida.pk, producto=self.motor, cantidad=D("3"))], {})  # fmt: skip
        vieja.refresh_from_db()
        self.assertTrue(vieja.folio.startswith("OC-"))

    def test_el_reenvio_del_formulario_no_cambia_el_folio(self):
        token = "7b1e2a44-59a9-4bb8-a7d3-0a9e2f6b1c11"
        self.client.post(reverse("compras:orden_nueva"), self.captura(token=token))
        folio = OrdenCompra.objects.get().folio
        self.client.post(reverse("compras:orden_nueva"), self.captura(token=token))
        self.assertEqual(OrdenCompra.objects.get().folio, folio)


class PartidaLibreSinCosto(Comun):
    LIBRE = [{"descripcion": "Sello mecánico especial", "cantidad": 1}]

    def test_generar_avisa(self):
        sol = self.solicitud(partidas=self.LIBRE)
        respuesta = self.client.post(reverse("compras:generar_oc"), {"solicitudes": [sol.pk],
                                     "proveedor": self.proveedor.pk}, follow=True)  # fmt: skip
        self.assertContains(respuesta, "sin costo")
        self.assertContains(respuesta, "Sello mecánico especial")

    def test_la_captura_avisa(self):
        orden = self.orden(self.solicitud(partidas=self.LIBRE))
        self.assertContains(self.client.get(reverse("compras:orden_editar", args=[orden.pk])), "sin costo")

    def test_no_se_firma_ni_se_envia_sin_costo(self):
        orden = self.orden(self.solicitud(partidas=self.LIBRE))
        for firmante in (self.compras, self.jefe):
            with self.assertRaises(ValidationError) as error:
                s.autorizar_oc(orden, firmante)
            self.assertIn("Sello mecánico especial", error.exception.messages[0])
        ficha = orden.coebsa
        self.assertIsNone(FichaOrdenCompra.objects.get(pk=ficha.pk).primera_firma_id)
        FichaOrdenCompra.objects.filter(pk=orden.pk).update(autorizada_en="2026-11-05T12:00:00Z")
        with self.assertRaises(ValidationError):
            s.enviar_oc(orden, self.compras)

    def test_el_boton_de_firma_tambien_rechaza(self):
        orden = self.orden(self.solicitud(partidas=self.LIBRE))
        self.client.force_login(self.jefe)
        self.client.post(reverse("compras:orden_autorizar", args=[orden.pk]))
        self.assertFalse(FichaOrdenCompra.objects.get(pk=orden.pk).autorizada)

    def test_con_costo_ya_se_firma_y_deja_de_avisar(self):
        orden = self.orden(self.solicitud(partidas=self.LIBRE))
        partida = orden.partidas.get()
        s.guardar_oc(orden, self.compras, {"proveedor": self.proveedor}, [compras.DatosPartida(
            id=partida.pk, descripcion=partida.descripcion, cantidad=D("1"), costo_unitario=D("850"))], {})  # fmt: skip
        self.assertTrue(s.autorizar_oc(orden, self.jefe).autorizada)
        self.assertNotContains(self.client.get(reverse("compras:orden_detalle", args=[orden.pk])), "sin costo")

    def _de_catalogo_sin_costo(self):
        pieza = fabrica.producto("00-5010-21", costo="0")
        return self.orden(self.solicitud(partidas=[{"producto": pieza, "cantidad": 1}]))

    def test_una_de_catalogo_en_cero_tampoco_se_firma_ni_se_envia(self):
        orden = self._de_catalogo_sin_costo()
        with self.assertRaises(ValidationError):
            s.autorizar_oc(orden, self.jefe)
        self.assertFalse(FichaOrdenCompra.objects.get(pk=orden.pk).autorizada)
        FichaOrdenCompra.objects.filter(pk=orden.pk).update(autorizada_en="2026-11-05T12:00:00Z")
        with self.assertRaises(ValidationError):
            s.enviar_oc(orden, self.compras)

    def test_una_de_catalogo_en_cero_avisa_en_captura_y_ficha(self):
        orden = self._de_catalogo_sin_costo()
        for ruta in ("compras:orden_editar", "compras:orden_detalle"):
            self.assertContains(self.client.get(reverse(ruta, args=[orden.pk])), "Partidas sin costo")


class EditarOrdenFirmada(Comun):
    def firmada(self):
        self.client.post(reverse("compras:orden_nueva"), self.captura())
        orden = OrdenCompra.objects.get()
        s.autorizar_oc(orden, self.jefe)
        return orden, self.captura(**{"partidas-INITIAL_FORMS": "1", "partidas-0-id": orden.partidas.get().pk})

    def firmas(self, orden):
        ficha = FichaOrdenCompra.objects.get(pk=orden.pk)
        return ficha.primera_firma_id or ficha.autorizada_en

    def test_guardar_sin_cambios_conserva_las_firmas(self):
        orden, datos = self.firmada()
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), datos)
        self.assertTrue(self.firmas(orden))

    def test_cambiar_solo_la_moneda_borra_las_firmas(self):
        orden, datos = self.firmada()
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), {**datos, "moneda": "USD", "tipo_cambio": "18"})
        self.assertEqual(OrdenCompra.objects.get(pk=orden.pk).moneda, "USD")
        self.assertFalse(self.firmas(orden))

    def test_cambiar_solo_el_proveedor_borra_las_firmas(self):
        orden, datos = self.firmada()
        otro = fabrica.proveedor("Otro proveedor")
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), {**datos, "proveedor": otro.pk})
        self.assertEqual(OrdenCompra.objects.get(pk=orden.pk).proveedor, otro)
        self.assertFalse(self.firmas(orden))


class ComprasDelProductoPorEmpresa(Comun):
    def test_la_pestana_compras_solo_trae_las_ordenes_de_las_empresas_de_la_cuenta(self):
        from nucleo.models import FichaUsuario

        propia = self.enviada()
        ajena = self.orden(self.solicitud(razon=self.cdm), razon=self.cdm)
        s.autorizar_oc(ajena, self.jefe)
        s.enviar_oc(ajena, self.compras)
        ficha, _ = FichaUsuario.objects.get_or_create(usuario=self.compras)
        ficha.razones.set([self.coe])
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.motor.pk]), {"pestana": "compras"})
        self.assertContains(r, propia.folio)
        self.assertNotContains(r, ajena.folio)


class FolioCortoDeLasOrdenesDeCompra(Comun):
    """Tarea 23 del 30 de noviembre: COE-OC-26-0001, con el año en dos dígitos; solo las órdenes de compra."""

    def test_la_orden_lleva_el_anio_de_dos_digitos(self):
        anio = date.today().year % 100
        self.assertRegex(self.orden().folio, rf"^COE-OC-{anio:02d}-\d{{4}}$")

    def test_los_demas_documentos_conservan_el_anio_de_cuatro(self):
        from nucleo.folios import folio

        anio = date.today().year
        self.assertEqual(folio(self.coe, "orden_trabajo"), f"COE-OT-{anio}-0001")
        self.assertEqual(folio(self.coe, "remision"), f"COE-REM-{anio}-0001")

    def test_la_serie_que_ya_existia_pasa_al_formato_corto_y_sigue_la_cuenta(self):
        import importlib

        from django.apps import apps as apps_reales
        from django.db import connection
        from djangom.folios.models import Serie

        anio = date.today().year
        self.orden()  # crea la serie con el formato nuevo
        Serie.objects.filter(clave__startswith="orden_compra-").update(formato="{prefijo}-OC-{anio}-{numero}")
        migracion = importlib.import_module("abasto.migrations.0006_folio_corto_de_ordenes_de_compra")
        migracion.acortar(apps_reales, connection.schema_editor())
        self.assertEqual(Serie.objects.get(clave="orden_compra-COE").formato, "{prefijo}-OC-{anio2}-{numero}")
        self.assertEqual(self.orden().folio, f"COE-OC-{anio % 100:02d}-0002")  # la cuenta no se reinició
