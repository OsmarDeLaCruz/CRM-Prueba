"""Pendientes del 20 de noviembre (docs/pendientes/2026-11-20_pendientes.md) en operación.

Bloque 1, órdenes de trabajo: los tipos «Fabricación / maquinado» y «Otro servicio» (OT por pieza) no piden bomba,
motor ni serie por pieza: cada renglón es una pieza con su descripción, cantidad, material y plano o medidas; se ven y se
filtran en el listado, el tablero del taller, el PDF y el reporte de órdenes de trabajo.
"""

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion.models import EstadoOT, OrdenTrabajo, TipoOT

FLECHA = {"pieza": "Flecha de 1½ in para agitador", "cantidad": 3, "material": "Acero inoxidable 316",
          "plano_medidas": "Plano D-114, 1,200 mm de largo"}  # fmt: skip


class OtPorPieza(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cliente = fabrica.cliente("Danisco")

    def crear(self, tipo=TipoOT.FABRICACION, piezas=None, **datos):
        datos = {"cliente": self.cliente, "descripcion": "Flechas para Danisco", "tipo": tipo, **datos}
        return s.crear_ot(self.dir, razon_social=self.coe, datos=datos, equipos=[FLECHA] if piezas is None else piezas)

    def terminar(self, ot, series=None):
        s.cambiar_estado_ot(ot, self.dir, EstadoOT.EN_PROCESO)
        return s.terminar_ot(ot, self.dir, series or {})

    # Modelo y servicios

    def test_los_tipos_nuevos_son_por_pieza_y_los_de_bombas_no(self):
        self.assertEqual(TipoOT.FABRICACION.label, "Fabricación / maquinado")
        self.assertEqual(TipoOT.OTRO.label, "Otro servicio")
        por_tipo = {t: OrdenTrabajo(tipo=t).por_pieza for t in TipoOT.values}
        self.assertEqual(por_tipo, {"ensamble": False, "reparacion": False, "fabricacion": True, "otro": True})

    def test_la_pieza_se_describe_al_crear_la_ot(self):
        with self.assertRaises(ValidationError) as error:
            self.crear(piezas=[{"cantidad": 2}])
        self.assertIn("Pieza 1: describe la pieza o el trabajo.", error.exception.messages)
        ot = self.crear()
        self.assertEqual(ot.equipos.get().pieza, FLECHA["pieza"])

    def test_una_ot_de_bombas_no_pide_pieza(self):
        ot = self.crear(TipoOT.ENSAMBLE, piezas=[{"bomba": "Goulds 3196", "cantidad": 1}])
        self.assertFalse(ot.por_pieza)

    def test_fabricacion_se_termina_sin_series_con_material_y_plano(self):
        ot = self.crear()
        self.terminar(ot)
        ot.refresh_from_db()
        self.assertEqual(ot.estado, EstadoOT.TERMINADA)
        self.assertEqual(ot.equipos.get().numeros_serie, [])

    def test_fabricacion_sin_material_ni_plano_no_se_termina(self):
        ot = self.crear(piezas=[{"pieza": "Buje maquinado", "cantidad": 1}])
        with self.assertRaises(ValidationError) as error:
            self.terminar(ot)
        self.assertEqual(error.exception.messages, ["Pieza 1: falta el material, el plano o las medidas."])

    def test_otro_servicio_solo_pide_la_descripcion(self):
        ot = self.crear(TipoOT.OTRO, piezas=[{"pieza": "Balanceo dinámico de impulsor", "cantidad": 1}])
        self.terminar(ot)
        ot.refresh_from_db()
        self.assertEqual(ot.estado, EstadoOT.TERMINADA)

    def test_las_series_de_una_pieza_son_opcionales_pero_no_sobran(self):
        ot = self.crear()
        pieza = ot.equipos.get()
        with self.assertRaises(ValidationError) as error:
            self.terminar(ot, {pieza.pk: ["A", "B", "C", "D"]})
        self.assertIn("Pieza 1: son 3 pieza(s) y llegaron 4 series.", error.exception.messages)
        s.terminar_ot(ot, self.dir, {pieza.pk: ["F-01"]})
        pieza.refresh_from_db()
        self.assertEqual(pieza.numeros_serie, ["F-01"])

    def test_el_ensamble_sigue_pidiendo_una_serie_por_pieza(self):
        ot = self.crear(TipoOT.ENSAMBLE, piezas=[{"bomba": "Goulds 3196", "cantidad": 2}])
        with self.assertRaises(ValidationError) as error:
            self.terminar(ot)
        self.assertIn("Equipo 1: lleva 2 serie(s) y llegaron 0.", error.exception.messages)

    def test_una_ot_por_pieza_no_lleva_acta(self):
        ot = self.crear()
        self.terminar(ot)
        with self.assertRaisesMessage(ValidationError, "no lleva acta de equipo"):
            s.acta_desde_ot(ot, ot.equipos.get(), self.dir)
        self.client.force_login(self.dir)
        self.assertNotContains(self.client.get(reverse("operacion:ot_detalle", args=[ot.pk])), "Generar acta")

    def test_corregir_una_pieza_no_toca_la_bomba_ni_deja_la_descripcion_vacia(self):
        ot = self.crear()
        pieza = ot.equipos.get()
        with self.assertRaises(ValidationError):
            s.guardar_equipo(ot, self.dir, {"pieza": "  ", "cantidad": 1}, equipo=pieza)
        self.client.force_login(self.dir)
        url = reverse("operacion:ot_equipo_guardar", args=[ot.pk, pieza.pk])
        self.client.post(url, {f"eq{pieza.pk}-pieza": "Flecha corregida", f"eq{pieza.pk}-cantidad": "4",
                               f"eq{pieza.pk}-material": "Acero 1045", f"eq{pieza.pk}-plano_medidas": "D-115"})  # fmt: skip
        pieza.refresh_from_db()
        self.assertEqual((pieza.pieza, pieza.cantidad, pieza.material), ("Flecha corregida", 4, "Acero 1045"))

    # Pantallas

    def test_alta_de_fabricacion_desde_la_pantalla(self):
        self.client.force_login(self.dir)
        datos = {"razon_social": self.coe.pk, "cliente": self.cliente.pk, "tipo": "fabricacion", "prioridad": "normal",
                 "fecha": "2026-11-20", "descripcion": "Flechas", "equipos-TOTAL_FORMS": "1",
                 "equipos-INITIAL_FORMS": "0", "equipos-MIN_NUM_FORMS": "1", "equipos-MAX_NUM_FORMS": "1000",
                 "equipos-0-cantidad": "3", "equipos-0-pieza": FLECHA["pieza"], "equipos-0-material": "Acero 316",
                 "equipos-0-plano_medidas": "D-114"}  # fmt: skip
        respuesta = self.client.post(reverse("operacion:ot_nueva"), datos)
        ot = OrdenTrabajo.objects.get(descripcion="Flechas")
        self.assertRedirects(respuesta, reverse("operacion:ot_detalle", args=[ot.pk]))
        self.assertEqual((ot.tipo, ot.equipos.get().pieza, ot.cantidad), ("fabricacion", FLECHA["pieza"], 3))

    def test_el_alta_trae_los_dos_grupos_y_oculta_el_que_no_es_del_tipo(self):
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_nueva"))
        self.assertContains(r, 'data-ot-tipos-pieza="fabricacion otro"')
        self.assertContains(r, 'data-ot-grupo="pieza" hidden disabled')
        self.assertNotContains(r, 'data-ot-grupo="equipo" hidden')

    def test_el_detalle_habla_de_piezas_y_no_pide_bomba(self):
        ot = self.crear()
        s.cambiar_estado_ot(ot, self.dir, EstadoOT.EN_PROCESO)
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_detalle", args=[ot.pk]))
        self.assertContains(r, ">Piezas</h2>")
        self.assertContains(r, "Pieza 1 · 3 piezas")
        self.assertContains(r, "Acero inoxidable 316")
        self.assertContains(r, "series opcionales")
        self.assertNotContains(r, f'name="eq{ot.equipos.get().pk}-bomba"')

    def test_el_pdf_lleva_la_pieza(self):
        ot = self.crear()
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_pdf", args=[ot.pk]), {"html": 1})
        self.assertContains(r, "Pieza 1")
        self.assertContains(r, "Plano D-114, 1,200 mm de largo")
        self.assertNotContains(r, "<dt>Bomba</dt>")

    def test_listado_tablero_y_reporte_filtran_por_tipo(self):
        maquinado = self.crear()
        ensamble = self.crear(TipoOT.ENSAMBLE, piezas=[{"bomba": "Goulds 3196", "cantidad": 1}])
        self.client.force_login(self.dir)
        listado = self.client.get(reverse("operacion:ordenes_trabajo"), {"lista": 1, "tipo": "fabricacion"})
        self.assertContains(listado, maquinado.folio)
        self.assertNotContains(listado, ensamble.folio)
        tablero = self.client.get(reverse("operacion:ot_taller"), {"tipo": "fabricacion"})
        self.assertContains(tablero, maquinado.folio)
        self.assertNotContains(tablero, ensamble.folio)
        self.assertContains(tablero, '<option value="fabricacion" selected>Fabricación / maquinado</option>')
        self.assertContains(tablero, f'name="next" value="{reverse("operacion:ot_taller")}?tipo=fabricacion"')
        reporte = self.client.get(reverse("reportes:reporte", args=["ordenes-trabajo"]),
                                  {"periodo": "anio", "tipo_ot": "fabricacion"})  # fmt: skip
        self.assertContains(reporte, maquinado.folio)
        self.assertNotContains(reporte, ensamble.folio)
        self.assertContains(reporte, "Fabricación / maquinado")


# Bloque 2, remisiones: nombres claros (reservado / descontado), el estado de cada partida con la liga a su salida en el
# kárdex, aviso de lo que no descuenta inventario y salidas pendientes para el almacén.

from operacion.tests.test_vistas_remisiones import Datos, _post_remision  # noqa: E402


class RemisionInventario(Datos):
    def detalle(self, remision, usuario=None):
        self.client.force_login(usuario or self.direccion)
        return self.client.get(reverse("operacion:remision_detalle", args=[remision.pk]))

    def test_antes_de_la_salida_el_material_se_ve_reservado(self):
        r = self.detalle(self.remision())
        self.assertContains(r, "<strong>Material apartado (reservado)</strong>")
        self.assertContains(r, ">Reservado</span>")
        self.assertContains(r, "Confirmar salida (descontar)")

    def test_tras_la_salida_se_ve_descontado_con_la_liga_al_kardex(self):
        remision = self.remision()
        s.confirmar_salida(remision, self.direccion)
        r = self.detalle(remision)
        self.assertContains(r, "<strong>Salida confirmada (descontado)</strong>")
        self.assertContains(r, ">Descontado</span>")
        self.assertNotContains(r, "Confirmar salida (descontar)")
        dia = timezone.localdate().isoformat()
        self.assertContains(r, reverse("almacen:producto_kardex", args=[self.diafragma.pk]) + f"?desde={dia}&amp;hasta={dia}")

    def test_la_partida_libre_dice_que_no_descuenta(self):
        remision = s.guardar_remision(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                      partidas=[{"descripcion": "Flete a planta", "cantidad": 1, "precio_unitario": "800"}])  # fmt: skip
        self.assertContains(self.detalle(remision), ">No inventariable</span>")

    def test_al_guardar_avisa_lo_que_no_descontara(self):
        self.client.force_login(self.direccion)
        r = self.client.post(reverse("operacion:remision_nueva"), _post_remision(self.cliente.pk, self.coe.pk, [
            {"codigo": "00-7001-01", "cantidad": "1", "precio_unitario": "1500"},
            {"descripcion": "Pieza especial sobre plano", "cantidad": "1", "precio_unitario": "900"}]), follow=True)  # fmt: skip
        self.assertContains(r, "No descuenta inventario (descripción libre o pieza no inventariable): Pieza especial sobre plano.")

    def test_sin_partidas_libres_no_hay_aviso(self):
        self.client.force_login(self.direccion)
        r = self.client.post(reverse("operacion:remision_nueva"), _post_remision(self.cliente.pk, self.coe.pk, [
            {"codigo": "00-7001-01", "cantidad": "1", "precio_unitario": "1500"}]), follow=True)  # fmt: skip
        self.assertNotContains(r, "No descuenta")

    def test_salidas_pendientes_en_el_listado_y_en_la_campanita_del_almacen(self):
        pendiente, surtida = self.remision(), self.remision()
        s.confirmar_salida(surtida, self.direccion)
        s.guardar_remision(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                           partidas=[{"descripcion": "Servicio de arranque", "cantidad": 1}])  # nada que descontar
        almacen = self.usuario("almacen", "alm@prueba.mx")
        self.client.force_login(almacen)
        listado = self.client.get(reverse("operacion:remisiones"), {"estado": "salida_pendiente"})
        self.assertEqual([fila[0] for fila in listado.context["filas"]], [pendiente])
        avisos = self.client.get(reverse("avisos"))
        self.assertContains(avisos, "Remisión con salida de almacén pendiente")
        self.assertContains(avisos, "estado=salida_pendiente")
        self.client.force_login(self.usuario("ventas", "vende@prueba.mx"))
        self.assertNotContains(self.client.get(reverse("avisos")), "salida de almacén pendiente")


# Bloque 3, equipos entregados: series en su tabla (una fila por pieza), acta al terminar la OT, series en la remisión
# ligadas a su pieza y factura, carga masiva desde Excel, ficha por número de serie y aviso de serie repetida.

from io import BytesIO  # noqa: E402

from django.test import TransactionTestCase  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from operacion import servicios_equipos as se  # noqa: E402
from operacion.importacion_equipos import MARCA_IMPORTADA, ImportarEquiposEntregados  # noqa: E402
from operacion.models import Equipo, EquipoInstalado, EstadoActa, SerieEquipo  # noqa: E402


class SeriesDelActa(Datos):
    def test_una_fila_por_pieza_sin_cortar_ni_juntar(self):
        largas = [f"BOMBA-SERIE-LARGA-{n:04d}" for n in range(1, 6)]  # juntas pasaban de 80 caracteres
        acta = se.crear_acta(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                             series=[{"bomba": b, "motor": f"M-{n}"} for n, b in enumerate(largas, start=1)])  # fmt: skip
        self.assertEqual([(s.orden, s.bomba, s.motor) for s in acta.series.all()],
                         [(n, b, f"M-{n}") for n, b in enumerate(largas, start=1)])  # fmt: skip
        self.assertEqual(acta.series_bomba, ", ".join(largas))

    def test_guardar_series_quita_vacias_conserva_la_remision_y_avisa_repetidas(self):
        otra = self.acta()  # SB-778
        EquipoInstalado.objects.create(cliente=self.cliente, numero_serie="BI-55")
        acta = se.crear_acta(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                             series=[{"bomba": "N-1"}])  # fmt: skip
        remision = self.remision()
        SerieEquipo.objects.filter(acta=acta).update(remision=remision)
        avisos = se.guardar_series(acta, self.direccion, [{"bomba": "N-1"}, {}, {"bomba": "sb-778", "motor": "BI-55"}])
        self.assertEqual([(s.orden, s.bomba, s.remision_id) for s in acta.series.all()],
                         [(1, "N-1", remision.pk), (2, "sb-778", None)])  # fmt: skip
        self.assertEqual(avisos, [f"La serie sb-778 ya está en el acta {otra.folio} ({self.cliente.nombre}).",
                                  f"La serie BI-55 ya está en la base instalada de {self.cliente.nombre}."])  # fmt: skip

    def test_un_acta_entregada_no_cambia_sus_series(self):
        acta = self.acta()
        Equipo.objects.filter(pk=acta.pk).update(estado=EstadoActa.ENTREGADO)
        with self.assertRaisesMessage(ValidationError, "revisión nueva"):
            se.guardar_series(acta, self.direccion, [{"bomba": "X"}])

    def test_la_ficha_del_acta_captura_las_series_y_avisa_la_repetida(self):
        self.acta()  # SB-778
        acta = se.crear_acta(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente})
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("operacion:equipo_detalle", args=[acta.pk]))
        self.assertContains(r, 'name="series-0-bomba"')
        form = r.context["form"]
        datos = {k: form[k].value() for k in form.fields if form[k].value() not in (None, [], False)}
        datos.update({"cliente": self.cliente.pk, "series-TOTAL_FORMS": "2", "series-INITIAL_FORMS": "0",
                      "series-0-bomba": "SB-778", "series-0-motor": "MOT-9", "series-1-bomba": ""})  # fmt: skip
        r = self.client.post(reverse("operacion:equipo_detalle", args=[acta.pk]), datos, follow=True)
        self.assertEqual(list(acta.series.values_list("bomba", "motor")), [("SB-778", "MOT-9")])
        self.assertContains(r, "La serie SB-778 ya está en el acta")

    def test_el_pdf_del_acta_lleva_la_tabla_de_series(self):
        acta = self.acta()
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("operacion:equipo_pdf", args=[acta.pk]), {"html": 1})
        self.assertContains(r, "<td>SB-778</td>")


