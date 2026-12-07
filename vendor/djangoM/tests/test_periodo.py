"""Periodo: trimestre, vecinos, mismo periodo en otro año, tope de rangos, prefijo, rangos abiertos, avisos,
atajos, comparativo con días cerrados, barra de periodo y filtro.

Portadas de cimejal (crm/tests/test_periodo.py) y Creativo (crm/tests/test_periodo.py y el comparativo de
test_analitica.py), más las que pide la unión de los dos.
"""

from datetime import date, datetime, timedelta

from django.http import QueryDict
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom.fechas import sumar_meses
from djangom.periodo import (
    ATAJOS,
    PeriodoInvalido,
    barra_periodo,
    corte_comparable,
    periodo_anio,
    periodo_anterior,
    periodo_atajo,
    periodo_de,
    periodo_mes,
    periodo_rango,
    periodo_trimestre,
    periodo_y_aviso,
)

HOY = date(2026, 9, 30)  # último día del T3 2026 (pruebas de cimejal)
HOY_C = date(2026, 10, 9)  # pruebas de Creativo
BARRA = "djangom/periodo/barra.html"
FILTRO = "djangom/periodo/filtro.html"
IGNORADA = "Se ignoró una fecha fuera de rango"


def _leer(qs: str, hoy: date = HOY, defecto: str | None = "mes", prefijo: str = ""):
    return periodo_de(QueryDict(qs), hoy, prefijo=prefijo, defecto=defecto)


class TrimestreTests(SimpleTestCase):
    def test_parseo(self):
        p = _leer("periodo=trimestre&anio=2026&t=3")
        self.assertEqual((p.desde, p.hasta, p.modo, p.trimestre), (date(2026, 7, 1), date(2026, 9, 30), "trimestre", 3))
        t1 = _leer("periodo=trimestre&anio=2025&t=1")
        self.assertEqual((t1.desde, t1.hasta), (date(2025, 1, 1), date(2025, 3, 31)))
        t4 = _leer("periodo=trimestre&anio=2025&t=4")
        self.assertEqual((t4.desde, t4.hasta), (date(2025, 10, 1), date(2025, 12, 31)))

    def test_default_trimestre_es_el_de_hoy(self):
        p = periodo_de(QueryDict(""), date(2026, 2, 14), defecto="trimestre")
        self.assertEqual((p.desde, p.hasta), (date(2026, 1, 1), date(2026, 3, 31)))

    def test_trimestre_invalido_cae_al_de_hoy_sin_error(self):
        for t in ("0", "5", "x", "3.5", "²", "", "-1", " "):
            with self.subTest(t=t):
                p = _leer(f"periodo=trimestre&anio=2025&t={t}")
                self.assertEqual((p.modo, p.desde), ("trimestre", date(2025, 7, 1)))

    def test_anio_invalido_cae_al_de_hoy_sin_error(self):
        """Años válidos: del PERIODO_ANIO_MIN (2000) al actual más PERIODO_ANIOS_ADELANTE (5). Uno fuera se avisa."""
        for anio in ("1999", "2032", "abc", "99999999999", "²", "20.5", ""):
            with self.subTest(anio=anio):
                p = _leer(f"periodo=trimestre&anio={anio}&t=2")
                self.assertEqual((p.desde, p.hasta), (date(2026, 4, 1), date(2026, 6, 30)))
                self.assertEqual(bool(p.aviso), bool(anio))
        self.assertEqual(_leer("periodo=trimestre&anio=2000&t=1").desde, date(2000, 1, 1))
        self.assertEqual(_leer("periodo=trimestre&anio=2031&t=4").hasta, date(2031, 12, 31))

    def test_constructor_valida_el_trimestre(self):
        for t in (0, 5):
            with self.assertRaises(PeriodoInvalido):
                periodo_trimestre(2026, t)


