"""Utilidades de fecha: sumas de meses, textos cortos, el mismo día en otro año y cumpleaños."""

from datetime import date

from django.test import SimpleTestCase

from djangom.fechas import (
    dia_largo,
    fecha_corta,
    fin_de_mes,
    formato_antiguedad,
    inicio_de_mes,
    mismo_dia_en,
    nombre_mes,
    rango_texto,
    restar_meses,
    siguiente_cumpleanos,
    sumar_meses,
)


class MesesTests(SimpleTestCase):
    def test_restar_y_sumar_meses_al_ultimo_dia_si_no_existe(self):
        self.assertEqual(restar_meses(date(2026, 3, 31), 1), date(2026, 2, 28))
        self.assertEqual(restar_meses(date(2024, 3, 31), 1), date(2024, 2, 29))
        self.assertEqual(restar_meses(date(2026, 1, 15), 1), date(2025, 12, 15))
        self.assertEqual(sumar_meses(date(2026, 8, 31), 1), date(2026, 9, 30))
        self.assertEqual(sumar_meses(date(2025, 11, 30), 14), date(2027, 1, 30))
        self.assertEqual(restar_meses(date(2026, 9, 30), 120), date(2016, 9, 30))

    def test_inicio_fin_y_nombre_de_mes(self):
        self.assertEqual(inicio_de_mes(date(2026, 9, 17)), date(2026, 9, 1))
        self.assertEqual(fin_de_mes(date(2024, 2, 3)), date(2024, 2, 29))
        self.assertEqual(fin_de_mes(date(2026, 2, 3)), date(2026, 2, 28))
        self.assertEqual((nombre_mes(9), nombre_mes(9, corto=True)), ("septiembre", "sep"))


class TextosTests(SimpleTestCase):
    def test_fecha_corta(self):
        self.assertEqual(fecha_corta(date(2026, 9, 17)), "17 sep 2026")
        self.assertEqual(fecha_corta(date(2026, 9, 17), con_anio=False), "17 sep")
        self.assertEqual(fecha_corta(None), "")

    def test_rango_texto_dice_el_anio_una_vez(self):
        self.assertEqual(rango_texto(date(2026, 10, 9), date(2026, 10, 9)), "9 oct 2026")
        self.assertEqual(rango_texto(date(2026, 10, 1), date(2026, 10, 9)), "1 al 9 oct 2026")
        self.assertEqual(rango_texto(date(2026, 9, 15), date(2026, 10, 9)), "15 sep al 9 oct 2026")
        self.assertEqual(rango_texto(date(2025, 12, 15), date(2026, 1, 9)), "15 dic 2025 al 9 ene 2026")

    def test_dia_largo(self):
        hoy = date(2026, 9, 30)
        self.assertEqual(dia_largo(date(2026, 10, 1), hoy), "jueves 1 oct")
        self.assertEqual(dia_largo(date(2027, 1, 7), hoy), "jueves 7 ene 2027")
        self.assertEqual(dia_largo(None, hoy), "")

    def test_formato_antiguedad(self):
        self.assertEqual(formato_antiguedad(25, 6, 0), "25 años, 6 meses")
        self.assertEqual(formato_antiguedad(1, 1, 0), "1 año, 1 mes")
        self.assertEqual(formato_antiguedad(0, 8, 3), "8 meses")
        self.assertEqual(formato_antiguedad(0, 0, 21), "3 semanas")
        self.assertEqual(formato_antiguedad(0, 0, 7), "1 semana")
        self.assertEqual((formato_antiguedad(0, 0, 5), formato_antiguedad(0, 0, 1)), ("5 días", "1 día"))


class MismoDiaEnTests(SimpleTestCase):
    def test_el_ultimo_dia_de_un_mes_va_al_ultimo_dia_del_otro_anio(self):
        """El 28 de feb de un año no bisiesto es el cierre de febrero: llega al 29 en uno bisiesto, y de vuelta."""
        self.assertEqual(mismo_dia_en(date(2025, 2, 28), 2024), date(2024, 2, 29))
        self.assertEqual(mismo_dia_en(date(2024, 2, 29), 2023), date(2023, 2, 28))
        self.assertEqual(mismo_dia_en(date(2026, 9, 30), 2023), date(2023, 9, 30))

    def test_un_dia_que_no_cierra_el_mes_se_queda(self):
        self.assertEqual(mismo_dia_en(date(2024, 2, 28), 2025), date(2025, 2, 28))
        self.assertEqual(mismo_dia_en(date(2026, 9, 17), 2024), date(2024, 9, 17))


class CumpleanosTests(SimpleTestCase):
    def test_29_de_febrero_en_anio_no_bisiesto(self):
        """#12: la campana no avisaba el 29 de febrero en años no bisiestos."""
        self.assertEqual(siguiente_cumpleanos(date(1984, 2, 29), date(2027, 2, 1)), date(2027, 2, 28))
        self.assertEqual(siguiente_cumpleanos(date(1984, 2, 29), date(2028, 2, 1)), date(2028, 2, 29))

    def test_desde_es_inclusivo_y_pasa_al_anio_siguiente(self):
        self.assertEqual(siguiente_cumpleanos(date(1990, 9, 30), date(2026, 9, 30)), date(2026, 9, 30))
        self.assertEqual(siguiente_cumpleanos(date(1990, 9, 29), date(2026, 9, 30)), date(2027, 9, 29))
