"""djangom.produccion, servicios: versionado, faltantes, consumo, avance parcial, costo real y cancelación con reversos."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from djangom import contexto
from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.contactos import servicios as contactos
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Movimiento, Reserva
from djangom.inventario.servicios import SinExistencia
from djangom.organizacion.models import Membresia, Organizacion
from djangom.produccion import consultas, servicios
from djangom.produccion.models import EstadoLista, EstadoOrden, Etapa, ListaMateriales, MaterialOrden, OrdenProduccion
from djangom.produccion.servicios import DatosComponente, DatosConsumo
from djangom.ventas import servicios as ventas
from djangom.ventas.servicios import DatosPartida
from tests.produccion_base import Base


class VersionadoTests(Base):
    def test_una_sola_vigente_y_publicar_retira_la_anterior(self):
        nueva = servicios.nueva_version(self.lista, self.jefa)
        self.assertEqual((nueva.version, nueva.estado), (2, EstadoLista.BORRADOR))
        self.assertEqual(consultas.lista_vigente(self.mesa), self.lista)
        servicios.publicar_lista(nueva, self.jefa)
        self.lista.refresh_from_db()
        self.assertEqual(self.lista.estado, EstadoLista.RETIRADA)
        self.assertEqual(consultas.lista_vigente(self.mesa), nueva)
        self.assertEqual(nueva.componentes.count(), 2)

    def test_la_base_tampoco_deja_dos_vigentes(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ListaMateriales.objects.create(producto=self.mesa, version=9, estado=EstadoLista.VIGENTE)

    def test_sin_uso_se_edita_y_usada_no(self):
        servicios.editar_lista(self.lista, self.jefa, componentes=[DatosComponente(self.tabla, D("3"))])
        self.assertEqual(self.lista.componentes.get().cantidad, D("3"))
        self.liberada()
        with self.assertRaisesMessage(ValidationError, "saca una versión nueva"):
            servicios.editar_lista(self.lista, self.jefa, notas="otra")

    def test_un_borrador_por_producto(self):
        servicios.nueva_version(self.lista, self.jefa)
        with self.assertRaisesMessage(ValidationError, "ya está en borrador"):
            servicios.nueva_version(self.lista, self.jefa)

    def test_reglas_de_componentes(self):
        casos = [
            ([], "al menos un componente"),
            ([DatosComponente(self.mesa, D("1"))], "sí mismo"),
            ([DatosComponente(self.tabla, D("1")), DatosComponente(self.tabla, D("2"))], "dos veces"),
            ([DatosComponente(self.flete, D("1"))], "no lleva inventario"),
            ([DatosComponente(self.tabla, D("0"))], "mayor que cero"),
            ([DatosComponente(self.tabla, D("1"), D("-1"))], "negativa"),
        ]
        for componentes, mensaje in casos:
            with self.subTest(mensaje), self.assertRaisesMessage(ValidationError, mensaje):
                servicios.crear_lista(self.jefa, self.mesa, componentes)

    def test_congelar_al_liberar_ignora_cambios_posteriores(self):
        orden = self.liberada()
        self.assertEqual(orden.lista, self.lista)
        self.assertEqual(self.material(orden, self.tornillo).requerido, D("44"))
        nueva = servicios.nueva_version(self.lista, self.jefa)
        servicios.editar_lista(nueva, self.jefa, componentes=[DatosComponente(self.tabla, D("9"))])
        servicios.publicar_lista(nueva, self.jefa)
        Producto.objects.filter(pk=self.tabla.pk).update(costo=D("999"))
        orden.refresh_from_db()
        self.assertEqual(orden.lista, self.lista)
        material = self.material(orden, self.tabla)
        self.assertEqual((material.requerido, material.costo_estandar), (D("20"), D("50")))

    def test_sin_lista_vigente_no_se_libera(self):
        servicios.retirar_lista(self.lista, self.jefa, "ya no")
        with self.assertRaisesMessage(ValidationError, "no tiene lista de materiales vigente"):
            self.liberada()


class OrdenTests(Base):
    def test_folio_op_y_almacen_por_defecto(self):
        orden = servicios.crear_orden(self.jefa, self.mesa, D("1"))
        self.assertTrue(orden.folio.startswith("OP-"))
        self.assertEqual((orden.almacen_materiales, orden.almacen_destino), (self.bodega, self.bodega))
        self.assertEqual(orden.estado, EstadoOrden.BORRADOR)

    def test_liberada_ya_no_cambia_lo_congelado(self):
        orden = self.liberada()
        with self.assertRaisesMessage(ValidationError, "Ya no cambia"):
            servicios.editar_orden(orden, self.jefa, {"cantidad": D("3")})
        servicios.editar_orden(orden, self.jefa, {"notas": " urge "})
        orden.refresh_from_db()
        self.assertEqual(orden.notas, "urge")

    def test_liberar_pone_la_primera_etapa_activa(self):
        primera = Etapa.objects.filter(activa=True).first()
        self.assertEqual(self.liberada().etapa, primera)

    def test_no_se_desactiva_una_etapa_con_ordenes_en_piso(self):
        orden = self.liberada()
        with self.assertRaisesMessage(ValidationError, "órdenes en piso"):
            servicios.guardar_etapa(self.jefa, {"activa": False}, orden.etapa)

    def test_no_produce_servicio(self):
        with self.assertRaisesMessage(ValidationError, "no lleva inventario"):
            servicios.crear_orden(self.jefa, self.flete, D("1"))


class FaltantesTests(Base):
    def fila(self, orden, producto):
        return next(f for f in consultas.faltantes(orden) if f.producto == producto)

    def test_antes_de_liberar_lee_la_lista_vigente(self):
        fila = self.fila(self.orden("60"), self.tabla)
        self.assertEqual((fila.requerido, fila.disponible, fila.faltante), (D("120"), D("100"), D("20")))

    def test_sin_lista_no_hay_filas(self):
        orden = servicios.crear_orden(self.jefa, self.tabla, D("1"))
        self.assertEqual(consultas.faltantes(orden), [])

    def test_lo_apartado_por_otro_documento_cuenta_como_faltante(self):
        ajena = self.liberada("40")  # requiere 80 tablas
        servicios.reservar_materiales(ajena, self.jefa)
        orden = self.liberada("15")  # requiere 30; quedan 20 libres
        fila = self.fila(orden, self.tabla)
        self.assertEqual((fila.existencia, fila.disponible, fila.faltante), (D("100"), D("20"), D("10")))

    def test_lo_apartado_por_ella_misma_no_cuenta(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        fila = self.fila(orden, self.tabla)
        self.assertEqual((fila.reservado, fila.faltante), (D("20"), D("0")))

    def test_baja_con_lo_consumido(self):
        orden = self.liberada("60")
        self.consumir(orden, self.tabla, "50")
        fila = self.fila(orden, self.tabla)
        self.assertEqual((fila.salido, fila.pendiente, fila.faltante), (D("50"), D("70"), D("20")))

    def test_otro_almacen_no_ayuda(self):
        orden = self.liberada(almacen_materiales=self.terminado)
        self.assertEqual(self.fila(orden, self.tabla).faltante, D("20"))


class ReservaTests(Base):
    def test_todo_o_nada(self):
        orden = self.liberada("60")  # 120 tablas, hay 100
        with self.assertRaises(SinExistencia):
            servicios.reservar_materiales(orden, self.jefa)
        self.assertEqual(consultas.reservado_de(orden), {})
        self.assertEqual(inventario.disponible(self.tornillo, self.bodega), D("200"))

    def test_parcial_aparta_lo_que_hay_y_repetir_no_duplica(self):
        orden = self.liberada("60")
        hecho = servicios.reservar_materiales(orden, self.jefa, parcial=True)
        self.assertEqual(hecho["reservado"]["T-1"], D("100"))
        self.assertEqual(hecho["faltante"], {"T-1": D("20"), "R-1": D("64")})
        repetido = servicios.reservar_materiales(orden, self.jefa, parcial=True)
        self.assertEqual(repetido["reservado"], {})
        self.assertEqual(inventario.disponible(self.tabla, self.bodega), D("0"))
        self.assertLibroCuadra()

    def test_consumir_baja_la_reserva_propia(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        self.consumir(orden, self.tabla, "5")
        self.assertEqual(consultas.reservado_de(orden)[self.tabla.pk], D("15"))
        self.assertLibroCuadra()

    def test_soltar_libera_sin_mover_existencias(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        self.assertEqual(servicios.soltar_reservas(orden, self.jefa), D("64"))
        self.assertEqual(inventario.disponible(self.tabla, self.bodega), D("100"))
        self.assertEqual(self.existencia(self.tabla, self.bodega), D("100"))


class ConsumoTests(Base):
    def test_salida_al_promedio_y_pasa_a_en_proceso(self):
        orden = self.liberada()
        consumo = self.consumir(orden, self.tabla, "8")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.EN_PROCESO)
        self.assertIsNotNone(orden.iniciada_en)
        self.assertEqual((consumo.costo_unitario, consumo.importe), (D("60"), D("480")))
        self.assertEqual(consumo.movimiento.referencia, orden)
        self.assertEqual(self.existencia(self.tabla, self.bodega), D("92"))

    def test_consumo_que_no_alcanza_no_saca_nada(self):
        orden = self.liberada("60")
        partidas = [
            DatosConsumo(self.material(orden, self.tornillo), D("10")),
            DatosConsumo(self.material(orden, self.tabla), D("101")),
        ]
        antes = Movimiento.objects.count()
        with self.assertRaises(SinExistencia):
            servicios.consumir(orden, self.jefa, partidas)
        self.assertEqual(Movimiento.objects.count(), antes)
        self.assertEqual(self.existencia(self.tornillo, self.bodega), D("200"))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.LIBERADA)

    def test_no_toma_lo_apartado_por_otro(self):
        ajena = self.liberada("45")  # 90 tablas
        servicios.reservar_materiales(ajena, self.jefa)
        orden = self.liberada("10")
        with self.assertRaises(SinExistencia):
            self.consumir(orden, self.tabla, "20")
        self.consumir(orden, self.tabla, "10")

    def test_parcial_acumula_y_lo_de_mas_pide_merma(self):
        orden = self.liberada()
        self.consumir(orden, self.tabla, "12")
        self.consumir(orden, self.tabla, "8")
        material = self.material(orden, self.tabla)
        self.assertEqual((material.consumido, material.pendiente), (D("20"), D("0")))
        with self.assertRaisesMessage(ValidationError, "como merma"):
            self.consumir(orden, self.tabla, "1")
        self.consumir(orden, self.tabla, "3", es_merma=True)
        material = self.material(orden, self.tabla)
        self.assertEqual((material.consumido, material.merma_real, material.importe), (D("20"), D("3"), D("1380")))
        self.assertLibroCuadra()

    def test_renglones_del_mismo_material_en_un_lote_no_pasan_el_tope(self):
        orden = self.liberada()
        material = self.material(orden, self.tabla)
        with self.assertRaisesMessage(ValidationError, "como merma"):
            servicios.consumir(orden, self.jefa, [DatosConsumo(material, D("15")), DatosConsumo(material, D("6"))])

    def test_material_de_otra_orden(self):
        orden, otra = self.liberada(), self.liberada()
        with self.assertRaisesMessage(ValidationError, "no es de esta orden"):
            servicios.consumir(orden, self.jefa, [DatosConsumo(self.material(otra, self.tabla), D("1"))])

    def test_borrador_no_consume(self):
        orden = self.orden()
        material = MaterialOrden(pk=999)
        with self.assertRaisesMessage(ValidationError, "está borrador"):
            servicios.consumir(orden, self.jefa, [DatosConsumo(material, D("1"))])

    def test_revertir_devuelve_al_almacen_y_deja_de_contar(self):
        orden = self.liberada()
        consumo = self.consumir(orden, self.tabla, "8")
        servicios.revertir_consumo(consumo, self.jefa, "Se capturó mal")
        self.assertEqual(self.existencia(self.tabla, self.bodega), D("100"))
        self.assertEqual(self.material(orden, self.tabla).consumido, D("0"))
        with self.assertRaisesMessage(ValidationError, "ya se revirtió"):
            servicios.revertir_consumo(consumo, self.jefa, "otra vez")
        self.assertLibroCuadra()

    def test_inventario_no_revierte_suelto_un_movimiento_de_la_orden(self):
        orden = self.liberada()
        consumo = self.consumir(orden, self.tabla, "8")
        with self.assertRaisesMessage(ValidationError, f"es de la orden {orden.folio}"):
            inventario.revertir(consumo.movimiento, self.jefa, "por fuera")


class AvanceTests(Base):
    def consumir_todo(self, orden):
        self.consumir(orden, self.tabla, "20")  # 1,200 a 60
        self.consumir(orden, self.tornillo, "44")  # 132 a 3

    def test_sin_consumo_no_entra_sin_costo(self):
        with self.assertRaisesMessage(ValidationError, "entraría sin costo"):
            servicios.registrar_avance(self.liberada(), self.jefa, D("1"))

    def test_costo_dorado_de_toda_la_orden(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        avance = servicios.registrar_avance(orden, self.jefa, D("10"))
        self.assertEqual((avance.importe, avance.costo_unitario), (D("1332"), D("133.2")))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.TERMINADA)
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("10"))
        costos = consultas.costos_de(orden)
        self.assertEqual((costos.estandar_total, costos.real, costos.sin_absorber), (D("1088"), D("1332"), D("0")))
        self.assertEqual((costos.variacion.diferencia, costos.variacion.fraccion), (D("244"), D("0.2243")))
        self.assertEqual(inventario.Existencia.objects.get(producto=self.mesa, almacen=self.terminado).costo_promedio,
                         D("133.2"))  # fmt: skip
        self.assertLibroCuadra()

    def test_parcial_acumulada_con_costo_proporcional(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        primero = servicios.registrar_avance(orden, self.jefa, D("4"))
        self.assertEqual((primero.importe, primero.costo_unitario), (D("532.8"), D("133.2")))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.EN_PROCESO)
        self.assertEqual(orden.producido, D("4"))
        self.assertEqual(consultas.costos_de(orden).sin_absorber, D("799.2"))
        ultimo = servicios.registrar_avance(orden, self.jefa, D("6"))
        self.assertEqual((ultimo.importe, ultimo.costo_unitario), (D("799.2"), D("133.2")))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.TERMINADA)
        self.assertEqual(consultas.costos_de(orden).absorbido, D("1332"))
        self.assertLibroCuadra()

    def test_consumo_y_avance_por_tandas_cobran_lo_de_cada_tanda(self):
        orden = self.liberada()
        self.consumir(orden, self.tabla, "8")  # 480
        self.consumir(orden, self.tornillo, "17.6")  # 52.8
        primero = servicios.registrar_avance(orden, self.jefa, D("4"))
        self.assertEqual(primero.importe, D("532.8"))
        inventario.entrada(self.tabla, self.bodega, D("100"), D("90"), usuario=self.jefa)  # el promedio sube a 75.8 aprox.
        promedio = inventario.Existencia.objects.get(producto=self.tabla, almacen=self.bodega).costo_promedio
        self.consumir(orden, self.tabla, "12")
        self.consumir(orden, self.tornillo, "26.4")
        ultimo = servicios.registrar_avance(orden, self.jefa, D("6"))
        self.assertEqual(ultimo.importe, promedio * 12 + D("79.2"))
        self.assertEqual(consultas.costos_de(orden).sin_absorber, D("0"))
        self.assertLibroCuadra()

    def test_el_exceso_con_merma_entra_al_costo_final(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        self.consumir(orden, self.tabla, "2", es_merma=True)  # 120 más
        avance = servicios.registrar_avance(orden, self.jefa, D("10"))
        self.assertEqual(avance.costo_unitario, D("145.2"))

    def test_terminar_con_avance_final_antes_de_llegar(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        avance = servicios.registrar_avance(orden, self.jefa, D("8"), terminar=True)
        self.assertEqual((avance.importe, avance.costo_unitario), (D("1332"), D("166.5")))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.TERMINADA)

    def test_terminar_en_corto_deja_lo_no_absorbido_como_variacion(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        servicios.reservar_materiales(orden, self.jefa)
        servicios.registrar_avance(orden, self.jefa, D("4"))
        servicios.terminar(orden, self.jefa)
        orden.refresh_from_db()
        costos = consultas.costos_de(orden)
        self.assertEqual((orden.estado, costos.sin_absorber), (EstadoOrden.TERMINADA, D("799.2")))
        self.assertEqual(costos.variacion.estandar, D("435.2"))
        self.assertEqual(consultas.reservado_de(orden), {})

    def test_terminar_sin_producir_se_niega(self):
        with self.assertRaisesMessage(ValidationError, "No ha producido nada"):
            servicios.terminar(self.liberada(), self.jefa)

    def test_terminar_libera_lo_apartado_de_mas(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        self.consumir(orden, self.tabla, "20")
        servicios.registrar_avance(orden, self.jefa, D("10"))
        self.assertFalse(Reserva.objects.filter(activa=True).exists())
        self.assertLibroCuadra()

    def test_revertir_avance_devuelve_el_costo_a_la_bolsa(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        avance = servicios.registrar_avance(orden, self.jefa, D("4"))
        servicios.revertir_avance(avance, self.jefa, "Se capturó de más")
        orden.refresh_from_db()
        self.assertEqual(orden.producido, D("0"))
        self.assertEqual(consultas.costos_de(orden).sin_absorber, D("1332"))
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("0"))
        again = servicios.registrar_avance(orden, self.jefa, D("10"))
        self.assertEqual(again.costo_unitario, D("133.2"))
        self.assertLibroCuadra()

    def test_consumo_ya_absorbido_no_se_revierte_sin_el_avance(self):
        orden = self.liberada()
        consumo = self.consumir(orden, self.tabla, "20")
        avance = servicios.registrar_avance(orden, self.jefa, D("5"))
        with self.assertRaisesMessage(ValidationError, "revierte el avance primero"):
            servicios.revertir_consumo(consumo, self.jefa, "mal")
        servicios.revertir_avance(avance, self.jefa, "mal")
        servicios.revertir_consumo(consumo, self.jefa, "mal")
        self.assertLibroCuadra()

    def test_una_orden_terminada_no_revierte_avances(self):
        orden = self.liberada()
        self.consumir_todo(orden)
        avance = servicios.registrar_avance(orden, self.jefa, D("10"))
        with self.assertRaisesMessage(ValidationError, "está terminada"):
            servicios.revertir_avance(avance, self.jefa, "mal")


class CancelacionTests(Base):
    def test_borrador_sin_movimientos(self):
        orden = self.orden()
        antes = Movimiento.objects.count()
        servicios.cancelar(orden, self.jefa, "Ya no")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.CANCELADA)
        self.assertEqual(Movimiento.objects.count(), antes)

    def test_motivo_obligatorio(self):
        with self.assertRaisesMessage(ValidationError, "por qué se cancela"):
            servicios.cancelar(self.liberada(), self.jefa, "  ")

    def test_reversos_de_todo_el_libro_cuadra_y_nada_se_borra(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        consumo = self.consumir(orden, self.tabla, "12")
        merma = self.consumir(orden, self.tornillo, "5", es_merma=True)
        avance = servicios.registrar_avance(orden, self.jefa, D("3"))
        antes = Movimiento.objects.count()
        servicios.cancelar(orden, self.jefa, "El cliente desistió")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.CANCELADA)
        self.assertEqual(orden.motivo_cancelacion, "El cliente desistió")
        self.assertEqual(Movimiento.objects.count(), antes + 3)
        for fila in (consumo, merma, avance):
            fila.refresh_from_db()
            self.assertEqual(fila.reverso.revierte, fila.movimiento)
        self.assertEqual(self.existencia(self.tabla, self.bodega), D("100"))
        self.assertEqual(self.existencia(self.tornillo, self.bodega), D("200"))
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("0"))
        self.assertFalse(Reserva.objects.filter(activa=True).exists())
        self.assertEqual(inventario.disponible(self.tabla, self.bodega), D("100"))
        self.assertEqual(self.material(orden, self.tabla).consumido, D("0"))
        self.assertLibroCuadra()
        self.assertEqual(historial(orden).first().evento, "estado")

    def test_terminada_tambien_se_cancela(self):
        orden = self.liberada()
        self.consumir(orden, self.tabla, "20")
        servicios.registrar_avance(orden, self.jefa, D("10"))
        servicios.cancelar(orden, self.jefa, "Salió defectuosa")
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("0"))
        self.assertLibroCuadra()

    def test_si_el_producto_ya_salio_no_se_cancela_nada(self):
        orden = self.liberada()
        self.consumir(orden, self.tabla, "20")
        servicios.registrar_avance(orden, self.jefa, D("10"))
        inventario.salida(self.mesa, self.terminado, D("7"), usuario=self.jefa)
        antes = Movimiento.objects.count()
        with self.assertRaises(SinExistencia):
            servicios.cancelar(orden, self.jefa, "Tarde")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.TERMINADA)
        self.assertEqual(Movimiento.objects.count(), antes)
        self.assertLibroCuadra()

    def test_no_se_cancela_dos_veces(self):
        orden = self.liberada()
        servicios.cancelar(orden, self.jefa, "Ya no")
        with self.assertRaisesMessage(ValidationError, "ya está cancelada"):
            servicios.cancelar(orden, self.jefa, "Otra vez")


class ConsultasTests(Base):
    def test_retrasos_abiertas_y_terminadas_tarde(self):
        hoy = timezone.localdate()
        vencida = self.liberada(fecha_compromiso=hoy - timedelta(days=5))
        self.orden(fecha_compromiso=hoy + timedelta(days=5))
        a_tiempo = self.liberada(fecha_compromiso=hoy)
        cancelada = self.liberada(fecha_compromiso=hoy - timedelta(days=9))
        servicios.cancelar(cancelada, self.jefa, "Ya no")
        tarde = self.liberada(fecha_compromiso=hoy - timedelta(days=3))
        self.consumir(tarde, self.tabla, "20")
        servicios.registrar_avance(tarde, self.jefa, D("10"))
        filas, _, _ = consultas.retrasos(self.jefa, {})
        self.assertEqual([o.pk for o in filas], [vencida.pk, tarde.pk])
        self.assertEqual([o.dias_retraso for o in filas], [5, 3])
        self.assertNotIn(a_tiempo.pk, [o.pk for o in filas])

    def test_retrasos_por_periodo_de_compromiso(self):
        hoy = timezone.localdate()
        self.liberada(fecha_compromiso=hoy - timedelta(days=400))
        ayer = hoy - timedelta(days=1)
        reciente = self.liberada(fecha_compromiso=ayer)
        filas, _, _ = consultas.retrasos(self.jefa, {"periodo": "rango", "desde": ayer.isoformat(), "hasta": ayer.isoformat()})
        self.assertEqual([o.pk for o in filas], [reciente.pk])

    def test_variacion_por_mes_y_rango(self):
        orden = self.liberada()
        self.consumir(orden, self.tabla, "20")
        self.consumir(orden, self.tornillo, "44")
        servicios.registrar_avance(orden, self.jefa, D("10"))
        filas, totales, _, _ = consultas.variacion_de_costo(self.jefa, {})
        self.assertEqual([f.orden.pk for f in filas], [orden.pk])
        self.assertEqual((totales["estandar"], totales["real"], totales["diferencia"]), (D("1088"), D("1332"), D("244")))
        hoy = timezone.localdate()
        mes = {"periodo": "mes", "mes": str(hoy.month), "anio": str(hoy.year)}
        self.assertEqual(len(consultas.variacion_de_costo(self.jefa, mes)[0]), 1)
        viejo = {"periodo": "rango", "desde": "2020-01-01", "hasta": "2020-01-31"}
        self.assertEqual(consultas.variacion_de_costo(self.jefa, viejo)[0], [])

    def test_variacion_ignora_abiertas_y_canceladas(self):
        self.liberada()
        cancelada = self.liberada()
        self.consumir(cancelada, self.tabla, "20")
        servicios.registrar_avance(cancelada, self.jefa, D("10"))
        servicios.cancelar(cancelada, self.jefa, "Ya no")
        self.assertEqual(consultas.variacion_de_costo(self.jefa, {})[0], [])


class DosOrganizacionesTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.norte = Organizacion.objects.create(nombre="Norte", prefijo_folios="NOR")
        cls.sur = Organizacion.objects.create(nombre="Sur", prefijo_folios="SUR")
        Membresia.objects.create(usuario=cls.operador, organizacion=cls.norte)
        Membresia.objects.create(usuario=cls.otro, organizacion=cls.sur)
        Membresia.objects.create(usuario=cls.jefa, organizacion=cls.norte)
        Membresia.objects.create(usuario=cls.jefa, organizacion=cls.sur)

    def en(self, organizacion, usuario=None):
        with contexto.usar(organizacion=organizacion.pk):
            return servicios.crear_orden(usuario or self.jefa, self.mesa, D("1"), almacen_materiales=self.bodega,
                                         almacen_destino=self.terminado)  # fmt: skip

    def test_serie_propia_por_organizacion(self):
        norte, sur = self.en(self.norte), self.en(self.sur)
        self.assertTrue(norte.folio.startswith("NOR-OP-"))
        self.assertTrue(sur.folio.startswith("SUR-OP-"))
        self.assertEqual((norte.organizacion, sur.organizacion), (self.norte, self.sur))

    def test_sin_activa_con_varias_pide_elegir(self):
        with self.assertRaisesMessage(ValidationError, "Elige con qué organización"):
            servicios.crear_orden(self.jefa, self.mesa, D("1"))

    def test_cada_quien_ve_lo_suyo(self):
        norte, sur = self.en(self.norte), self.en(self.sur)
        self.assertEqual(list(consultas.visibles(self.operador)), [norte])
        self.assertEqual(list(consultas.visibles(self.otro)), [sur])
        with contexto.usar(organizacion=self.sur.pk):
            self.assertEqual(list(consultas.visibles(self.jefa)), [sur])

    def _venta(self, organizacion):
        cliente = contactos.crear(self.jefa, {"tipo": "empresa", "nombre": "Cliente"})
        partida = DatosPartida(producto=self.mesa, cantidad=D("1"), precio_unitario=D("900"))
        return ventas.guardar_borrador(None, self.jefa, {"cliente": cliente}, [partida], organizacion=organizacion)

    def test_la_venta_de_origen_fija_la_organizacion_y_no_se_mezcla(self):
        venta = self._venta(self.sur)
        orden = servicios.crear_orden(self.jefa, self.mesa, D("1"), venta=venta)
        self.assertEqual(orden.organizacion, self.sur)
        with contexto.usar(organizacion=self.norte.pk), self.assertRaises(ValidationError):
            servicios.crear_orden(self.jefa, self.mesa, D("1"), venta=venta)
        self.assertEqual(OrdenProduccion.objects.count(), 1)

    def test_producir_en_dos_organizaciones_comparte_almacen_y_cuadra(self):
        norte, sur = self.en(self.norte), self.en(self.sur)
        for orden in (norte, sur):
            servicios.liberar(orden, self.jefa)
            self.consumir(orden, self.tabla, "2")
            servicios.registrar_avance(orden, self.jefa, D("1"))
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("2"))
        self.assertLibroCuadra()