class EtiquetaTests(SimpleTestCase):
    def test_etiquetas_cortas(self):
        self.assertEqual(periodo_trimestre(2026, 3).etiqueta, "T3 2026 (jul–sep)")
        self.assertEqual(periodo_trimestre(2025, 1).etiqueta, "T1 2025 (ene–mar)")
        self.assertEqual(periodo_mes(2026, 9).etiqueta, "Septiembre 2026")
        self.assertEqual(periodo_anio(2026).etiqueta, "Año 2026")
        # El rango usa rango_texto (el año una vez); un mes completo tecleado se titula como el mes (N24).
        self.assertEqual(periodo_rango(date(2026, 9, 1), date(2026, 9, 30)).etiqueta, "Septiembre 2026")
        self.assertEqual(periodo_rango(date(2026, 9, 2), date(2026, 9, 30)).etiqueta, "2 al 30 sep 2026")
        # Guion largo, nunca el guion corto de teclado.
        self.assertNotIn("-", periodo_trimestre(2026, 3).etiqueta)
        t3 = periodo_trimestre(2026, 3)
        self.assertEqual((t3.titulo, t3.detalle), ("T3 2026", "jul–sep"))

    def test_etiqueta_en_curso_dice_el_corte(self):
        self.assertEqual(periodo_trimestre(2026, 3, hoy=HOY).etiqueta_corte, "T3 2026, al 30 sep")
        self.assertEqual(periodo_trimestre(2026, 3, hoy=date(2026, 9, 17)).etiqueta_corte, "T3 2026, al 17 sep")
        self.assertEqual(periodo_mes(2026, 9, hoy=date(2026, 9, 17)).etiqueta_corte, "Septiembre 2026, al 17 sep")
        self.assertEqual(periodo_anio(2026, hoy=HOY).etiqueta_corte, "Año 2026, al 30 sep")
        # Un rango de dos años dice el año del corte.
        rango = periodo_rango(date(2025, 11, 1), date(2026, 12, 31), hoy=HOY)
        self.assertTrue(rango.etiqueta_corte.endswith(", al 30 sep 2026"))

    def test_etiqueta_cerrado_no_cambia(self):
        t2 = periodo_trimestre(2026, 2, hoy=HOY)
        self.assertEqual(t2.etiqueta_corte, t2.etiqueta)

    def test_nombre_y_frase_para_el_texto_corrido(self):
        casos = (
            (periodo_mes(2026, 10), "octubre 2026", "en octubre 2026"),
            (periodo_trimestre(2026, 3), "T3 2026", "en el T3 2026"),
            (periodo_anio(2025), "2025", "en 2025"),
            (periodo_rango(date(2026, 10, 1), date(2026, 10, 9)), "1 al 9 oct 2026", "del 1 al 9 oct 2026"),
            (periodo_rango(date(2026, 10, 9), date(2026, 10, 9)), "9 oct 2026", "el 9 oct 2026"),
            (_leer("hasta=2026-09-30"), "hasta el 30 sep 2026", "hasta el 30 sep 2026"),
            (_leer("desde=2026-09-21"), "desde el 21 sep 2026", "desde el 21 sep 2026"),
        )
        for p, nombre, frase in casos:
            with self.subTest(p=p.etiqueta):
                self.assertEqual((p.nombre, p.frase), (nombre, frase))


class VecinosTests(SimpleTestCase):
    def test_mes_en_los_bordes_del_anio(self):
        enero = periodo_mes(2026, 1)
        self.assertEqual(enero.anterior(), periodo_mes(2025, 12))
        self.assertEqual(periodo_mes(2025, 12).siguiente(), enero)

    def test_trimestre_en_los_bordes_del_anio(self):
        self.assertEqual(periodo_trimestre(2026, 1).anterior(), periodo_trimestre(2025, 4))
        self.assertEqual(periodo_trimestre(2025, 4).siguiente(), periodo_trimestre(2026, 1))
        self.assertEqual(periodo_trimestre(2026, 3).anterior().etiqueta, "T2 2026 (abr–jun)")

    def test_anio(self):
        self.assertEqual(periodo_anio(2026).anterior(), periodo_anio(2025))
        self.assertEqual(periodo_anio(2026).siguiente(), periodo_anio(2027))

    def test_rango_se_desplaza_el_mismo_numero_de_dias(self):
        septiembre = periodo_rango(date(2026, 9, 1), date(2026, 9, 30))
        self.assertEqual(septiembre.anterior(), periodo_rango(date(2026, 8, 2), date(2026, 8, 31)))
        self.assertEqual(septiembre.siguiente(), periodo_rango(date(2026, 10, 1), date(2026, 10, 30)))
        fin_de_anio = periodo_rango(date(2025, 12, 20), date(2026, 1, 5))
        self.assertEqual(fin_de_anio.siguiente(), periodo_rango(date(2026, 1, 6), date(2026, 1, 22)))
        self.assertEqual(fin_de_anio.anterior(), periodo_rango(date(2025, 12, 3), date(2025, 12, 19)))

    def test_mes_pasado_se_comporta_como_mes(self):
        p = periodo_de({"periodo": "mes_pasado"}, date(2026, 1, 15))
        self.assertEqual((p.modo, p.atajo, p.desde), ("mes", "mes_pasado", date(2025, 12, 1)))
        self.assertEqual(p.siguiente(), periodo_mes(2026, 1))
        self.assertEqual(p.siguiente().atajo, "")
        self.assertEqual(p.querystring(), "periodo=mes&mes=2025-12")

    def test_vecinos_conservan_hoy_y_parametros(self):
        p = _leer("periodo=trimestre&anio=2026&t=3&metrica=bajas")
        anterior = p.anterior()
        self.assertEqual((anterior.hoy, anterior.otros), (HOY, (("metrica", "bajas"),)))

    def test_rango_abierto_desde_navega_como_rango_cerrado(self):
        """Unión: «desde el 21 sep» (termina hoy) se mueve sus mismos días y deja de ser abierto."""
        p = _leer("desde=2026-09-21")
        self.assertEqual((p.desde, p.hasta, p.abierto, p.dias), (date(2026, 9, 21), HOY, "desde", 10))
        self.assertEqual(p.anterior(), periodo_rango(date(2026, 9, 11), date(2026, 9, 20)))
        self.assertEqual(p.anterior().abierto, "")
        self.assertEqual(p.siguiente(), periodo_rango(date(2026, 10, 1), date(2026, 10, 10)))

    def test_rango_sin_inicio_no_tiene_vecinos(self):
        """Unión: «hasta el 30 sep» arranca en el piso; no hay un tramo del mismo tamaño antes ni después."""
        p = _leer("hasta=2026-09-30")
        self.assertEqual((p.desde, p.hasta, p.abierto, p.aviso), (date(2000, 1, 1), HOY, "hasta", ""))
        self.assertIsNone(p.anterior())
        self.assertIsNone(p.siguiente())
        self.assertEqual(p.mismo_en(2025), _leer("hasta=2025-09-30"))
        self.assertEqual(p.cortado_al(date(2026, 6, 30)), _leer("hasta=2026-06-30"))


