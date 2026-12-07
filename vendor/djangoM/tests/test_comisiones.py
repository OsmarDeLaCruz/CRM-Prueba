"""djangom.comisiones: casos dorados, vigencia, reversa, cierre, recalcular dos veces, ajustes y marcar pagada.

Reglas sacadas de dos CRM en uso: vigencia sin solapes, gana la específica e idempotente del primero; el esquema de la persona
gana al general, cierre de un mes terminado y solo se paga lo confirmado, del segundo.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase
from django.utils import timezone

from djangom.auditoria.models import Registro
from djangom.comisiones import calculo, fuentes, servicios
from djangom.comisiones.models import Comision, PeriodoComision, TipoComision
from tests.comisiones_base import ENERO, FEBRERO, MARZO, Base, D


class DoradosTests(SimpleTestCase):
    def test_porcentaje(self):
        casos = [
            ("1000", "12.5", "125.00"),
            ("1234.56", "3.5", "43.21"),
            ("999.99", "12.3456", "123.45"),
            ("1", "0.5", "0.01"),  # 0.005 sube
            ("-1", "0.5", "-0.01"),  # y baja igual: una devolución da lo contrario
            ("-1234.56", "3.5", "-43.21"),
            ("0", "10", "0.00"),
            ("1000", "0", "0.00"),
            ("1000", "100", "1000.00"),
        ]
        for base, porcentaje, esperado in casos:
            with self.subTest(base=base, porcentaje=porcentaje):
                obtenido = calculo.monto_de(D(base), "porcentaje", porcentaje=D(porcentaje))
                self.assertEqual(obtenido, D(esperado))
                self.assertEqual(obtenido.as_tuple().exponent, -2)

    def test_monto_fijo(self):
        self.assertEqual(calculo.monto_de(D("100"), "monto", monto=D("250")), D("250.00"))
        self.assertEqual(calculo.monto_de(D("0"), "monto", monto=D("250")), D("0.00"))
        self.assertEqual(calculo.monto_de(D("-100"), "monto", monto=D("250")), D("0.00"))

    def test_monto_fijo_en_devolucion_total(self):
        """Decisión comisiones-monto-fijo-devolucion (2026-11-08): la devolución total descuenta lo que pagó de fijo cada
        base que deja sin efecto (la suma la da `Reglas.fijo_revertido`); la parcial (nada que revertir) no toca el fijo;
        una base positiva no descuenta nada aunque lo pida, y con base positiva el monto de la regla manda."""
        casos = [
            ("-100", "250", "-250.00"),
            ("-200", "550", "-550.00"),
            ("-100", "0", "0.00"),
            ("0", "250", "-250.00"),  # devolución total cuya base redondea a 0.00
            ("0", "0", "0.00"),
            ("100", "250", "250.00"),
        ]  # fmt: skip
        for base, revertido, esperado in casos:
            with self.subTest(base=base, revertido=revertido):
                obtenido = calculo.monto_de(D(base), "monto", monto=D("250"), fijo_revertido=D(revertido))
                self.assertEqual(obtenido, D(esperado))
                self.assertEqual(obtenido.as_tuple(), D(esperado).as_tuple())

    def test_una_base_con_float_no_entra(self):
        with self.assertRaises(TypeError):
            fuentes.Base("a", date(2025, 1, 1), 10.5, 1)


class ReglasTests(Base):
    def test_calcula_y_congela(self):
        self.regla("12.5")
        self.base(monto="1000")
        hecho = self.calcular()
        self.assertEqual((hecho["creadas"], hecho["reversas"], hecho["mes"]), (1, 0, "2025-01"))
        c = Comision.objects.get()
        self.assertEqual((c.base, c.porcentaje, c.monto, c.periodo, c.tipo),
                         (D("1000.00"), D("12.5000"), D("125.00"), ENERO, TipoComision.CALCULADA))  # fmt: skip

    def test_monto_fijo_por_base(self):
        self.regla_fija("250")
        self.base("a")
        self.base("b", monto="5")
        self.calcular()
        self.assertEqual(self.neto(), D("500.00"))

    def test_vigencia_por_la_fecha_de_la_base(self):
        self.regla("10", desde=date(2025, 1, 1), hasta=date(2025, 1, 31), nombre="Enero")
        self.regla("20", desde=date(2025, 2, 1), nombre="Febrero")
        self.base("ultimo-dia", fecha=date(2025, 1, 31))
        self.base("primer-dia", fecha=date(2025, 2, 1))
        self.calcular(ENERO)
        self.calcular(FEBRERO)
        self.assertEqual(Comision.objects.get(clave="ultimo-dia").monto, D("100.00"))
        self.assertEqual(Comision.objects.get(clave="primer-dia").monto, D("200.00"))

    def test_sin_regla_vigente_no_genera_y_lo_dice(self):
        self.regla("10", desde=date(2025, 2, 1))
        self.base("a")
        hecho = self.calcular()
        self.assertEqual((hecho["creadas"], hecho["sin_regla"], hecho["pendientes"]), (0, 1, ["a"]))
        self.assertFalse(Comision.objects.exists())

    def test_sin_comisionista_no_genera(self):
        self.regla()
        self.doble.bases.append(fuentes.Base("a", date(2025, 1, 15), D("10"), None))
        self.assertEqual(self.calcular()["sin_comisionista"], 1)

    def test_gana_la_mas_especifica(self):
        self.regla("1", nombre="General")
        self.regla("2", nombre="Fuente", fuente="prueba")
        self.regla("3", nombre="Categoría", categoria="x")
        self.regla("4", nombre="Persona", comisionista=self.ana)
        self.base("persona", monto="100", categoria="x")
        self.base("categoria", monto="100", categoria="x", persona=self.beto)
        self.base("fuente", monto="100", persona=self.beto)
        self.calcular()
        self.assertEqual(Comision.objects.get(clave="persona").regla.nombre, "Persona")
        self.assertEqual(Comision.objects.get(clave="categoria").regla.nombre, "Categoría")
        self.assertEqual(Comision.objects.get(clave="fuente").regla.nombre, "Fuente")

    def test_no_se_enciman_en_el_mismo_alcance(self):
        self.regla("10", desde=date(2025, 1, 1), hasta=date(2025, 1, 31))
        with self.assertRaises(ValidationError) as e:
            self.regla("20", desde=date(2025, 1, 31))
        self.assertIn("vigente_desde", e.exception.message_dict)
        self.regla("20", desde=date(2025, 2, 1))
        self.regla("30", desde=date(2025, 1, 1), comisionista=self.ana)  # otro alcance

    def test_validaciones_de_regla(self):
        with self.assertRaises(ValidationError):
            self.regla("101")
        with self.assertRaises(ValidationError):
            self.regla("10", desde=date(2025, 2, 1), hasta=date(2025, 1, 1))
        with self.assertRaises(ValidationError):
            servicios.crear_regla({"nombre": "Sin monto", "modo": "monto", "vigente_desde": ENERO}, self.jefa)
        with self.assertRaises(ValidationError):
            self.regla("10", fuente="no-existe")

    def test_cambiar_de_modo_deja_solo_el_del_modo(self):
        regla = self.regla("10")
        servicios.editar_regla(regla, {"modo": "monto", "monto": D("5")}, self.jefa)
        regla.refresh_from_db()
        self.assertEqual((regla.modo, regla.porcentaje, regla.monto), ("monto", None, D("5.00")))

    def test_regla_usada_no_se_borra(self):
        regla = self.regla()
        self.base()
        self.calcular()
        with self.assertRaises(ValidationError):
            servicios.eliminar_regla(regla, self.jefa)
        sin_usar = self.regla("5", nombre="Otra", comisionista=self.beto)
        servicios.eliminar_regla(sin_usar, self.jefa)


class RecalcularTests(Base):
    def test_dos_veces_no_escribe_nada(self):
        self.regla()
        self.base("a")
        self.base("b", persona=self.beto)
        self.calcular()
        filas, bitacora = Comision.objects.count(), Registro.objects.count()
        hecho = self.calcular()
        self.assertEqual((hecho["creadas"], hecho["reversas"], hecho["sin_cambios"]), (0, 0, 2))
        self.assertEqual((Comision.objects.count(), Registro.objects.count()), (filas, bitacora))

    def test_cambia_la_regla_en_mes_abierto_reversa_y_fila_nueva(self):
        regla = self.regla("10")
        self.base()
        self.calcular()
        original = Comision.objects.get()
        servicios.editar_regla(regla, {"porcentaje": D("20")}, self.jefa)
        hecho = self.calcular()
        self.assertEqual((hecho["creadas"], hecho["reversas"]), (1, 1))
        self.assertEqual(self.neto(), D("200.00"))
        self.assertEqual(original.reverso.monto, D("-100.00"))
        original.refresh_from_db()
        self.assertEqual(original.monto, D("100.00"))
        self.assertEqual(self.calcular()["sin_cambios"], 1)
        self.assertEqual(Comision.objects.count(), 3)

    def test_cambia_el_monto_o_la_persona(self):
        self.regla("10")
        self.base()
        self.calcular()
        self.doble.bases = []
        self.base(monto="2000", persona=self.beto)
        self.calcular()
        self.assertEqual(self.neto(comisionista=self.ana), D("0.00"))
        self.assertEqual(self.neto(comisionista=self.beto), D("200.00"))

    def test_base_que_desaparece_del_mes_abierto(self):
        self.regla()
        self.base()
        self.calcular()
        self.doble.bases = []
        self.assertEqual(self.calcular()["reversas"], 1)
        self.assertEqual(self.neto(), D("0.00"))
        self.assertEqual(self.calcular()["reversas"], 0)

    def test_base_que_se_queda_sin_regla(self):
        regla = self.regla("10")
        self.base()
        self.calcular()
        servicios.editar_regla(regla, {"vigente_desde": date(2025, 2, 1)}, self.jefa)
        self.assertEqual(self.calcular()["reversas"], 1)
        self.assertEqual(self.neto(), D("0.00"))

    def test_una_base_de_otro_mes_no_se_toca(self):
        self.regla()
        self.base("enero")
        self.calcular(ENERO)
        self.base("febrero", fecha=date(2025, 2, 10))
        hecho = self.calcular(FEBRERO)
        self.assertEqual((hecho["creadas"], hecho["reversas"]), (1, 0))

    def test_mes_futuro_no_se_calcula(self):
        with self.assertRaises(ValidationError):
            self.calcular(date(2999, 1, 1))

    def test_fuente_que_repite_clave_es_un_error(self):
        self.regla()
        self.base("a")
        self.base("a")
        with self.assertRaises(ValueError):
            self.calcular()

    def test_una_fuente_sola(self):
        self.regla()
        self.base()
        self.assertEqual(servicios.calcular(ENERO, self.jefa, fuente="prueba")["creadas"], 1)
        with self.assertRaises(ValidationError):
            servicios.calcular(ENERO, self.jefa, fuente="no-existe")

    def test_la_fila_no_se_edita_ni_se_borra(self):
        self.regla()
        self.base()
        self.calcular()
        c = Comision.objects.get()
        with self.assertRaises(TypeError):
            c.save()
        with self.assertRaises(TypeError):
            c.save(update_fields=["monto"])
        with self.assertRaises(TypeError):
            c.delete()
        with self.assertRaises(TypeError):
            Comision.objects.filter(pk=c.pk).update(monto=1)
        with self.assertRaises(TypeError):
            Comision.objects.filter(pk=c.pk).delete()

    def test_una_reversa_sin_a_quien_revertir_no_entra(self):
        self.regla()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Comision.objects.create(tipo="reversa", periodo=ENERO, fecha=ENERO, comisionista=self.ana, monto=D("1"),
                                    motivo="x")  # fmt: skip


class CierreTests(Base):
    def test_cierra_con_su_foto(self):
        self.regla()
        self.base()
        self.calcular()
        p = self.cerrar()
        self.assertEqual((p.estado, p.comisiones, p.total, p.cerrado_por), ("cerrado", 1, D("100.00"), self.jefa))

    def test_lo_cerrado_no_cambia_aunque_cambie_la_regla(self):
        regla = self.regla("10")
        self.base()
        self.calcular()
        self.cerrar()
        servicios.editar_regla(regla, {"porcentaje": D("50")}, self.jefa)
        with self.assertRaises(ValidationError):
            self.calcular()
        self.assertEqual(self.neto(), D("100.00"))
        self.assertEqual(Comision.objects.count(), 1)

    def test_no_recibe_ajustes_y_no_se_cierra_dos_veces(self):
        self.cerrar()
        with self.assertRaises(ValidationError):
            servicios.ajustar(self.ana, ENERO, D("5"), "x", self.jefa)
        with self.assertRaises(ValidationError):
            self.cerrar()

    def test_solo_un_mes_terminado(self):
        with self.assertRaises(ValidationError):
            self.cerrar(timezone.localdate())

    def test_base_revertida_tras_el_cierre_cae_en_el_mes_abierto(self):
        self.regla()
        self.base()
        self.calcular()
        self.cerrar()
        original = Comision.objects.get()
        self.doble.bases = []
        self.doble.revertidas["a"] = date(2025, 2, 3)
        self.assertEqual(self.calcular(FEBRERO)["reversas"], 1)
        reversa = original.reverso
        self.assertEqual((reversa.periodo, reversa.fecha, reversa.monto), (FEBRERO, date(2025, 2, 3), D("-100.00")))
        original.refresh_from_db()
        self.assertEqual((original.periodo, original.monto), (ENERO, D("100.00")))
        self.assertEqual(PeriodoComision.objects.get(mes=ENERO).total, D("100.00"))
        self.assertEqual(self.neto(periodo=ENERO), D("100.00"))
        self.assertEqual(self.calcular(FEBRERO)["reversas"], 0)

    def test_base_fuera_de_su_mes_cerrado_sin_reverso_no_se_toca(self):
        self.regla()
        self.base()
        self.calcular()
        self.cerrar()
        self.doble.bases = []
        self.assertEqual(self.calcular(FEBRERO)["reversas"], 0)

    def test_reabrir_con_motivo_y_recalcular(self):
        regla = self.regla("10")
        self.base()
        self.calcular()
        self.cerrar()
        with self.assertRaises(ValidationError):
            servicios.reabrir_periodo(ENERO, "  ", self.jefa)
        p = servicios.reabrir_periodo(ENERO, "Faltó una regla", self.jefa)
        self.assertEqual((p.estado, p.cerrado_el), ("abierto", None))
        self.assertTrue(Registro.objects.filter(nota="Faltó una regla").exists())
        servicios.editar_regla(regla, {"porcentaje": D("20")}, self.jefa)
        self.assertEqual(self.calcular()["reversas"], 1)
        self.assertEqual(self.neto(), D("200.00"))
        with self.assertRaises(ValidationError):
            servicios.reabrir_periodo(MARZO, "No estaba cerrado", self.jefa)


class AjustesTests(Base):
    def test_ajuste_con_motivo_y_bitacora(self):
        a = servicios.ajustar(self.ana, date(2025, 1, 20), D("-50.555"), " Se le descontó ", self.jefa)
        self.assertEqual((a.tipo, a.periodo, a.monto, a.motivo), ("ajuste", ENERO, D("-50.56"), "Se le descontó"))
        registro = Registro.objects.get(object_id=str(a.pk))
        self.assertEqual((registro.nota, registro.usuario), ("Se le descontó", self.jefa))

    def test_pide_motivo_y_monto(self):
        for monto, motivo in ((D("5"), " "), (D("0"), "x"), (D("NaN"), "x"), (D("1e13"), "x")):
            with self.subTest(monto=monto), self.assertRaises(ValidationError):
                servicios.ajustar(self.ana, ENERO, monto, motivo, self.jefa)

    def test_recalcular_no_toca_un_ajuste(self):
        self.regla()
        self.base()
        servicios.ajustar(self.ana, ENERO, D("5"), "x", self.jefa)
        self.calcular()
        self.calcular()
        self.assertEqual(self.neto(), D("105.00"))

    def test_revertir_en_su_mes_si_sigue_abierto(self):
        a = servicios.ajustar(self.ana, ENERO, D("5"), "x", self.jefa)
        r = servicios.revertir_ajuste(a, "Error", self.jefa)
        self.assertEqual((r.tipo, r.periodo, r.monto, r.revierte), ("reversa", ENERO, D("-5.00"), a))
        with self.assertRaises(ValidationError):
            servicios.revertir_ajuste(a, "Otra vez", self.jefa)

    def test_revertir_de_mes_cerrado_va_al_mes_en_curso(self):
        a = servicios.ajustar(self.ana, ENERO, D("5"), "x", self.jefa)
        self.cerrar()
        r = servicios.revertir_ajuste(a, "Error", self.jefa)
        self.assertEqual(r.periodo, timezone.localdate().replace(day=1))

    def test_lo_calculado_no_se_revierte_a_mano(self):
        self.regla()
        self.base()
        self.calcular()
        with self.assertRaises(ValidationError):
            servicios.revertir_ajuste(Comision.objects.get(), "x", self.jefa)


class PagadaTests(Base):
    def preparar(self):
        self.regla()
        self.base()
        self.calcular()
        return Comision.objects.get()

    def test_solo_de_mes_cerrado(self):
        c = self.preparar()
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)
        self.cerrar()
        hecho = servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa, fecha=date(2025, 2, 5))
        self.assertEqual((hecho["marcadas"], hecho["total"]), (1, D("100.00")))
        c.refresh_from_db()
        self.assertEqual((c.pagada_el, c.referencia_pago, c.pagada_por), (date(2025, 2, 5), "PAG-1", self.jefa))

    def test_pide_referencia_y_no_acepta_fecha_futura(self):
        c = self.preparar()
        self.cerrar()
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.pk], " ", self.jefa)
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa, fecha=date(2999, 1, 1))

    def test_reenviar_no_cambia_nada(self):
        c = self.preparar()
        self.cerrar()
        servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)
        self.assertEqual(servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)["marcadas"], 0)
        with self.assertRaises(ValidationError):  # otra referencia: es pagar dos veces lo mismo
            servicios.marcar_pagadas([c.pk], "PAG-2", self.jefa)
        c.refresh_from_db()
        self.assertEqual(c.referencia_pago, "PAG-1")

    def revertir_tras_cierre(self):
        c = self.preparar()
        self.cerrar()
        return c

    def test_revertida_sin_pagar_y_su_reversa_no_se_pagan(self):
        c = self.revertir_tras_cierre()
        self.doble.bases, self.doble.revertidas = [], {"a": date(2025, 2, 3)}
        self.calcular(FEBRERO)
        self.cerrar(FEBRERO)
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.reverso.pk], "PAG-1", self.jefa)

    def test_reversa_de_una_pagada_se_descuenta_del_siguiente_pago(self):
        c = self.revertir_tras_cierre()
        servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)
        self.doble.bases, self.doble.revertidas = [], {"a": date(2025, 2, 3)}
        self.base("b", fecha=date(2025, 2, 10), monto="3000")
        self.calcular(FEBRERO)
        self.cerrar(FEBRERO)
        reversa = Comision.objects.get(tipo="reversa")
        nueva = Comision.objects.get(clave="b")
        with self.assertRaises(ValidationError):  # sola sale negativa
            servicios.marcar_pagadas([reversa.pk], "PAG-2", self.jefa)
        hecho = servicios.marcar_pagadas([reversa.pk, nueva.pk], "PAG-2", self.jefa)
        self.assertEqual(hecho["total"], D("200.00"))

    def test_desmarcar_un_historico_con_motivo(self):
        c = self.revertir_tras_cierre()
        Comision.objects.filter(pk=c.pk).update(pagada_el=date(2025, 2, 5), referencia_pago="PAG-1", pagada_por=self.jefa)
        with self.assertRaises(ValidationError):
            servicios.desmarcar_pagadas([c.pk], "", self.jefa)
        self.assertEqual(servicios.desmarcar_pagadas([c.pk], "Se marcó mal", self.jefa), {"desmarcadas": 1})
        c.refresh_from_db()
        self.assertEqual((c.pagada_el, c.referencia_pago, c.pagada_por), (None, "", None))

    def test_no_se_desmarca_si_su_reversa_ya_se_pago(self):
        c = self.revertir_tras_cierre()
        servicios.marcar_pagadas([c.pk], "PAG-1", self.jefa)
        self.doble.bases, self.doble.revertidas = [], {"a": date(2025, 2, 3)}
        self.base("b", fecha=date(2025, 2, 10), monto="3000")
        self.calcular(FEBRERO)
        self.cerrar(FEBRERO)
        ids = list(Comision.objects.filter(periodo=FEBRERO).values_list("pk", flat=True))
        servicios.marcar_pagadas(ids, "PAG-2", self.jefa)
        with self.assertRaises(ValidationError):
            servicios.desmarcar_pagadas([c.pk], "x", self.jefa)

    def test_el_total_sale_en_decimal(self):
        c = self.revertir_tras_cierre()
        self.assertIsInstance(servicios.marcar_pagadas([c.pk], "P", self.jefa)["total"], Decimal)