class ActaAlTerminar(OtPorPieza):
    def test_al_terminar_una_ot_de_bombas_sale_el_acta_con_sus_series(self):
        ot = self.crear(TipoOT.ENSAMBLE, piezas=[{"bomba": "Goulds 3196", "cantidad": 2}])
        equipo = ot.equipos.get()
        self.terminar(ot, {equipo.pk: ["SN-1", "SN-2"]})
        acta = equipo.actas.get()
        self.assertEqual((acta.estado, acta.modelo, acta.series_bomba), (EstadoActa.BORRADOR, "Goulds 3196", "SN-1, SN-2"))
        with self.assertRaisesMessage(ValidationError, "ya tiene su acta"):
            s.acta_desde_ot(ot, equipo, self.dir)
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_detalle", args=[ot.pk]))
        self.assertContains(r, f"Acta {acta.folio}")
        self.assertNotContains(r, "Generar acta")

    def test_una_ot_por_pieza_no_genera_actas(self):
        ot = self.crear()
        self.terminar(ot)
        self.assertFalse(Equipo.objects.filter(orden_trabajo=ot).exists())


class SeriesEnRemisionYFicha(Datos):
    def test_la_serie_de_la_remision_liga_la_pieza_y_su_factura(self):
        acta = self.acta()  # SB-778
        remision = s.guardar_remision(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                      partidas=[{"descripcion": "Bomba Goulds", "cantidad": 1,
                                                 "numeros_serie": ["sb-778"]}])  # fmt: skip
        self.assertEqual(acta.series.get().remision, remision)
        s.facturar_remision(remision, self.direccion, "F-2001")
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("operacion:equipo_serie"), {"numero": "SB-778"})
        self.assertContains(r, f"Acta {acta.folio}")
        self.assertContains(r, remision.folio)
        self.assertContains(r, "F-2001")
        detalle = self.client.get(reverse("operacion:remision_detalle", args=[remision.pk]))
        self.assertContains(detalle, "?numero=sb-778")

    def test_corregir_la_remision_suelta_la_pieza_que_ya_no_sale(self):
        acta = self.acta()
        remision = s.guardar_remision(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                      partidas=[{"descripcion": "Bomba", "cantidad": 1, "numeros_serie": ["SB-778"]}])  # fmt: skip
        s.guardar_remision(remision, self.direccion, datos={}, partidas=[{"descripcion": "Bomba", "cantidad": 1}])
        self.assertIsNone(acta.series.get().remision)

    def test_la_remision_desde_una_ot_trae_sus_series(self):
        ot = s.crear_ot(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente, "descripcion": "Bombas"},
                        equipos=[{"bomba": "Goulds", "cantidad": 1}])  # fmt: skip
        ot.equipos.update(numeros_serie=["OT-SN-1"])
        self.assertEqual(se.partidas_de_ot(ot)[0]["numeros_serie"], ["OT-SN-1"])

    def test_la_ficha_de_la_serie_respeta_las_empresas_de_la_cuenta(self):
        se.crear_acta(self.direccion, razon_social=self.cdm, datos={"cliente": self.cliente}, series=[{"bomba": "CDM-1"}])
        vendedor = self.usuario("ventas", "solo-coe@prueba.mx")
        from nucleo.models import FichaUsuario

        ficha, _ = FichaUsuario.objects.get_or_create(usuario=vendedor)
        ficha.razones.set([self.coe])
        self.client.force_login(vendedor)
        r = self.client.get(reverse("operacion:equipo_serie"), {"numero": "CDM-1"})
        self.assertContains(r, "No hay nada con el número de serie CDM-1.")
        self.assertRedirects(self.client.get(reverse("operacion:equipo_serie")), reverse("operacion:equipos"))

    def test_la_ficha_de_la_serie_no_filtra_remisiones_ni_facturas_de_otra_empresa(self):
        se.crear_acta(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente}, series=[{"bomba": "SB-900"}])
        ajena = s.guardar_remision(None, self.direccion, razon_social=self.cdm, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Bomba", "cantidad": 1, "numeros_serie": ["SB-900"]}])  # fmt: skip
        s.facturar_remision(ajena, self.direccion, "F-CDM-777")
        vendedor = self.usuario("ventas", "solo-coe2@prueba.mx")
        from nucleo.models import FichaUsuario

        ficha, _ = FichaUsuario.objects.get_or_create(usuario=vendedor)
        ficha.razones.set([self.coe])
        self.client.force_login(vendedor)
        r = self.client.get(reverse("operacion:equipo_serie"), {"numero": "SB-900"})
        self.assertContains(r, "SB-900")
        self.assertNotContains(r, ajena.folio)
        self.assertNotContains(r, "F-CDM-777")

    def test_sin_ver_remisiones_la_ficha_nombra_las_de_su_empresa_y_no_las_ajenas(self):
        # Taller ve equipos pero no remisiones: conserva el folio y la factura de las de su empresa, sin enlace.
        se.crear_acta(self.direccion, razon_social=self.coe, datos={"cliente": self.cliente}, series=[{"bomba": "SB-901"}])
        suya = s.guardar_remision(None, self.direccion, razon_social=self.coe, datos={"cliente": self.cliente},
                                  partidas=[{"descripcion": "Bomba", "cantidad": 1, "numeros_serie": ["SB-901"]}])  # fmt: skip
        s.facturar_remision(suya, self.direccion, "F-COE-501")
        ajena = s.guardar_remision(None, self.direccion, razon_social=self.cdm, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Bomba", "cantidad": 1, "numeros_serie": ["SB-901"]}])  # fmt: skip
        s.facturar_remision(ajena, self.direccion, "F-CDM-502")
        taller = self.usuario("taller", "taller-coe@prueba.mx")
        from nucleo.models import FichaUsuario

        ficha, _ = FichaUsuario.objects.get_or_create(usuario=taller)
        ficha.razones.set([self.coe])
        self.client.force_login(taller)
        r = self.client.get(reverse("operacion:equipo_serie"), {"numero": "SB-901"})
        self.assertContains(r, suya.folio)
        self.assertContains(r, "F-COE-501")
        self.assertNotContains(r, ajena.folio)
        self.assertNotContains(r, "F-CDM-502")
        self.assertNotContains(r, reverse("operacion:remision_detalle", args=[suya.pk]))


def _xlsx(filas) -> BytesIO:
    libro = Workbook()
    hoja = libro.active
    hoja.append(["Serie de la bomba", "Cliente", "Marca", "Modelo", "Serie del motor", "Fecha de entrega", "Factura"])
    for fila in filas:
        hoja.append(fila)
    salida = BytesIO()
    libro.save(salida)
    salida.seek(0)
    salida.name = "equipos.xlsx"
    return salida


class ImportarEquipos(Datos):
    def importar(self, filas):
        importacion = ImportarEquiposEntregados(usuario=self.direccion, razon_social=self.coe)
        return importacion, importacion.validar(_xlsx(filas))

    def test_crea_actas_entregadas_y_no_duplica_al_resubir(self):
        filas = [["IMP-1", self.cliente.nombre, "Goulds", "3196", "MOT-1", "2024-05-10", "F-90"]]
        importacion, resultado = self.importar(filas)
        self.assertTrue(resultado.valido, resultado.lista_de_errores())
        importacion.aplicar(resultado)
        pieza = SerieEquipo.objects.get(bomba="IMP-1")
        acta = pieza.acta
        self.assertEqual((acta.estado, acta.marca, acta.factura, pieza.motor, acta.cliente),
                         (EstadoActa.ENTREGADO, "Goulds", "F-90", "MOT-1", self.cliente))  # fmt: skip
        self.assertTrue(acta.observaciones_internas.startswith(MARCA_IMPORTADA))
        _, otra_vez = self.importar(filas)
        self.assertEqual(otra_vez.conteo["sin_cambios"], 1)
        self.assertEqual(SerieEquipo.objects.filter(bomba="IMP-1").count(), 1)

    def test_no_toca_un_acta_capturada_ni_acepta_un_cliente_que_no_existe(self):
        acta = self.acta()  # SB-778, capturada en la plataforma
        importacion, resultado = self.importar([["SB-778", self.cliente.nombre, "Otra marca"],
                                                ["IMP-2", "Cliente que no existe SA de CV", "Goulds"]])  # fmt: skip
        self.assertEqual(resultado.conteo["sin_cambios"], 1)
        self.assertEqual(resultado.conteo["con_error"], 1)
        importacion.aplicar(resultado, saltar_errores=True)
        acta.refresh_from_db()
        self.assertEqual(acta.marca, "Goulds")

    def test_la_pantalla_y_la_plantilla_son_de_direccion_y_administracion(self):
        self.client.force_login(self.direccion)
        self.assertContains(self.client.get(reverse("catalogos:importar")), reverse("catalogos:importar_equipos"))
        plantilla = self.client.get(reverse("catalogos:importar_plantilla", args=["equipos"]))
        self.assertEqual(plantilla.status_code, 200)
        self.client.force_login(self.usuario("ventas"))
        self.assertEqual(self.client.get(reverse("catalogos:importar_equipos")).status_code, 403)


class MigracionDeSeries(TransactionTestCase):
    """Las cuatro series de texto del acta pasan a una fila por pieza (operacion 0008)."""

    def test_reparte_las_series_por_pieza(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        ejecutor = MigrationExecutor(connection)
        ejecutor.migrate([("operacion", "0007_serie_equipo")])
        viejo = ejecutor.loader.project_state([("operacion", "0007_serie_equipo")]).apps
        razon = viejo.get_model("nucleo", "RazonSocial").objects.create(nombre="Mig SA", nombre_corto="MIG",
                                                                         prefijo_folios="MIG")  # fmt: skip
        acta = viejo.get_model("operacion", "Equipo").objects.create(
            folio="MIG-EQ-1", razon_social_id=razon.pk, serie_bomba="B1, B2, B3", serie_motor="M1",
        )  # fmt: skip
        ejecutor = MigrationExecutor(connection)
        ejecutor.loader.build_graph()
        ejecutor.migrate(ejecutor.loader.graph.leaf_nodes())
        filas = list(SerieEquipo.objects.filter(acta_id=acta.pk).values_list("orden", "bomba", "motor"))
        self.assertEqual(filas, [(1, "B1", "M1"), (2, "B2", ""), (3, "B3", "")])