class MismoEnTests(SimpleTestCase):
    def test_febrero_completo_bisiesto(self):
        self.assertEqual(periodo_mes(2024, 2).mismo_en(2025), periodo_mes(2025, 2))
        self.assertEqual(periodo_mes(2025, 2).mismo_en(2024).hasta, date(2024, 2, 29))

    def test_rango_al_cierre_de_febrero(self):
        # El 28 de feb de un año no bisiesto es el cierre de febrero: llega al 29 en uno bisiesto.
        self.assertEqual(
            periodo_rango(date(2025, 2, 10), date(2025, 2, 28)).mismo_en(2024),
            periodo_rango(date(2024, 2, 10), date(2024, 2, 29)),
        )
        # El 28 de feb de un bisiesto no es el cierre: se queda en 28.
        self.assertEqual(periodo_rango(date(2024, 2, 1), date(2024, 2, 28)).mismo_en(2025).hasta, date(2025, 2, 28))

    def test_trimestre_y_rango_de_dos_anios(self):
        self.assertEqual(periodo_trimestre(2026, 3).mismo_en(2022).etiqueta, "T3 2022 (jul–sep)")
        rango = periodo_rango(date(2025, 11, 1), date(2026, 2, 28)).mismo_en(2025)
        self.assertEqual((rango.desde, rango.hasta), (date(2024, 11, 1), date(2025, 2, 28)))

    def test_cortado_al(self):
        t3 = periodo_trimestre(2026, 3, hoy=date(2026, 8, 14))
        self.assertEqual(t3.cortado_al(date(2026, 8, 14)), periodo_rango(date(2026, 7, 1), date(2026, 8, 14)))
        self.assertEqual(t3.cortado_al(date(2026, 12, 1)).hasta, date(2026, 9, 30))
        self.assertEqual(t3.cortado_al(date(2026, 1, 1)).hasta, date(2026, 7, 1))


