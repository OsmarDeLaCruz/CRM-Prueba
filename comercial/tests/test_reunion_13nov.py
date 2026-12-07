"""Acuerdos de la reunión del 13 de noviembre en cotizaciones y PDF: levantamiento que llega solo a la cotización y
alerta de cotización duplicada."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from comercial import duplicadas
from comercial import servicios as s
from comercial.models import AlertaDuplicada, Cotizacion, EstadoAlertaDuplicada, EstadoCotizacion, EstadoLevantamiento
from nucleo.models import FichaUsuario
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Datos(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.vendedor)

    def levantamiento(self, estado=EstadoLevantamiento.LISTO, **datos):
        lev = s.crear_levantamiento(self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente, **datos})
        lev.estado = estado
        lev.save(update_fields=["estado"])
        return lev


class LevantamientoAutomatico(Datos):
    def nueva(self, **consulta):
        return self.client.get(reverse("comercial:cotizacion_nueva"), consulta)

    def test_con_el_cliente_toma_su_levantamiento_listo_sin_cotizacion(self):
        lev = self.levantamiento()
        r = self.nueva(cliente=self.cliente.pk)
        self.assertEqual(r.context["form"].initial["levantamiento"], lev.pk)

    def test_toma_el_mas_reciente(self):
        self.levantamiento()
        reciente = self.levantamiento()
        r = self.nueva(cliente=self.cliente.pk)
        self.assertEqual(r.context["form"].initial["levantamiento"], reciente.pk)

    def test_no_toma_el_que_no_esta_listo(self):
        self.levantamiento(EstadoLevantamiento.PENDIENTE)
        self.assertNotIn("levantamiento", self.nueva(cliente=self.cliente.pk).context["form"].initial)

    def test_no_toma_el_que_ya_tiene_cotizacion(self):
        lev = self.levantamiento()
        s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe,
                             datos={"cliente": self.cliente, "levantamiento": lev},
                             partidas=[{"descripcion": "Servicio", "cantidad": 1, "precio_unitario": 10}])  # fmt: skip
        self.assertNotIn("levantamiento", self.nueva(cliente=self.cliente.pk).context["form"].initial)

    def test_el_elegido_en_la_url_manda(self):
        self.levantamiento()
        elegido = self.levantamiento(EstadoLevantamiento.EN_REVISION)
        r = self.nueva(levantamiento=elegido.pk)
        self.assertEqual(r.context["form"].initial["levantamiento"], elegido.pk)

    def test_un_vendedor_no_toma_el_de_otro(self):
        otro = self.usuario("ventas", "otro@prueba.mx")
        lev = s.crear_levantamiento(otro, razon_social=self.coe, datos={"cliente": self.cliente})
        lev.estado = EstadoLevantamiento.LISTO
        lev.save(update_fields=["estado"])
        self.assertNotIn("levantamiento", self.nueva(cliente=self.cliente.pk).context["form"].initial)


class Duplicadas(Datos):
    def setUp(self):
        super().setUp()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        self.admin = self.usuario("administracion", "admin@prueba.mx")

    def cotizar(self, usuario=None, cantidad=2, cliente=None, producto=None, razon=None, **datos):
        partida = {"producto": producto or self.bomba, "cantidad": cantidad}
        return s.guardar_cotizacion(None, usuario or self.vendedor, razon_social=razon or self.coe,
                                    datos={"cliente": cliente or self.cliente, **datos}, partidas=[partida])  # fmt: skip

    def test_la_misma_cotizacion_de_otro_vendedor_levanta_alerta(self):
        primera = self.cotizar()
        otra = self.cotizar(self.usuario("ventas", "otro@prueba.mx"))
        alerta = AlertaDuplicada.objects.get()
        self.assertEqual((alerta.cotizacion, alerta.parecida, alerta.estado), (otra, primera, EstadoAlertaDuplicada.PENDIENTE))

    def test_la_campanita_avisa_a_direccion_y_administracion_y_no_al_vendedor(self):
        self.cotizar()
        self.cotizar(self.usuario("ventas", "otro@prueba.mx"))
        for cuenta in (self.direccion, self.admin):
            self.client.force_login(cuenta)
            r = self.client.get(reverse("avisos"))
            self.assertContains(r, "Cotización duplicada por revisar")
            self.assertContains(r, reverse("comercial:alertas_duplicadas"))
            self.assertEqual(r.context["total"], 1)
        self.client.force_login(self.vendedor)
        self.assertNotContains(self.client.get(reverse("avisos")), "duplicada")

    def test_la_campanita_cuenta_cotizaciones_y_se_apaga_al_resolver(self):
        self.cotizar()
        self.cotizar(self.usuario("ventas", "otro@prueba.mx"))
        self.cotizar(self.usuario("ventas", "otro2@prueba.mx"))  # se parece a las dos anteriores: cuenta una sola vez
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("avisos"))
        self.assertContains(r, "Cotizaciones duplicadas por revisar")
        self.assertEqual(r.context["total"], 2)
        while (alerta := duplicadas.pendientes().first()) is not None:
            duplicadas.resolver(alerta, self.direccion, "nueva")
        self.assertNotContains(self.client.get(reverse("avisos")), "duplicada")

    def test_otra_cantidad_otro_cliente_u_otro_producto_no_levantan_alerta(self):
        self.cotizar()
        self.cotizar(cantidad=3)
        self.cotizar(cliente=fabrica.cliente("Otro cliente"))
        self.cotizar(producto=fabrica.producto("00-2000-01", precio="50"))
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_las_partidas_libres_se_comparan_por_descripcion_y_cantidad(self):
        libre = {"descripcion": "Instalación  de bomba", "cantidad": 1, "precio_unitario": 100}
        for _ in range(2):
            s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                 partidas=[dict(libre, descripcion=libre["descripcion"].lower())])  # fmt: skip
        self.assertEqual(AlertaDuplicada.objects.count(), 1)

    def test_sus_propias_versiones_no_cuentan(self):
        primera = self.cotizar()
        s.cambiar_estado(primera, self.vendedor, EstadoCotizacion.ENVIADA)
        s.nueva_version(primera, self.vendedor, confirmar=True)
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_una_cancelada_no_cuenta(self):
        primera = self.cotizar()
        s.cambiar_estado(primera, self.vendedor, EstadoCotizacion.CANCELADA, motivo="Ya no")
        self.cotizar()
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_duplicar_la_cotizacion_tambien_levanta_alerta(self):
        original = self.cotizar()
        copia = s.duplicar_cotizacion(original, self.vendedor)
        self.assertEqual(AlertaDuplicada.objects.get().cotizacion, copia)

    def test_corregir_el_borrador_quita_la_alerta_pendiente(self):
        self.cotizar()
        otra = self.cotizar()
        s.guardar_cotizacion(otra, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 5}])
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_guardar_otra_vez_no_repite_la_alerta(self):
        self.cotizar()
        otra = self.cotizar()
        s.guardar_cotizacion(otra, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 2}])
        self.assertEqual(AlertaDuplicada.objects.count(), 1)

    def test_una_alerta_resuelta_no_vuelve_a_levantarse(self):
        self.cotizar()
        otra = self.cotizar()
        duplicadas.resolver(AlertaDuplicada.objects.get(), self.direccion, EstadoAlertaDuplicada.NUEVA)
        s.guardar_cotizacion(otra, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 2}])
        self.assertEqual(AlertaDuplicada.objects.get().estado, EstadoAlertaDuplicada.NUEVA)

    def test_es_nueva_sigue_su_curso(self):
        self.cotizar()
        otra = self.cotizar()
        duplicadas.resolver(AlertaDuplicada.objects.get(), self.admin, EstadoAlertaDuplicada.NUEVA)
        otra.refresh_from_db()
        alerta = AlertaDuplicada.objects.get()
        self.assertEqual((otra.estado, alerta.estado, alerta.resuelta_por), (EstadoCotizacion.BORRADOR, "nueva", self.admin))

    def test_es_duplicada_la_cancela_con_el_motivo(self):
        primera = self.cotizar()
        otra = self.cotizar()
        duplicadas.resolver(AlertaDuplicada.objects.get(), self.direccion, EstadoAlertaDuplicada.DUPLICADA)
        otra.refresh_from_db()
        self.assertEqual(otra.estado, EstadoCotizacion.CANCELADA)
        self.assertIn(f"Duplicada de {primera.folio}", otra.venta.motivo_cancelacion)

    def test_una_alerta_resuelta_no_se_resuelve_otra_vez(self):
        self.cotizar()
        self.cotizar()
        alerta = AlertaDuplicada.objects.get()
        duplicadas.resolver(alerta, self.direccion, EstadoAlertaDuplicada.NUEVA)
        with self.assertRaises(ValidationError):
            duplicadas.resolver(alerta, self.direccion, EstadoAlertaDuplicada.DUPLICADA)

    def test_el_borrador_autoguardado_a_medias_no_se_ofrece_a_revisar(self):
        self.cotizar()
        otra = self.cotizar()
        Cotizacion.objects.filter(pk=otra.pk).update(autoguardada_por=self.vendedor)
        self.assertFalse(duplicadas.pendientes().exists())

    def test_solo_direccion_y_administracion_ven_el_aviso(self):
        primera = self.cotizar()
        otra = self.cotizar(self.usuario("ventas", "otro@prueba.mx"))
        detalle = reverse("comercial:cotizacion_detalle", args=[otra.pk])
        for cuenta in (self.direccion, self.admin):
            self.client.force_login(cuenta)
            self.assertContains(self.client.get(detalle), "Posible duplicada")
        # Ni el vendedor de la nueva ni el de la anterior ven nada.
        for cuenta, cot in ((otra.venta.vendedor, otra), (self.vendedor, primera)):
            self.client.force_login(cuenta)
            r = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk]))
            self.assertNotContains(r, "Posible duplicada")
            self.assertNotContains(r, primera.folio if cot is otra else otra.folio)
        self.assertEqual(self.client.get(reverse("comercial:alertas_duplicadas")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("comercial:cotizaciones")), "Duplicadas")

    def test_el_listado_y_la_decision_por_la_pantalla(self):
        self.cotizar()
        otra = self.cotizar()
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("comercial:alertas_duplicadas"))
        self.assertContains(r, otra.folio)
        self.assertContains(self.client.get(reverse("comercial:cotizaciones")), "Duplicadas (1)")
        alerta = AlertaDuplicada.objects.get()
        url = reverse("comercial:alerta_duplicada_resolver", args=[alerta.pk])
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.post(url, {"decision": "nueva"}).status_code, 403)
        self.client.force_login(self.direccion)
        self.assertEqual(self.client.post(url, {"decision": "duplicada"}).status_code, 302)
        otra.refresh_from_db()
        self.assertEqual(otra.estado, EstadoCotizacion.CANCELADA)
        self.assertContains(self.client.get(reverse("comercial:alertas_duplicadas")), "Es una duplicada")

    def solo_de(self, rol, *empresas):
        cuenta = self.usuario(rol, f"{rol}-solo@prueba.mx")
        ficha, _ = FichaUsuario.objects.get_or_create(usuario=cuenta)
        ficha.razones.set(empresas)
        return cuenta

    def test_quien_tiene_empresas_no_ve_ni_resuelve_alertas_de_otra(self):
        cdm = fabrica.razon("CDM")
        self.cotizar(razon=cdm)
        otra = self.cotizar(razon=cdm)
        alerta = AlertaDuplicada.objects.get()
        self.client.force_login(self.solo_de("administracion", self.coe))
        self.assertNotContains(self.client.get(reverse("comercial:alertas_duplicadas")), otra.folio)
        self.assertNotContains(self.client.get(reverse("avisos")), "duplicada")
        self.assertNotContains(self.client.get(reverse("comercial:cotizaciones")), "Duplicadas (1)")
        url = reverse("comercial:alerta_duplicada_resolver", args=[alerta.pk])
        self.assertEqual(self.client.post(url, {"decision": "duplicada"}).status_code, 404)
        alerta.refresh_from_db()
        self.assertEqual(alerta.estado, EstadoAlertaDuplicada.PENDIENTE)

    def test_la_parecida_de_otra_empresa_no_se_muestra(self):
        de_cdm = self.cotizar(razon=fabrica.razon("CDM"))
        mia = self.cotizar()
        self.assertEqual((AlertaDuplicada.objects.get().cotizacion, AlertaDuplicada.objects.get().parecida), (mia, de_cdm))
        self.client.force_login(self.solo_de("administracion", self.coe))
        listado = self.client.get(reverse("comercial:alertas_duplicadas"))
        self.assertContains(listado, mia.folio)
        self.assertNotContains(listado, de_cdm.folio)
        detalle = self.client.get(reverse("comercial:cotizacion_detalle", args=[mia.pk]))
        self.assertContains(detalle, "Posible duplicada")
        self.assertContains(detalle, "una cotización de otra empresa")
        self.assertNotContains(detalle, de_cdm.folio)
        # Sin empresas asignadas se ve todo.
        self.client.force_login(self.direccion)
        self.assertContains(self.client.get(reverse("comercial:alertas_duplicadas")), de_cdm.folio)

    def test_comparar_no_hace_una_consulta_por_candidata(self):
        def consultas():
            with CaptureQueriesContext(connection) as ctx:
                duplicadas.parecidas(objetivo)
            return len(ctx)

        for n in range(3):
            self.cotizar(cantidad=10 + n)
        objetivo = self.cotizar(cantidad=1)
        antes = consultas()
        for n in range(4):
            self.cotizar(cantidad=20 + n)
        self.assertEqual(consultas(), antes)

    def test_un_borrador_autoguardado_no_es_candidata(self):
        primera = self.cotizar()
        Cotizacion.objects.filter(pk=primera.pk).update(autoguardada_por=self.vendedor)
        self.cotizar()
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_la_pareja_lleva_una_sola_alerta_en_cualquier_sentido(self):
        primera = self.cotizar()
        self.cotizar()
        s.guardar_cotizacion(primera, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 2}])
        self.assertEqual(AlertaDuplicada.objects.count(), 1)
        duplicadas.resolver(AlertaDuplicada.objects.get(), self.direccion, EstadoAlertaDuplicada.NUEVA)
        s.guardar_cotizacion(primera, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 2}])
        self.assertEqual(AlertaDuplicada.objects.count(), 1)

    def test_corregir_la_parecida_quita_la_alerta_de_la_otra(self):
        primera = self.cotizar()
        self.cotizar()
        s.guardar_cotizacion(primera, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 5}])
        self.assertFalse(AlertaDuplicada.objects.exists())

    def test_cancelada_como_duplicada_ya_no_se_ofrece_como_parecida(self):
        a = self.cotizar()
        b = self.cotizar()
        c = self.cotizar()
        duplicadas.resolver(AlertaDuplicada.objects.get(cotizacion=b, parecida=a), self.direccion, "duplicada")
        self.assertEqual([(x.cotizacion, x.parecida) for x in duplicadas.pendientes()], [(c, a)])

    def test_duplicada_que_no_puede_cancelarse_lo_dice(self):
        self.cotizar()
        otra = self.cotizar()
        Cotizacion.objects.filter(pk=otra.pk).update(estado=EstadoCotizacion.PERDIDA)
        self.client.force_login(self.direccion)
        url = reverse("comercial:alerta_duplicada_resolver", args=[AlertaDuplicada.objects.get().pk])
        r = self.client.post(url, {"decision": "duplicada"}, follow=True)
        self.assertContains(r, "Quedó marcada como duplicada; no se canceló porque ya está perdida.")
        self.assertNotContains(r, "quedó cancelada")
        otra.refresh_from_db()
        self.assertEqual((otra.estado, AlertaDuplicada.objects.get().estado),
                         (EstadoCotizacion.PERDIDA, EstadoAlertaDuplicada.DUPLICADA))  # fmt: skip


class Acoplamientos(Datos):
    """El acoplamiento de cada partida en el editor: piezas, costo interno y aviso de precio contra costo."""

    def setUp(self):
        super().setUp()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.direccion = self.usuario("direccion", "dir@prueba.mx")

    def equipo(self, precio=100):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo de bombeo", "cantidad": 1, "precio_unitario": precio,
                                              "tipo": "equipo"}])  # fmt: skip
        partida = cot.venta.partidas.get()
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D("100")},
            {"descripcion": "Motor 5 HP", "cantidad": D("2"), "costo_unitario": D("30"), "moneda": "MXN"},
        ])  # fmt: skip
        return cot, partida

    def editor(self, cot, cuenta):
        self.client.force_login(cuenta)
        return self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))

    def test_el_renglon_dice_cuantas_piezas_lleva_y_su_costo_a_quien_ve_costos(self):
        cot, _ = self.equipo(precio=500)
        r = self.editor(cot, self.direccion)
        self.assertContains(r, "Acoplamiento (<span data-co-acople-n>2</span>)")
        self.assertContains(r, "Costo interno por unidad:")
        self.assertContains(r, "$160.00")
        self.assertNotContains(r, "queda por debajo del costo")

    def test_quien_no_ve_costos_solo_ve_cuantas_piezas(self):
        cot, _ = self.equipo()
        r = self.editor(cot, self.vendedor)
        self.assertContains(r, "Acoplamiento (<span data-co-acople-n>2</span>)")
        self.assertNotContains(r, "$160.00")
        # Con el precio por debajo del costo (100 contra 160) también se entera, pero sin las cifras.
        self.assertContains(r, "El precio queda por debajo del costo de sus componentes: revísalo antes de enviar.")
        self.assertNotContains(r, "queda por debajo del costo de sus componentes ($")

    def test_el_precio_por_debajo_del_costo_de_los_componentes_avisa(self):
        cot, _ = self.equipo(precio=100)
        r = self.editor(cot, self.direccion)
        self.assertContains(r, "El precio ($100.00) queda por debajo del costo de sus componentes ($160.00).")

    def test_la_lista_de_partidas_bajo_costo(self):
        cot, partida = self.equipo(precio=100)
        self.assertEqual([(n, precio, costo) for n, _, precio, costo in s.partidas_bajo_costo(cot)],
                         [(1, D("100.00"), D("160.00"))])  # fmt: skip
        cot_ok, _ = self.equipo(precio=500)
        self.assertEqual(s.partidas_bajo_costo(cot_ok), [])

    def test_el_detalle_avisa_a_quien_ve_costos_con_las_cifras(self):
        cot, _ = self.equipo(precio=100)
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk]))
        self.assertContains(r, "Precio por debajo del costo")
        self.assertContains(r, "Partida 1: precio $100.00 contra $160.00 de sus componentes.")
        self.client.force_login(self.vendedor)
        self.assertNotContains(self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])),
                               "Precio por debajo del costo")

    def test_el_detalle_no_avisa_si_el_precio_alcanza(self):
        cot, _ = self.equipo(precio=500)
        self.client.force_login(self.direccion)
        self.assertNotContains(self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])),
                               "Precio por debajo del costo")

    def test_la_pantalla_de_acoplamiento_avisa_si_las_piezas_superan_el_precio(self):
        cot, partida = self.equipo(precio=100)
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk]))
        self.assertContains(r, "El precio de la partida ($100.00) queda por debajo del costo de sus componentes ($160.00).")
        cot, partida = self.equipo(precio=500)
        r = self.client.get(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk]))
        self.assertNotContains(r, "queda por debajo del costo de sus componentes")

    def test_al_guardar_la_cotizacion_se_avisa_de_la_partida_bajo_costo(self):
        cot, partida = self.equipo(precio=500)
        self.client.force_login(self.vendedor)
        datos = {"cotizacion": cot.pk, "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20",
                 "vigencia_dias": "7", "moneda": "MXN", "tasa_iva": "16", "vendedor": self.vendedor.pk,
                 "lugar_entrega": "LAB Guadalajara",
                 "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
                 "partidas-0-descripcion": "Equipo de bombeo", "partidas-0-cantidad": "1",
                 "partidas-0-precio_unitario": "120", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo",
                 "partidas-0-tiempo_entrega": "2 semanas"}  # fmt: skip
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), datos, follow=True)
        mensajes = [str(m) for m in r.context["messages"]]
        self.assertIn("El precio de la partida 1 queda por debajo del costo de sus componentes.", mensajes)

    def test_el_recalculo_lleva_el_resumen_del_acoplamiento(self):
        cot, partida = self.equipo(precio=100)
        self.client.force_login(self.direccion)
        datos = {"cotizacion": cot.pk, "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20",
                 "vigencia_dias": "7", "moneda": "MXN", "tasa_iva": "16", "vendedor": self.vendedor.pk,
                 "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
                 "partidas-0-descripcion": "Equipo de bombeo", "partidas-0-cantidad": "1",
                 "partidas-0-precio_unitario": "500", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo"}  # fmt: skip
        renglon = self.client.post(reverse("comercial:cotizacion_calcular"), datos).json()
        self.assertIn('"acople_n": 2', renglon["totales"])
        self.assertIn("$160.00", renglon["totales"])
        datos["partidas-0-precio_unitario"] = "120"
        self.assertIn("queda por debajo", self.client.post(reverse("comercial:cotizacion_calcular"), datos).json()["totales"])

    def test_una_pieza_no_puede_ser_otro_acoplamiento(self):
        cot, partida = self.equipo()
        self.client.force_login(self.vendedor)
        ruta = reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk])
        base = {"partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Otro",
                "partidas-0-cantidad": "1", "partidas-0-costo_unitario": "5", "partidas-0-moneda": "MXN"}  # fmt: skip
        r = self.client.post(ruta, {**base, "partidas-0-tipo": "acoplamiento"})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Una pieza no puede ser otro acoplamiento", status_code=422)
        self.assertEqual(self.client.post(ruta, {**base, "partidas-0-tipo": "parte"}).status_code, 302)

    def test_el_tipo_acoplamiento_no_se_ofrece_en_una_fila_nueva(self):
        cot, partida = self.equipo()
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk]))
        self.assertNotContains(r, 'value="acoplamiento"')

    def test_el_boton_independiente_se_distingue_del_de_la_partida(self):
        cot, _ = self.equipo()
        r = self.editor(cot, self.vendedor)
        self.assertContains(r, "Agregar acoplamiento independiente")
        self.assertContains(r, "Acoplamiento de esta partida")

    def test_el_pdf_no_imprime_el_desglose_de_costos(self):
        from comercial.vistas_cotizaciones import html_pdf

        cot, _ = self.equipo(precio=500)
        html = html_pdf(cot)
        for texto in ("160.00", "100.00", "30.00", "Costo interno"):
            self.assertNotIn(texto, html)
        # «Acoplamiento» ya puede salir como etiqueta en «Código» (tarea 10 del 30 nov); los costos, nunca.

    def test_el_desglose_se_consulta_en_el_detalle_solo_con_permiso_de_costos(self):
        cot, _ = self.equipo(precio=500)
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk]))
        self.assertContains(r, "2 × Motor 5 HP · $30.00")
        self.client.force_login(self.vendedor)
        self.assertNotContains(self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])), "$30.00")


class CrmPorMarca(Datos):
    """Filtro «Marca o línea» del CRM: con varias marcas en una cotización, solo cuenta la de la marca filtrada."""

    def setUp(self):
        super().setUp()
        from almacen.models import FichaProducto, Marca

        fabrica.etapas()
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        goulds, durco = Marca.objects.create(nombre="Goulds"), Marca.objects.create(nombre="Durco")
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.sello = fabrica.producto("SEL-1", precio="400", costo="250", existencia=10)
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"marca": goulds})
        FichaProducto.objects.update_or_create(producto=self.sello, defaults={"marca": durco})
        self.cot = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                        partidas=[{"producto": self.bomba, "cantidad": 2, "precio_unitario": "1000"},
                                                  {"producto": self.sello, "cantidad": 1, "precio_unitario": "400"}])  # fmt: skip
        self.client.force_login(self.direccion)

    def lista(self, **consulta):
        return self.client.get(reverse("comercial:crm"), {"estado": "todas", **consulta})

    def test_sin_filtro_la_oportunidad_suma_las_dos_marcas(self):
        fila = self.lista().context["filas"][0]
        self.assertEqual((fila.importes.venta, fila.importes.costo), (D("2400"), D("1450")))

    def test_con_la_marca_solo_cuenta_su_parte_de_la_venta_y_del_costo(self):
        r = self.lista(marca="Durco")
        fila = r.context["filas"][0]
        self.assertEqual((fila.importes.venta, fila.importes.costo), (D("400"), D("250")))
        self.assertEqual([m.marca for m in fila.importes.marcas], ["Durco"])
        self.assertContains(r, "solo Durco")

    def test_una_cotizacion_sin_esa_marca_no_sale(self):
        otra = s.guardar_cotizacion(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                    partidas=[{"descripcion": "Impulsor", "cantidad": 1, "precio_unitario": "90",
                                               "marca": "Flowserve"}])  # fmt: skip
        self.assertEqual(len(self.lista().context["filas"]), 2)
        filas = self.lista(marca="Flowserve").context["filas"]
        self.assertEqual([f.cotizacion.pk for f in filas], [otra.pk])
        self.assertEqual([f.cotizacion.pk for f in self.lista(marca="Durco").context["filas"]], [self.cot.pk])

    def test_el_excel_tambien_usa_solo_la_marca(self):
        from io import BytesIO

        from openpyxl import load_workbook

        r = self.client.get(reverse("comercial:crm_exportar"), {"estado": "todas", "marca": "Goulds"})
        filas = [list(f) for f in load_workbook(BytesIO(r.content)).active.iter_rows(values_only=True)]
        encabezado = next(f for f in filas if "Venta o monto estimado" in f)
        fila = filas[filas.index(encabezado) + 1]
        self.assertEqual((fila[encabezado.index("Venta o monto estimado")], fila[encabezado.index("Costo")]), (2000, 1200))

    def test_el_filtro_de_marca_esta_junto_a_vendedor_etapa_categoria_y_estado(self):
        pagina = self.lista().content.decode()
        principal = pagina.split("dm-filtros-mas")[0]
        for campo in ("vendedor", "etapa", "categoria", "estado", "marca"):
            self.assertIn(f'name="{campo}"', principal, campo)


class EmbudoEditable(Datos):
    """Configuración del embudo: etapas, resultados, próximas acciones y motivos de pérdida se agregan, editan y eliminan."""

    def setUp(self):
        super().setUp()
        from djangom.embudo.models import MotivoPerdida

        self.Motivo = MotivoPerdida
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        self.client.force_login(self.direccion)

    def test_los_motivos_de_perdida_aparecen_en_el_embudo(self):
        self.Motivo.objects.create(nombre="Motivo A")
        r = self.client.get(reverse("comercial:embudo"))
        self.assertContains(r, "Motivos de pérdida")
        self.assertContains(r, "Motivo A")

    def test_se_agrega_edita_y_elimina_un_motivo(self):
        r = self.client.post(reverse("comercial:motivo_perdida_nuevo"), {"nombre": "  Motivo  B ", "orden": "3", "activo": "on"})
        self.assertRedirects(r, reverse("comercial:embudo"))
        motivo = self.Motivo.objects.get(nombre="Motivo B")
        self.assertEqual((motivo.nombre, motivo.orden, motivo.activo), ("Motivo B", 3, True))
        self.client.post(reverse("comercial:motivo_perdida_editar", args=[motivo.pk]), {"nombre": "Motivo C", "orden": "1"})
        motivo.refresh_from_db()
        self.assertEqual((motivo.nombre, motivo.activo), ("Motivo C", False))
        self.client.post(reverse("comercial:motivo_perdida_eliminar", args=[motivo.pk]))
        self.assertFalse(self.Motivo.objects.filter(nombre="Motivo C").exists())

    def test_un_motivo_repetido_no_entra(self):
        self.Motivo.objects.create(nombre="Motivo A")
        r = self.client.post(reverse("comercial:motivo_perdida_nuevo"), {"nombre": "motivo a", "orden": "1", "activo": "on"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.Motivo.objects.filter(nombre__iexact="motivo a").count(), 1)

    def test_un_motivo_con_oportunidades_perdidas_no_se_elimina_pero_se_desactiva(self):
        from djangom.embudo import servicios as embudo
        from djangom.embudo.models import Oportunidad

        etapas = fabrica.etapas()
        motivo = self.Motivo.objects.create(nombre="Motivo A")
        op = Oportunidad.objects.create(titulo="Venta", contacto=self.cliente, etapa=etapas["nuevo"] if "nuevo" in etapas
                                        else next(iter(etapas.values())), responsable=self.vendedor)
        embudo.perder(op, self.direccion, motivo, nota="")
        self.client.post(reverse("comercial:motivo_perdida_eliminar", args=[motivo.pk]), follow=True)
        self.assertTrue(self.Motivo.objects.filter(pk=motivo.pk).exists())
        self.client.post(reverse("comercial:motivo_perdida_editar", args=[motivo.pk]), {"nombre": "Motivo A", "orden": "0"})
        motivo.refresh_from_db()
        self.assertFalse(motivo.activo)

    def test_solo_configuracion_toca_los_motivos(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("comercial:motivo_perdida_nuevo")).status_code, 403)
        self.assertEqual(self.client.post(reverse("comercial:motivo_perdida_nuevo"), {"nombre": "X", "orden": "1"}).status_code, 403)

    def test_la_probabilidad_de_la_etapa_se_edita_libremente(self):
        etapa = next(iter(fabrica.etapas().values()))
        datos = {"nombre": etapa.nombre, "orden": etapa.orden, "probabilidad": "37", "tipo": etapa.tipo, "tono": etapa.tono,
                 "activa": "on"}  # fmt: skip
        self.assertEqual(self.client.post(reverse("comercial:etapa_editar", args=[etapa.pk]), datos).status_code, 302)
        etapa.refresh_from_db()
        self.assertEqual(etapa.probabilidad, 37)

    def test_la_probabilidad_se_edita_en_la_misma_tabla_de_etapas(self):
        from djangom.embudo.models import Etapa, TipoEtapa

        etapas = fabrica.etapas()
        abierta = next(e for e in etapas.values() if e.tipo == TipoEtapa.ABIERTA)
        r = self.client.get(reverse("comercial:embudo"))
        self.assertContains(r, f'id="prob-{abierta.pk}"')
        self.assertContains(r, f'action="{reverse("comercial:etapa_editar", args=[abierta.pk])}"')
        for cerrada in Etapa.objects.exclude(tipo=TipoEtapa.ABIERTA):
            self.assertNotContains(r, f'id="prob-{cerrada.pk}"')
        # Lo que manda el formulario de la fila (los campos ocultos más la probabilidad).
        datos = {"nombre": abierta.nombre, "orden": abierta.orden, "tipo": abierta.tipo, "tono": abierta.tono,
                 "activa": "on", "probabilidad": "55"}  # fmt: skip
        self.assertRedirects(self.client.post(reverse("comercial:etapa_editar", args=[abierta.pk]), datos),
                             reverse("comercial:embudo"))
        abierta.refresh_from_db()
        self.assertEqual(abierta.probabilidad, 55)
        self.assertContains(self.client.get(reverse("comercial:embudo")), 'value="55"')


class OrdenDeLaPartida(Datos):
    """Decisión del 16 nov: bajo Producto, Descripción, Cantidad, Precio e Importe va el bloque de tipo, marca, unidad,
    familia, entrega y nota interna (desplegado), luego la foto; el acoplamiento queda como estaba."""

    def test_extras_desplegados_antes_de_la_foto_y_el_acoplamiento(self):
        p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": p, "cantidad": 1, "precio_unitario": 1000}])  # fmt: skip
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        inicio = html.index('data-dm-documento-renglon data-prefijo="partidas-0"')
        renglon = html[inicio:]
        orden = [renglon.index(marca) for marca in ('data-dm-documento-importe', 'class="co-cot-extra" open>',
                                                    "data-co-foto-caja", "data-co-acople>")]
        self.assertEqual(orden, sorted(orden))
        # La foto ya no está dentro de la celda del producto.
        combo = renglon[:renglon.index('dm-documento-descripcion')]
        self.assertNotIn("data-co-foto-caja", combo)


class MachotesAlMomento(Datos):
    """Decisión del 16 nov: lo que se elige en términos y condiciones se ve al momento: la lista solo ofrece los de la
    empresa de la cotización, cambiar de empresa toma el suyo por defecto y bajo la lista se dice cuál saldrá en el PDF."""

    def test_el_editor_trae_lo_que_el_script_necesita(self):
        from nucleo.models import TerminosCondiciones

        propio = TerminosCondiciones.objects.create(nombre="Términos COE", texto="Texto COE", razon_social=self.coe,
                                                    por_defecto=True)
        general = TerminosCondiciones.objects.create(nombre="Generales", texto="Texto general")
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        self.assertContains(r, "data-co-machote-vista")
        self.assertContains(r, f'<option value="{propio.pk}" data-texto="Texto COE" data-razon="{self.coe.pk}" '
                               f'data-nombre="Términos COE" data-defecto selected>')  # fmt: skip
        self.assertContains(r, f'data-razon="" data-nombre="{general.nombre}">')

    def test_el_script_filtra_por_empresa_y_dice_cual_saldra(self):
        from pathlib import Path

        import comercial

        js = (Path(comercial.__file__).parent / "static" / "comercial" / "cotizaciones.js").read_text(encoding="utf-8")
        for texto in ("ofrecerMachotes", "machotePorDefecto", "Saldrá en el PDF", "razon.addEventListener(\"change\""):
            self.assertIn(texto, js)

