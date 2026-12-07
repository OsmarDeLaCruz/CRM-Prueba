"""djangom.proyectos: casos dorados del saldo, reglas de las horas, alcance por fila, consultas y aviso.

Origen de las reglas: un CRM en uso (bolsa de horas por proyecto, recarga como paquete, no facturables no consumen, horas
anteriores al primer paquete no cuentan, aviso desde el 80 %). Vigencia, traslapes y anulación son nuevos: en incubación.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import Http404
from django.test import SimpleTestCase, override_settings

from djangom import permisos
from djangom.acciones.models import Evento as EventoOutbox
from djangom.auditoria import historial
from djangom.proyectos import consultas, saldos, servicios
from djangom.proyectos.models import PaqueteHoras, Proyecto, RegistroHoras
from tests.proyectos_base import HOY, Base, h


@dataclass
class P:
    pk: int
    horas: Decimal
    inicio: date
    vence: date | None = None


def paquete(pk, horas, inicio, vence=None):
    return P(pk, h(horas), inicio, vence)


def cargo(fecha, horas):
    return (fecha, h(horas))


ENE1 = date(2026, 1, 1)
ENE31 = date(2026, 1, 31)
FEB1 = date(2026, 2, 1)
FEB28 = date(2026, 2, 28)
MAR1 = date(2026, 3, 1)
JUN30 = date(2026, 6, 30)


class SaldoDorado(SimpleTestCase):
    def cuenta(self, s, **esperado):
        obtenido = {k: getattr(s, k) for k in esperado}
        convertidos = {k: h(v) if isinstance(obtenido[k], Decimal) else v for k, v in esperado.items()}
        self.assertEqual(obtenido, convertidos)
        cubiertas = s.consumidas - s.excedidas
        self.assertEqual(s.contratadas, cubiertas + s.disponibles + s.vencidas, "identidad del saldo")
        self.assertFalse(s.disponibles > 0 and s.excedidas > 0, "disponibles y excedidas a la vez")

    def test_sin_paquetes_nada_consume(self):
        s = saldos.calcular([], [cargo(ENE1, "3")], HOY)
        self.cuenta(s, contratadas="0", consumidas="0", disponibles="0", excedidas="0", antes_de_contratar="3",
                    tono="neutro")  # fmt: skip

    def test_consumo_simple(self):
        s = saldos.calcular([paquete(1, "40", ENE1)], [cargo(FEB1, "1.50"), cargo(MAR1, "8.25")], HOY)
        self.cuenta(s, contratadas="40", consumidas="9.75", disponibles="30.25", saldo="30.25", porcentaje=24,
                    tono="bien")  # fmt: skip

    def test_decimales_exactos(self):
        s = saldos.calcular([paquete(1, "0.30", ENE1)], [cargo(FEB1, "0.10"), cargo(FEB1, "0.20")], HOY)
        self.cuenta(s, consumidas="0.30", disponibles="0.00", excedidas="0")

    def test_horas_antes_del_primer_paquete_no_consumen(self):
        s = saldos.calcular([paquete(1, "10", FEB1)], [cargo(ENE31, "5"), cargo(FEB1, "2")], HOY)
        self.cuenta(s, antes_de_contratar="5", consumidas="2", disponibles="8")

    def test_umbral_exacto_del_aviso(self):
        debajo = saldos.calcular([paquete(1, "10", ENE1)], [cargo(FEB1, "7.99")], HOY)
        self.cuenta(debajo, tono="bien", estado="Con horas", por_agotarse=False, porcentaje=79)
        justo = saldos.calcular([paquete(1, "10", ENE1)], [cargo(FEB1, "8")], HOY)
        self.cuenta(justo, tono="aviso", estado="Por agotarse", por_agotarse=True, porcentaje=80)
        otro = saldos.calcular([paquete(1, "10", ENE1)], [cargo(FEB1, "5")], HOY, aviso_desde=50)
        self.cuenta(otro, tono="aviso")

    def test_agotado_sin_exceso_sigue_en_aviso(self):
        s = saldos.calcular([paquete(1, "10", ENE1)], [cargo(FEB1, "10")], HOY)
        self.cuenta(s, disponibles="0", excedidas="0", tono="aviso", porcentaje=100)

    def test_exceso(self):
        s = saldos.calcular([paquete(1, "10", ENE1)], [cargo(FEB1, "12.50")], HOY)
        self.cuenta(s, contratadas="10", consumidas="12.50", disponibles="0", excedidas="2.50", saldo="-2.50",
                    tono="error", estado="Excedida", porcentaje=125, por_agotarse=True)  # fmt: skip

    def test_recarga_absorbe_el_exceso(self):
        paquetes = [paquete(1, "10", ENE1), paquete(2, "20", MAR1)]
        s = saldos.calcular(paquetes, [cargo(FEB1, "15")], HOY)
        self.cuenta(s, contratadas="30", consumidas="15", disponibles="15", excedidas="0", tono="bien")
        self.assertEqual([p.consumidas for p in s.paquetes], [h("10"), h("5")])

    def test_el_exceso_no_se_absorbe_antes_de_que_empiece_la_recarga(self):
        paquetes = [paquete(1, "10", ENE1), paquete(2, "20", MAR1)]
        s = saldos.calcular(paquetes, [cargo(ENE31, "15")], FEB28)
        self.cuenta(s, contratadas="10", excedidas="5", por_iniciar="20", disponibles="0")
        self.assertEqual(s.paquetes[1].estado, saldos.POR_INICIAR)

    def test_vencimiento_inclusivo_y_perdida(self):
        paquetes = [paquete(1, "10", ENE1, ENE31)]
        el_dia = saldos.calcular(paquetes, [cargo(ENE31, "4")], ENE31)
        self.cuenta(el_dia, disponibles="6", vencidas="0", tono="bien")
        al_otro_dia = saldos.calcular(paquetes, [cargo(ENE31, "4")], FEB1)
        self.cuenta(al_otro_dia, disponibles="0", vencidas="6", contratadas="10", consumidas="4", tono="neutro")
        self.assertEqual(al_otro_dia.paquetes[0].estado, saldos.VENCIDO)

    def test_horas_despues_del_vencimiento_son_exceso(self):
        s = saldos.calcular([paquete(1, "10", ENE1, ENE31)], [cargo(FEB1, "3")], HOY)
        self.cuenta(s, consumidas="3", excedidas="3", vencidas="10", disponibles="0", tono="error")

    def test_traslape_gasta_primero_el_que_vence_antes(self):
        largo = paquete(1, "10", ENE1, JUN30)
        corto = paquete(2, "10", ENE1, FEB28)
        sin_vence = paquete(3, "10", ENE1)
        s = saldos.calcular([sin_vence, largo, corto], [cargo(FEB1, "12")], FEB1)
        self.cuenta(s, contratadas="30", consumidas="12", disponibles="18", porcentaje=40)
        self.assertEqual({p.id: p.consumidas for p in s.paquetes}, {1: h("2"), 2: h("10"), 3: h("0")})

    def test_traslape_no_pierde_horas_por_el_orden_de_alta(self):
        """Con el orden de alta (primero el largo) se perderían 10 h al vencer el corto; así solo sobra del largo."""
        largo = paquete(1, "10", ENE1, JUN30)
        corto = paquete(2, "10", FEB1, FEB28)
        s = saldos.calcular([largo, corto], [cargo(FEB1, "10")], MAR1)
        self.cuenta(s, consumidas="10", vencidas="0", disponibles="10")

    def test_cargo_repartido_entre_vigentes_y_exceso(self):
        s = saldos.calcular([paquete(1, "2", ENE1, FEB28), paquete(2, "3", FEB1)], [cargo(FEB1, "7")], FEB1)
        self.cuenta(s, consumidas="7", excedidas="2", disponibles="0")

    def test_paquete_vencido_no_cubre_lo_de_despues_aunque_le_sobre(self):
        s = saldos.calcular([paquete(1, "10", ENE1, ENE31), paquete(2, "1", FEB1)], [cargo(FEB1, "3")], HOY)
        self.cuenta(s, vencidas="10", excedidas="2", disponibles="0", consumidas="3")

    def test_corte_ignora_cargos_futuros_al_dia_pedido(self):
        s = saldos.calcular([paquete(1, "10", ENE1)], [cargo(ENE31, "1"), cargo(MAR1, "2")], FEB1)
        self.cuenta(s, consumidas="1", disponibles="9")

    def test_orden_de_cargos_no_importa(self):
        paquetes = [paquete(1, "5", ENE1, ENE31), paquete(2, "5", FEB1)]
        cargos = [cargo(FEB1, "2"), cargo(ENE31, "6")]
        self.assertEqual(saldos.calcular(paquetes, cargos, HOY), saldos.calcular(paquetes, cargos[::-1], HOY))


class SaldoDeBase(Base):
    def test_cuenta_solo_lo_facturable_activo_y_no_anulado(self):
        p1 = self.paquete(horas="10")
        cancelado = self.paquete(horas="100")
        servicios.cancelar_paquete(cancelado, self.jefa, "Error de captura")
        self.horas(horas="2")
        self.horas(horas="3", facturable=False)
        anulada = self.horas(horas="4")
        servicios.anular_horas(anulada, self.beto, "Duplicada")
        s = consultas.saldo_de(self.p_norte)
        self.assertEqual((s.contratadas, s.consumidas, s.disponibles), (h("10"), h("2"), h("8")))
        self.assertEqual([x.id for x in s.paquetes], [p1.pk])

    def test_el_saldo_no_depende_de_quien_pregunta(self):
        self.paquete(horas="10")
        self.horas(usuario=self.beto, horas="2")
        self.horas(usuario=self.carla, horas="3")
        self.assertEqual(consultas.saldo_de(self.p_norte).consumidas, h("5"))

    def test_saldos_de_varios_con_dos_consultas(self):
        self.paquete(horas="10")
        self.paquete(self.p_sur, horas="20")
        self.horas(horas="1")
        with self.assertNumQueries(2):
            cuentas = consultas.saldos_de([self.p_norte, self.p_sur])
        self.assertEqual((cuentas[self.p_norte.pk].disponibles, cuentas[self.p_sur.pk].disponibles), (h("9"), h("20")))


class ReglasDeHoras(Base):
    def rechaza(self, campo, **kwargs):
        antes = RegistroHoras.objects.count()
        with self.assertRaises(ValidationError) as ctx:
            self.horas(**kwargs)
        self.assertIn(campo, ctx.exception.message_dict)
        self.assertEqual(RegistroHoras.objects.count(), antes)

    def test_cero_negativas_y_de_mas_se_rechazan(self):
        for valor in ("0", "0.00", "-1", "-0.25", "24.01", "1.234"):
            with self.subTest(valor):
                self.rechaza("horas", horas=valor)

    def test_la_base_tambien_las_rechaza(self):
        for valor in ("0", "-1", "24.5"):
            with self.subTest(valor), self.assertRaises(IntegrityError), transaction.atomic():
                RegistroHoras.objects.create(proyecto=self.p_norte, usuario=self.beto, horas=h(valor))

    def test_paquete_en_cero_o_vigencia_invertida(self):
        with self.assertRaises(ValidationError) as ctx:
            servicios.crear_paquete(self.p_norte, self.jefa, h("0"))
        self.assertIn("horas", ctx.exception.message_dict)
        with self.assertRaises(ValidationError):
            servicios.crear_paquete(self.p_norte, self.jefa, h("1"), inicio=FEB1, vence=ENE1)
        self.assertFalse(PaqueteHoras.objects.exists())

    def test_fecha_futura_y_proyecto_cerrado(self):
        self.rechaza("fecha", fecha=self.hoy + timedelta(days=1))
        servicios.cambiar_estado(self.p_norte, self.jefa, "cerrado")
        self.rechaza("proyecto")

    def test_solo_el_responsable_carga_a_otra_persona(self):
        r = self.horas(usuario=self.beto, persona=self.carla)
        self.assertEqual(r.usuario, self.carla)
        with self.assertRaises(ValidationError) as ctx:
            self.horas(usuario=self.carla, persona=self.beto)
        self.assertIn("persona", ctx.exception.message_dict)
        with self.assertRaises(ValidationError):
            self.horas(usuario=self.beto, persona=self.sin_rol)

    def test_corregir_deja_el_antes_el_despues_y_el_motivo(self):
        r = self.horas(horas="1")
        servicios.corregir_horas(r, self.beto, "Eran dos", {"horas": h("2"), "descripcion": "Junta"})
        r.refresh_from_db()
        self.assertEqual(r.horas, h("2"))
        ultimo = historial(r).first()
        self.assertEqual(ultimo.nota, "Eran dos")
        self.assertEqual(ultimo.usuario, self.beto)
        self.assertEqual(Decimal(ultimo.cambios["horas"][0]), h("1"))
        self.assertEqual(Decimal(ultimo.cambios["horas"][1]), h("2"))

    def test_corregir_exige_motivo_y_algun_cambio(self):
        r = self.horas(horas="1")
        with self.assertRaises(ValidationError):
            servicios.corregir_horas(r, self.beto, " ", {"horas": h("2")})
        with self.assertRaises(ValidationError):
            servicios.corregir_horas(r, self.beto, "Nada", {"horas": h("1")})
        with self.assertRaises(ValidationError):
            servicios.corregir_horas(r, self.beto, "Cero", {"horas": h("0")})
        r.refresh_from_db()
        self.assertEqual(r.horas, h("1"))

    def test_anular_no_borra_y_no_se_repite(self):
        r = self.horas()
        servicios.anular_horas(r, self.beto, "Duplicada")
        self.assertTrue(RegistroHoras.objects.get(pk=r.pk).anulado)
        self.assertEqual(historial(r).first().nota, "Duplicada")
        with self.assertRaises(ValidationError):
            servicios.anular_horas(r, self.beto, "Otra vez")
        with self.assertRaises(ValidationError):
            servicios.corregir_horas(r, self.beto, "Ya no", {"horas": h("2")})

    def test_lo_que_tiene_historia_no_se_borra(self):
        self.horas()
        self.paquete()
        with self.assertRaises(ProtectedError):
            self.p_norte.delete()
        with self.assertRaises(ProtectedError):
            self.norte.delete()

    def test_mover_a_otro_proyecto_recalcula_los_dos(self):
        self.paquete(horas="2")
        self.paquete(self.p_sur, horas="2")
        r = self.horas(horas="2")
        self.assertTrue(Proyecto.objects.get(pk=self.p_norte.pk).aviso_agotamiento)
        servicios.corregir_horas(r, self.jefa, "Otro proyecto", {"proyecto": self.p_sur})
        self.assertFalse(Proyecto.objects.get(pk=self.p_norte.pk).aviso_agotamiento)
        self.assertTrue(Proyecto.objects.get(pk=self.p_sur.pk).aviso_agotamiento)

    @override_settings(DJANGOM={"PROYECTOS_ESTADOS": [("vivo", "Vivo"), ("fin", "Fin")],
                                "PROYECTOS_ESTADOS_CERRADOS": ["fin"]})  # fmt: skip
    def test_estados_configurables(self):
        p = servicios.crear_proyecto(self.jefa, self.norte, "Otro")
        self.assertEqual(p.estado, "vivo")
        with self.assertRaises(ValidationError):
            servicios.cambiar_estado(p, self.jefa, "abierto")
        servicios.cambiar_estado(p, self.jefa, "fin")
        self.assertTrue(p.cerrado)
        self.assertEqual(historial(p).first().estado_valor, "fin")


class AlcanceTests(Base):
    def test_rol_limitado_ve_sus_proyectos(self):
        self.assertEqual(set(permisos.visibles(self.beto, Proyecto)), {self.p_norte})
        self.assertEqual(set(permisos.visibles(self.carla, Proyecto)), {self.p_norte})
        self.assertEqual(set(permisos.visibles(self.dani, Proyecto)), {self.p_sur})
        self.assertEqual(set(permisos.visibles(self.jefa, Proyecto)), {self.p_norte, self.p_sur})
        self.assertEqual(set(permisos.visibles(self.lectora, Proyecto)), set())
        self.assertEqual(set(permisos.visibles(self.sin_rol, Proyecto)), set())

    def test_lo_ajeno_es_404(self):
        with self.assertRaises(Http404):
            permisos.obtener(self.beto, Proyecto, pk=self.p_sur.pk)
        paquete = self.paquete(self.p_sur)
        with self.assertRaises(Http404):
            permisos.obtener(self.beto, PaqueteHoras, pk=paquete.pk)
        r = self.horas(self.p_sur, self.dani)
        with self.assertRaises(Http404):
            permisos.obtener(self.beto, RegistroHoras, pk=r.pk)

    def test_ve_sus_horas_y_las_de_lo_que_lleva(self):
        de_beto = self.horas(usuario=self.beto)
        de_carla = self.horas(usuario=self.carla)
        self.assertEqual(set(permisos.visibles(self.carla, RegistroHoras)), {de_carla})
        self.assertEqual(set(permisos.visibles(self.beto, RegistroHoras)), {de_beto, de_carla})
        self.assertEqual(set(permisos.visibles(self.dani, RegistroHoras)), set())

    def test_tener_horas_da_el_proyecto_sin_repetir_filas(self):
        self.horas(self.p_sur, self.dani, persona=self.lectora)
        self.horas(self.p_sur, self.dani, persona=self.lectora)
        self.assertEqual(list(permisos.visibles(self.lectora, Proyecto)), [self.p_sur])

    @override_settings(DJANGOM={"PROYECTOS_ALCANCE_POR_PERSONA": False})
    def test_ajuste_para_ver_todo(self):
        self.assertEqual(permisos.visibles(self.beto, Proyecto).count(), 2)


class ConsultasTests(Base):
    def setUp(self):
        self.h1 = self.horas(usuario=self.beto, horas="2", fecha=date(2026, 1, 15))
        self.h2 = self.horas(usuario=self.carla, horas="3", fecha=date(2026, 1, 31), facturable=False)
        self.h3 = self.horas(usuario=self.beto, horas="4", fecha=date(2026, 2, 1))
        self.h4 = self.horas(self.p_sur, self.dani, horas="5", fecha=date(2026, 3, 10))
        self.anulada = self.horas(usuario=self.beto, horas="7", fecha=date(2026, 1, 20))
        servicios.anular_horas(self.anulada, self.beto, "Duplicada")

    def ids(self, usuario, **params):
        qs, _, _ = consultas.filtrar_horas(usuario, params)
        return set(qs.values_list("pk", flat=True))

    def test_filtro_de_mes_incluye_sus_orillas(self):
        self.assertEqual(self.ids(self.jefa, periodo="mes", mes="2026-01"), {self.h1.pk, self.h2.pk})
        self.assertEqual(self.ids(self.jefa, periodo="mes", mes="2026-02"), {self.h3.pk})

    def test_filtro_de_rango(self):
        rango = {"periodo": "rango", "desde": "2026-01-31", "hasta": "2026-02-01"}
        self.assertEqual(self.ids(self.jefa, **rango), {self.h2.pk, self.h3.pk})
        desde = {"periodo": "rango", "desde": "2026-02-01", "hasta": ""}
        self.assertEqual(self.ids(self.jefa, **desde), {self.h3.pk, self.h4.pk})

    def test_sin_periodo_es_este_mes(self):
        hoy = self.horas(usuario=self.beto, horas="1")
        self.assertEqual(self.ids(self.jefa), {hoy.pk})

    def test_filtros_y_alcance(self):
        anio = {"periodo": "anio", "anio": "2026"}
        self.assertEqual(self.ids(self.jefa, persona=self.carla.pk, **anio), {self.h2.pk})
        self.assertEqual(self.ids(self.jefa, proyecto=self.p_sur.pk, **anio), {self.h4.pk})
        self.assertEqual(self.ids(self.jefa, facturable="no", **anio), {self.h2.pk})
        self.assertIn(self.anulada.pk, self.ids(self.jefa, anuladas="1", **anio))
        self.assertEqual(self.ids(self.carla, **anio), {self.h2.pk})
        self.assertEqual(self.ids(self.carla, proyecto=self.p_sur.pk, **anio), set())

    def _por(self, usuario, agrupar):
        qs, _, _ = consultas.filtrar_horas(usuario, {"periodo": "anio", "anio": "2026"})
        return [(f["texto"], f["horas"], f["facturables"], f["no_facturables"]) for f in consultas.horas_por(qs, agrupar)]

    def test_horas_por_proyecto_persona_y_mes(self):
        self.assertEqual(self._por(self.jefa, "proyecto"), [
            ("Proyecto Norte", h("9"), h("6"), h("3")), ("Proyecto Sur", h("5"), h("5"), h("0")),
        ])  # fmt: skip
        self.assertEqual(self._por(self.jefa, "persona"), [
            ("Beto Uno", h("6"), h("6"), h("0")), ("Dani Tres", h("5"), h("5"), h("0")),
            ("Carla Dos", h("3"), h("0"), h("3")),
        ])  # fmt: skip
        self.assertEqual(self._por(self.jefa, "mes"), [
            ("enero 2026", h("5"), h("2"), h("3")), ("febrero 2026", h("4"), h("4"), h("0")),
            ("marzo 2026", h("5"), h("5"), h("0")),
        ])  # fmt: skip

    def test_agrupado_respeta_alcance_y_rechaza_otra_clave(self):
        self.assertEqual(self._por(self.carla, "proyecto"), [("Proyecto Norte", h("3"), h("0"), h("3"))])
        with self.assertRaises(ValueError):
            consultas.horas_por(RegistroHoras.objects.all(), "cliente")


class AvisoTests(Base):
    def eventos(self):
        return list(EventoOutbox.objects.filter(nombre=servicios.EVENTO_POR_AGOTARSE).order_by("pk"))

    def test_avisa_una_vez_al_cruzar_y_se_rearma_con_una_recarga(self):
        self.paquete(horas="10")
        self.horas(horas="7.99")
        self.assertEqual(self.eventos(), [])
        self.horas(horas="0.01")
        self.horas(horas="1")
        self.horas(horas="5")
        self.assertEqual(len(self.eventos()), 1)
        evento = self.eventos()[0]
        salida = evento.datos["salida"]
        self.assertEqual((evento.object_id, salida["proyecto"]), (str(self.p_norte.pk), self.p_norte.pk))
        self.assertEqual((salida["porcentaje"], salida["disponibles"]), (80, "2.00"))
        self.paquete(horas="50")
        self.p_norte.refresh_from_db()
        self.assertFalse(self.p_norte.aviso_agotamiento)
        self.horas(horas="24")
        self.horas(horas="24")
        self.assertEqual(len(self.eventos()), 2)

    def test_una_instancia_leida_antes_no_repite_el_evento(self):
        self.paquete(horas="1")
        vieja = Proyecto.objects.get(pk=self.p_norte.pk)
        self.horas(horas="1")
        servicios.registrar_horas(vieja, self.beto, self.hoy, h("1"))
        self.assertEqual(len(self.eventos()), 1)

    def test_una_regla_lo_recibe(self):
        from djangom.acciones.cuentas import crear_cuenta_de_servicio
        from djangom.automatizaciones import motor
        from djangom.automatizaciones.models import EjecucionDeRegla, Regla

        cuenta = crear_cuenta_de_servicio("avisos", "jefe")
        regla = Regla.objects.create(
            nombre="Avisar", activa=True, cuenta=cuenta, creada_por=self.jefa, disparador_tipo="evento",
            disparador_config={"evento": servicios.EVENTO_POR_AGOTARSE},
            pasos=[{"tipo": "accion", "accion": "proyectos.saldo", "datos": {"id": "{{evento.object_id}}"}}],
        )  # fmt: skip
        self.paquete(horas="1")
        self.horas(horas="1")
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=regla).count(), 1)

    def test_si_la_hora_se_revierte_el_evento_tambien(self):
        self.paquete(horas="1")
        try:
            with transaction.atomic():
                self.horas(horas="1")
                raise RuntimeError
        except RuntimeError:
            pass
        self.assertEqual(self.eventos(), [])

    def test_vencer_tambien_avisa_al_revisar(self):
        """Lo viejo ya se agotó y una recarga corta lo tapa: al vencer la recarga, cruza el umbral sin cargar horas."""
        self.paquete(horas="2", inicio=date(2020, 1, 1))
        self.horas(horas="2", fecha=date(2021, 1, 1))
        vence = self.hoy + timedelta(days=1)
        self.paquete(horas="10", inicio=self.hoy, vence=vence)
        self.assertEqual(len(self.eventos()), 1)
        self.assertEqual(servicios.revisar_avisos(self.jefa), [])
        pasado = vence + timedelta(days=1)
        self.assertEqual([p.pk for p in servicios.revisar_avisos(self.jefa, pasado)], [self.p_norte.pk])
        self.assertEqual(len(self.eventos()), 2)
        self.assertEqual(servicios.revisar_avisos(self.jefa, pasado), [])

    def test_por_agotarse_lista_lo_visible(self):
        self.paquete(horas="1")
        self.paquete(self.p_sur, horas="1")
        self.horas(horas="1")
        self.horas(self.p_sur, self.dani, horas="1")
        self.assertEqual({p for p, _ in consultas.por_agotarse(self.jefa)}, {self.p_norte, self.p_sur})
        self.assertEqual([p for p, _ in consultas.por_agotarse(self.beto)], [self.p_norte])