class EstadoTests(SimpleTestCase):
    def test_en_curso_cerrado_y_futuro(self):
        t3 = periodo_trimestre(2026, 3, hoy=HOY)
        self.assertEqual((t3.en_curso, t3.cerrado, t3.futuro), (True, False, False))
        t3_octubre = periodo_trimestre(2026, 3, hoy=date(2026, 10, 1))
        self.assertEqual((t3_octubre.en_curso, t3_octubre.cerrado), (False, True))
        t3_junio = periodo_trimestre(2026, 3, hoy=date(2026, 6, 30))
        self.assertEqual((t3_junio.en_curso, t3_junio.cerrado, t3_junio.futuro), (False, False, True))
        self.assertTrue(periodo_trimestre(2026, 3, hoy=date(2026, 7, 1)).en_curso)

    def test_ancla_segun_el_estado(self):
        """R42: al cambiar de modo, el periodo futuro va a su primer día (T4 → octubre, no diciembre).
        Hoy a media vigencia, para que «en curso» no coincida con el fin del periodo."""
        hoy = date(2026, 9, 17)
        self.assertEqual(periodo_trimestre(2026, 3, hoy=hoy).ancla, hoy)  # en curso: hoy
        self.assertEqual(periodo_trimestre(2026, 4, hoy=hoy).ancla, date(2026, 10, 1))  # futuro: su primer día
        self.assertEqual(periodo_trimestre(2026, 2, hoy=hoy).ancla, date(2026, 6, 30))  # cerrado: su último día

    def test_es_mes_es_anio_meses_y_limites_en_datetime(self):
        self.assertTrue(periodo_mes(2026, 2).es_mes)
        self.assertTrue(periodo_rango(date(2025, 1, 1), date(2025, 12, 31)).es_anio)
        self.assertFalse(periodo_trimestre(2026, 1).es_mes)
        self.assertEqual(
            periodo_rango(date(2025, 11, 20), date(2026, 2, 3)).meses(), [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
        )
        p = periodo_mes(2026, 9)
        self.assertEqual(p.inicio_dt(), timezone.make_aware(datetime(2026, 9, 1)))
        self.assertEqual(p.fin_dt(), timezone.make_aware(datetime(2026, 10, 1)))  # exclusivo


class SufijoYQuerystringTests(SimpleTestCase):
    def test_sufijo(self):
        self.assertEqual(periodo_trimestre(2026, 3).sufijo, "2026-T3")
        self.assertEqual(periodo_mes(2026, 9).sufijo, "2026-09")
        self.assertEqual(periodo_anio(2026).sufijo, "2026")
        self.assertEqual(periodo_rango(date(2026, 9, 1), date(2026, 9, 30)).sufijo, "2026-09-01_2026-09-30")

    def test_querystring_ida_y_vuelta(self):
        for p in (
            periodo_mes(2026, 9),
            periodo_mes(2025, 12),
            periodo_trimestre(2026, 3),
            periodo_trimestre(2025, 4),
            periodo_anio(2024),
            periodo_rango(date(2025, 12, 20), date(2026, 1, 5)),
            _leer("hasta=2026-08-31"),
            _leer("desde=2026-09-21"),
        ):
            with self.subTest(p=p.etiqueta):
                self.assertEqual(_leer(p.querystring()), p)
        self.assertEqual(periodo_trimestre(2026, 3).querystring(), "periodo=trimestre&anio=2026&t=3")
        self.assertEqual(_leer("hasta=2026-08-31").querystring(), "periodo=rango&hasta=2026-08-31")

    def test_url_conserva_los_demas_parametros(self):
        p = _leer("q=Muebles+Ávila&etapa=activas&etapa=todas&page=3&formato=pdf&periodo=trimestre&anio=2026&t=3")
        self.assertEqual(p.otros, (("q", "Muebles Ávila"), ("etapa", "activas"), ("etapa", "todas")))
        vuelta = QueryDict(p.url[1:])
        self.assertEqual(vuelta.getlist("etapa"), ["activas", "todas"])
        self.assertEqual(vuelta["q"], "Muebles Ávila")
        self.assertNotIn("page", vuelta)
        self.assertNotIn("formato", vuelta)
        self.assertEqual(periodo_de(vuelta, HOY), p)

    def test_mes_con_los_dos_selectores(self):
        """D19: el filtro manda el mes y el año por separado; el formato YYYY-MM sigue sirviendo."""
        self.assertEqual(_leer("periodo=mes&mes=9&anio=2025"), periodo_mes(2025, 9))
        self.assertEqual(_leer("periodo=mes&mes=2025-09&anio=2020"), periodo_mes(2025, 9))
        self.assertEqual(_leer("periodo=mes&mes=12"), periodo_mes(2026, 12))
        for mes in ("13", "0", "x", "²"):
            self.assertEqual(_leer(f"periodo=mes&mes={mes}&anio=2025"), periodo_mes(2026, 9))


class PrefijoTests(SimpleTestCase):
    def test_prefijo(self):
        self.assertEqual(periodo_de(QueryDict("ult_mes=2026-08"), prefijo="ult").mes, "2026-08")
        self.assertIsNone(periodo_de(QueryDict("mes=2026-08"), prefijo="ult", defecto=None))

    def test_prefijo_con_trimestre_y_dos_periodos_en_la_pagina(self):
        """Unión: el trimestre de cimejal con el prefijo de Creativo; el otro periodo de la página viaja intacto."""
        qs = "ult_periodo=trimestre&ult_anio=2025&ult_t=2&periodo=mes&mes=2026-01&page=4"
        p = _leer(qs, prefijo="ult")
        self.assertEqual(p, periodo_trimestre(2025, 2))
        self.assertEqual(p.parametros(), [("ult_periodo", "trimestre"), ("ult_anio", "2025"), ("ult_t", "2")])
        self.assertEqual(p.otros, (("periodo", "mes"), ("mes", "2026-01")))
        vuelta = QueryDict(p.anterior().url[1:])
        self.assertEqual(_leer(vuelta.urlencode(), prefijo="ult"), periodo_trimestre(2025, 1))
        self.assertEqual(_leer(vuelta.urlencode()), periodo_mes(2026, 1))

    def test_prefijo_en_los_campos_de_la_barra(self):
        html = render_to_string(BARRA, {"periodo": _leer("ult_desde=2026-08-01&ult_hasta=2026-08-20", prefijo="ult")})
        self.assertIn('<input type="hidden" name="ult_periodo" value="rango">', html)
        self.assertIn('name="ult_desde" value="2026-08-01"', html)
        self.assertIn('name="ult_hasta" value="2026-08-20"', html)


class AtajosTests(SimpleTestCase):
    def test_atajos_son_periodos_de_calendario(self):
        hoy = date(2026, 1, 15)
        pasado = periodo_atajo("mes_pasado", hoy)
        self.assertEqual((pasado.desde, pasado.hasta), (date(2025, 12, 1), date(2025, 12, 31)))
        anio = periodo_atajo("anio_pasado", hoy)
        self.assertEqual((anio.desde, anio.hasta), (date(2025, 1, 1), date(2025, 12, 31)))

    def test_nunca_una_ventana_movil(self):
        """Regla de Chamba: cada atajo es un mes o un año de calendario, nunca «últimos N días»; y no hay
        parámetro que pida una ventana: `dias=90` o `ultimos=3` caen al defecto."""
        for hoy in (date(2026, 1, 1), date(2026, 3, 31), date(2026, 9, 17)):
            for clave, _texto in ATAJOS:
                with self.subTest(hoy=hoy, atajo=clave):
                    p = periodo_atajo(clave, hoy)
                    self.assertEqual((p.atajo, p.desde.day), (clave, 1))
                    self.assertTrue(p.es_mes or p.es_anio)
                    self.assertEqual(p.modo, "mes" if p.es_mes else "anio")
        self.assertEqual(_leer("dias=90&ultimos=3&ventana=12"), periodo_mes(2026, 9))

    def test_atajo_por_periodo_o_por_atajo(self):
        """Los dos formatos: `periodo=este_anio` (select del filtro) y `atajo=este_anio` (Creativo)."""
        for qs in ("periodo=este_anio", "atajo=este_anio"):
            with self.subTest(qs=qs):
                p = _leer(qs)
                self.assertEqual((p, p.atajo), (periodo_anio(2026), "este_anio"))
        self.assertEqual(_leer("atajo=no_existe", defecto="este_mes").atajo, "este_mes")

    def test_defectos(self):
        self.assertEqual(_leer("", defecto="anio"), periodo_anio(2026))
        self.assertEqual(_leer("", defecto="anio_pasado"), periodo_anio(2025))
        self.assertEqual(periodo_de(QueryDict(""), HOY_C).atajo, "este_mes")
        with self.assertRaises(ValueError):
            _leer("", defecto="ultimos_90_dias")


class TopeDeRangoTests(SimpleTestCase):
    def test_rango_de_mas_de_10_anios_se_rechaza(self):
        with self.assertRaisesMessage(PeriodoInvalido, "a lo más 10 años"):
            periodo_rango(date(2010, 1, 1), date(2026, 9, 30))
        with self.assertRaises(PeriodoInvalido):
            periodo_rango(date(2016, 1, 1), date(2026, 1, 1))  # 10 años y un día

    def test_diez_anios_justos_pasan(self):
        p = periodo_rango(date(2016, 10, 1), date(2026, 9, 30))
        self.assertEqual(p.aviso, "")
        self.assertEqual(_leer("periodo=rango&desde=2016-10-01&hasta=2026-09-30").aviso, "")

    def test_parametros_acotan_con_aviso_claro(self):
        p = _leer("periodo=rango&desde=2005-01-01&hasta=2026-09-30")
        self.assertEqual((p.desde, p.hasta), (date(2016, 10, 1), date(2026, 9, 30)))
        self.assertIn("a lo más 10 años", p.aviso)
        self.assertIn("1 oct 2016", p.aviso)
        self.assertLess(p.hasta, sumar_meses(p.desde, 12 * 10))
        # Solo desde: hasta hoy, también acotado.
        self.assertEqual(_leer("periodo=rango&desde=2005-03-01").desde, date(2016, 10, 1))

    def test_rango_sin_inicio_no_se_acota(self):
        """Unión: «hasta el 30 sep» es todo lo registrado; el piso ya es su límite."""
        p = _leer("hasta=2026-09-30")
        self.assertEqual((p.desde, p.aviso), (date(2000, 1, 1), ""))


class LimitesConfigurablesTests(SimpleTestCase):
    @override_settings(DJANGOM={"PERIODO_ANIO_MIN": 1900})
    def test_anio_min(self):
        self.assertEqual(_leer("periodo=anio&anio=1950"), periodo_anio(1950))
        self.assertEqual(_leer("hasta=2026-09-30").desde, date(1900, 1, 1))

    @override_settings(DJANGOM={"PERIODO_ANIOS_ADELANTE": 0})
    def test_anios_adelante(self):
        self.assertEqual(_leer("mes=2026-12"), periodo_mes(2026, 12))
        p = _leer("mes=2027-01")
        self.assertEqual((p, p.aviso), (periodo_mes(2026, 9), f"{IGNORADA}: elige una entre 2000 y 2026."))

    @override_settings(DJANGOM={"PERIODO_MAX_ANIOS_RANGO": None})
    def test_sin_tope(self):
        p = _leer("desde=2001-01-01&hasta=2026-09-30")
        self.assertEqual((p.desde, p.aviso), (date(2001, 1, 1), ""))
        self.assertEqual(periodo_rango(date(2001, 1, 1), date(2026, 9, 30)).desde, date(2001, 1, 1))

    @override_settings(DJANGOM={"PERIODO_MAX_ANIOS_RANGO": 2})
    def test_tope_propio(self):
        p = _leer("desde=2020-01-01&hasta=2026-09-30")
        self.assertEqual(p.desde, date(2024, 10, 1))
        self.assertIn("a lo más 2 años", p.aviso)


class AvisoTests(SimpleTestCase):
    def test_mes_especifico(self):
        p = periodo_de(QueryDict("mes=2026-02"), HOY_C)
        self.assertEqual((p.desde, p.hasta, p.etiqueta), (date(2026, 2, 1), date(2026, 2, 28), "Febrero 2026"))

    def test_rango_invertido_se_acomoda(self):
        p = periodo_de(QueryDict("desde=2026-09-30&hasta=2026-09-01"), HOY_C)
        self.assertEqual((p.desde, p.hasta), (date(2026, 9, 1), date(2026, 9, 30)))

    def test_el_mes_gana_sobre_el_rango(self):
        p = periodo_de(QueryDict("mes=2026-03&desde=2026-01-01&hasta=2026-12-31"), HOY_C)
        self.assertEqual(p.modo, "mes")

    def test_mes_con_numeros_enormes_se_ignora_con_aviso(self):
        """H31: un año o mes que no cabe en un entero de C (2^31 o más) desbordaba `date()` con OverflowError."""
        for mes in ("2147483648-01", "99999999999999999999-01", "2026-99999999999999999999", "2026-00", "2026-1-1"):
            with self.subTest(mes=mes):
                p = periodo_de(QueryDict(f"mes={mes}"), HOY_C)
                self.assertEqual(p.atajo, "este_mes")
                self.assertTrue(p.aviso)

    def test_rango_de_un_mes_completo_se_nombra_como_el_mes(self):
        """N24: del 1 al 30 sep es «septiembre 2026», igual que el mes elegido; el formulario conserva el rango."""
        p = periodo_de(QueryDict("desde=2026-09-01&hasta=2026-09-30"), HOY_C)
        self.assertTrue(p.es_mes)
        self.assertEqual(
            (p.modo, p.mes, p.etiqueta, p.nombre, p.frase),
            ("rango", "", "Septiembre 2026", "septiembre 2026", "en septiembre 2026"),
        )
        self.assertFalse(periodo_de(QueryDict("desde=2026-09-02&hasta=2026-09-30"), HOY_C).es_mes)
        self.assertFalse(periodo_de(QueryDict("desde=2026-09-01&hasta=2026-10-31"), HOY_C).es_mes)

    def test_periodo_y_aviso_sin_defecto(self):
        """N43: sin periodo por defecto, una fecha imposible deja la lista sin filtro, pero el aviso no se pierde."""
        self.assertEqual(periodo_y_aviso(QueryDict(""), defecto=None), (None, ""))
        for consulta in ("pago_mes=basura", "pago_mes=1999-01", "pago_desde=0002-01-01", "pago_mes=2147483648-01"):
            with self.subTest(consulta=consulta):
                periodo, aviso = periodo_y_aviso(QueryDict(consulta), prefijo="pago", defecto=None)
                self.assertIsNone(periodo)
                self.assertIn(IGNORADA, aviso)
        periodo, aviso = periodo_y_aviso(QueryDict("pago_mes=2026-09"), prefijo="pago", defecto=None)
        self.assertEqual((periodo.mes, aviso), ("2026-09", ""))
        periodo, aviso = periodo_y_aviso(QueryDict("mes=2026-09&desde=0002-01-01"), defecto=None)
        self.assertEqual(periodo.mes, "2026-09")

    def test_fechas_fuera_de_rango_se_ignoran_con_aviso_y_nunca_truenan(self):
        """Antes una vista; aquí la lectura y la barra. H31: números que no caben en un entero de C desbordaban
        date() (OverflowError, 500)."""
        for consulta in [
            "desde=0002-09-01", "desde=0026-10-01", "desde=1013-01-01", "hasta=9999-12-31", "mes=0001-01",
            "mes=9999-12", "mes=2026-13", "desde=2026-09-01&hasta=0002-01-01", "desde=1900-01-01&hasta=2100-12-31",
            "mes=2147483648-01", "mes=99999999999999999999-01", "mes=2026-99999999999999999999",
        ]:  # fmt: skip
            with self.subTest(consulta=consulta):
                periodo, aviso = periodo_y_aviso(QueryDict(consulta), HOY_C)
                self.assertIn(IGNORADA, aviso)
                self.assertIn(IGNORADA, render_to_string(BARRA, {"periodo": periodo}))

    def test_el_periodo_acota_al_rango_aceptado(self):
        self.assertEqual(periodo_de(QueryDict("desde=0002-09-01"), HOY_C).atajo, "este_mes")
        self.assertEqual(periodo_de(QueryDict("mes=9999-12"), HOY_C).atajo, "este_mes")
        p = periodo_de(QueryDict("desde=2026-09-01&hasta=9999-12-31"), HOY_C)
        self.assertEqual((p.desde, p.hasta, p.abierto), (date(2026, 9, 1), HOY_C, "desde"))
        self.assertTrue(p.aviso)
        self.assertEqual(periodo_de(QueryDict("mes=2031-12"), HOY_C).mes, "2031-12")
        self.assertEqual(periodo_de(QueryDict("mes=2032-01"), HOY_C).mes, "2026-10")

    def test_nunca_falla_con_basura_en_cualquier_parametro(self):
        """Unión: una sola lectura que nunca falla, con cualquier modo y cualquier valor."""
        basura = ("", " ", "x", "²", "-1", "0", "3.5", "2147483648", "9999-99-99", "2026-02-30", "0000-00", "\x00", "%")
        for modo in ("", "mes", "trimestre", "anio", "rango", "mes_pasado", "otro"):
            for valor in basura:
                datos = {c: valor for c in ("mes", "anio", "t", "desde", "hasta", "atajo")} | {"periodo": modo}
                with self.subTest(modo=modo, valor=valor):
                    periodo, _aviso = periodo_y_aviso(datos, HOY, defecto=None)
                    if periodo is not None:
                        self.assertLessEqual(periodo.desde, periodo.hasta)


class ComparativoTests(SimpleTestCase):
    """H107: se compara lo transcurrido contra los mismos días del periodo anterior."""

    def anterior(self, consulta):
        return periodo_anterior(periodo_de(QueryDict(consulta), HOY_C), hoy=HOY_C)

    def test_periodo_anterior(self):
        hoy = date(2026, 10, 16)
        marzo = periodo_de(QueryDict("mes=2026-03"), hoy)
        self.assertEqual(periodo_anterior(marzo, hoy).mes, "2026-02")
        rango = periodo_de(QueryDict("desde=2026-09-11&hasta=2026-09-20"), hoy)
        anterior = periodo_anterior(rango, hoy)
        self.assertEqual((anterior.desde, anterior.hasta), (date(2026, 9, 1), date(2026, 9, 10)))

    def test_mes_en_curso_contra_los_mismos_dias_cerrados(self):
        """Hoy va a medias: se compara hasta ayer de los dos lados (1-8 oct contra 1-8 sep)."""
        a = self.anterior("mes=2026-10")
        self.assertEqual((a.desde, a.hasta, a.nombre), (date(2026, 9, 1), date(2026, 9, 8), "1 al 8 sep 2026"))

    def test_mes_cerrado_contra_el_mes_completo(self):
        a = self.anterior("mes=2026-09")
        self.assertEqual((a.desde, a.hasta, a.nombre), (date(2026, 8, 1), date(2026, 8, 31), "agosto 2026"))

    def test_anio_contra_el_anio_calendario_anterior(self):
        a = self.anterior("atajo=este_anio")
        self.assertEqual((a.desde, a.hasta), (date(2025, 1, 1), date(2025, 10, 8)))
        a = self.anterior("atajo=anio_pasado")
        self.assertEqual((a.desde, a.hasta, a.nombre), (date(2024, 1, 1), date(2024, 12, 31), "2024"))

    def test_periodo_por_venir_no_se_compara(self):
        self.assertIsNone(self.anterior("mes=2026-11"))
        self.assertIsNone(self.anterior("desde=2027-01-01&hasta=2027-12-31"))

    def test_mes_en_curso_mas_largo_que_el_anterior(self):
        hoy = date(2026, 3, 30)
        p = periodo_de(QueryDict("mes=2026-03"), hoy)
        a = periodo_anterior(p, hoy=hoy)
        self.assertEqual((a.desde, a.hasta), (date(2026, 2, 1), date(2026, 2, 28)))

    def test_rango_sin_inicio_no_se_compara(self):
        self.assertIsNone(self.anterior("hasta=2026-09-30"))

    def test_periodo_que_empieza_hoy_no_se_compara(self):
        """H107: sin un día cerrado no hay con qué comparar (antes: «-100 % contra 8 oct»)."""
        self.assertIsNone(self.anterior("desde=2026-10-09&hasta=2026-10-09"))
        self.assertIsNone(self.anterior("desde=2026-10-09"))
        self.assertIsNone(corte_comparable(periodo_de(QueryDict("desde=2026-10-09"), HOY_C), HOY_C))

    def test_rango_de_un_mes_completo_se_compara_como_el_mes(self):
        """N24: teclear del 1 al 31 oct da el mismo comparativo que «Este mes»."""
        a = self.anterior("desde=2026-10-01&hasta=2026-10-31")
        self.assertEqual((a.desde, a.hasta), (date(2026, 9, 1), date(2026, 9, 8)))
        a = self.anterior("desde=2026-09-01&hasta=2026-09-30")
        self.assertEqual((a.desde, a.hasta, a.nombre), (date(2026, 8, 1), date(2026, 8, 31), "agosto 2026"))

    def test_trimestre_contra_el_trimestre_anterior(self):
        """Unión: el trimestre de cimejal con los días cerrados de Creativo."""
        hoy = date(2026, 8, 15)
        a = periodo_anterior(periodo_trimestre(2026, 3, hoy=hoy))
        self.assertEqual((a.desde, a.hasta, a.modo), (date(2026, 4, 1), date(2026, 5, 14), "rango"))
        a = periodo_anterior(periodo_trimestre(2026, 1, hoy=hoy))
        self.assertEqual(a, periodo_trimestre(2025, 4))
        self.assertEqual(a.hoy, hoy)

    def test_rango_abierto_desde_contra_los_mismos_dias_antes(self):
        a = self.anterior("desde=2026-10-01")
        self.assertEqual((a.desde, a.hasta), (date(2026, 9, 23), date(2026, 9, 30)))
        self.assertEqual(corte_comparable(periodo_de(QueryDict("desde=2026-10-01"), HOY_C)), HOY_C - timedelta(days=1))


class BarraPeriodoTests(SimpleTestCase):
    def render(self, qs: str, hoy: date = HOY, **contexto):
        periodo = _leer(qs, hoy)
        return render_to_string(BARRA, {"periodo": periodo, **contexto})

    def test_en_curso_desactiva_siguiente(self):
        html = self.render("periodo=trimestre&anio=2026&t=3")
        self.assertIn(
            '<span class="dm-iconbtn dm-off" role="link" aria-disabled="true" title="El trimestre siguiente aún no empieza"',
            html,
        )
        self.assertNotIn("anio=2026&amp;t=4", html)  # ni flecha ni celda del menú a T4 2026
        self.assertIn('href="?periodo=trimestre&amp;anio=2026&amp;t=2"', html)
        self.assertIn("Trimestre en curso, al 30 sep", html)
        self.assertIn("<b>T3 2026</b>", html)

    def test_cerrado_deja_siguiente(self):
        html = self.render("periodo=trimestre&anio=2026&t=2")
        self.assertIn(
            'href="?periodo=trimestre&amp;anio=2026&amp;t=3" title="Trimestre siguiente: T3 2026 (jul–sep)"', html
        )
        self.assertNotIn("en curso", html)

    def test_conserva_los_demas_parametros(self):
        html = self.render("metrica=bajas&anios=8&page=2&formato=xlsx&periodo=trimestre&anio=2026&t=3")
        # Flecha anterior, segmentado y menú llevan los filtros de la página; no la página ni el formato.
        self.assertIn('href="?metrica=bajas&amp;anios=8&amp;periodo=trimestre&amp;anio=2026&amp;t=2"', html)
        self.assertIn('href="?metrica=bajas&amp;anios=8&amp;periodo=mes&amp;mes=2026-09"', html)
        self.assertIn('href="?metrica=bajas&amp;anios=8&amp;periodo=trimestre&amp;anio=2025&amp;t=4"', html)
        self.assertNotIn("page=", html)
        self.assertNotIn("formato=", html)

    def test_rango_muestra_las_fechas_y_reenvia_los_filtros(self):
        html = self.render("metrica=bajas&periodo=rango&desde=2026-08-01&hasta=2026-08-31")
        self.assertIn('<input type="hidden" name="metrica" value="bajas">', html)
        self.assertIn('name="desde" value="2026-08-01"', html)
        self.assertIn('name="hasta" value="2026-08-31"', html)
        self.assertIn('min="2000-01-01" max="2031-12-31"', html)
        # Fuera de Rango no hay fechas.
        self.assertNotIn('name="desde"', self.render("periodo=mes&mes=2026-08"))

    def test_rango_sin_inicio_deja_vacio_el_desde_y_apaga_las_flechas(self):
        """Unión: con solo Hasta el Desde queda vacío, no con el piso que usa la consulta (Creativo)."""
        html = self.render("hasta=2026-08-31")
        self.assertIn('name="desde" value=""', html)
        self.assertIn('name="hasta" value="2026-08-31"', html)
        self.assertIn('aria-disabled="true" title="Un rango sin inicio no tiene periodo anterior"', html)
        self.assertIn('aria-disabled="true" title="Un rango sin inicio no tiene periodo siguiente"', html)

    def test_segmentado_marca_el_modo_y_lleva_al_mismo_momento(self):
        html = self.render("periodo=anio&anio=2025")
        self.assertIn('class="dm-on" aria-current="true">Año</a>', html)
        # De un año cerrado, «Mes» lleva a su último mes y «Trimestre» a su último trimestre.
        self.assertIn('href="?periodo=mes&amp;mes=2025-12"', html)
        self.assertIn('href="?periodo=trimestre&amp;anio=2025&amp;t=4"', html)

    def test_menu_de_mes_apaga_los_meses_por_venir(self):
        html = self.render("periodo=mes&mes=2026-09")
        self.assertIn('aria-label="Septiembre 2026" class="dm-on" aria-current="true">sep</a>', html)
        self.assertIn('aria-label="Octubre 2026: aún no empieza">oct</span>', html)

    def test_menu_no_baja_del_piso(self):
        html = self.render("periodo=anio&anio=2000")
        self.assertIn('title="No hay periodos antes de 2000"', html)
        self.assertNotIn(">1999<", html)

    def test_barra_con_anios_de_la_vista(self):
        periodo = _leer("periodo=anio&anio=2024")
        barra = barra_periodo(periodo, QueryDict("q=x"), anios=[2026, 2025, 2024])
        self.assertEqual([c.texto for c in barra.anios], ["2026", "2025", "2024"])
        html = render_to_string(BARRA, {"barra": barra, "periodo": periodo})
        self.assertIn('href="?q=x&amp;periodo=anio&amp;anio=2025"', html)

    def test_aviso_de_rango_acotado(self):
        html = self.render("periodo=rango&desde=2005-01-01&hasta=2026-09-30")
        self.assertIn("Un rango puede cubrir a lo más 10 años", html)


class FiltroPeriodoTests(SimpleTestCase):
    """D19: el filtro de periodo trae selects de mes y año en español, Trimestre y los atajos."""

    def render(self, qs: str, prefijo: str = "", **contexto):
        return render_to_string(FILTRO, {"periodo": _leer(qs, prefijo=prefijo), **contexto})

    def test_selects_en_espanol(self):
        html = self.render("periodo=mes&mes=2026-09")
        self.assertNotIn('type="month"', html)
        self.assertIn('<option value="9" selected>Septiembre</option>', html)
        self.assertIn('<option value="2026" selected>2026</option>', html)
        self.assertIn('<option value="trimestre">Trimestre</option>', html)
        self.assertIn('<option value="mes_pasado">Mes pasado</option>', html)
        self.assertNotIn('<option value="1999"', html)

    def test_trimestre_preseleccionado(self):
        html = self.render("periodo=trimestre&anio=2025&t=2")
        self.assertIn('data-actual="trimestre"', html)
        self.assertIn('<option value="trimestre" selected>Trimestre</option>', html)
        self.assertIn('<option value="2" selected>T2 (abr–jun)</option>', html)
        self.assertIn('<option value="2025" selected>2025</option>', html)

    def test_atajo_preseleccionado_y_prefijo(self):
        html = self.render("ult_periodo=anio_pasado", prefijo="ult")
        self.assertIn('<option value="anio_pasado" selected>Año pasado</option>', html)
        self.assertIn('<option value="anio">Año</option>', html)
        for nombre in ("ult_periodo", "ult_mes", "ult_t", "ult_anio", "ult_desde", "ult_hasta"):
            self.assertIn(f'name="{nombre}"', html)
