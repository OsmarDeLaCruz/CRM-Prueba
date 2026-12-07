"""djangom.impuestos: casos dorados, validaciones y propiedades del cálculo de impuestos de México.

Módulo en incubación, sin proyecto de origen (docs/dominio.md). La regla viene de 2romano: un espejo del cálculo de
totales en otro lenguaje sumaba mal los porcentajes y llegó a producción; desde entonces hay una sola fuente de
verdad y un archivo de casos dorados (`casos_dorados.json`) que corren todas las implementaciones.
"""

import json
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

import djangom.impuestos
from djangom.impuestos import (
    ConfiguracionFiscal,
    ErrorImpuestos,
    Partida,
    calcular,
    calcular_partida,
    resumen_para_cfdi,
)

CASOS = json.loads((Path(djangom.impuestos.__file__).parent / "casos_dorados.json").read_text(encoding="utf-8"))
IVA16 = {"objeto_impuesto": "02", "iva": "16"}
HONORARIOS = {**IVA16, "retiene_iva": Decimal("0.106667"), "retiene_isr": Decimal("0.10")}


def _numero(texto):
    return None if texto is None else Decimal(texto)


def _partida(datos):
    return Partida(
        cantidad=Decimal(datos["cantidad"]),
        precio_unitario=Decimal(datos["precio_unitario"]),
        fiscal={
            llave: (Decimal(valor) if llave in ("ieps_tasa", "retiene_iva", "retiene_isr") else valor)
            for llave, valor in datos["fiscal"].items()
        },
        descuento=Decimal(datos.get("descuento", "0")),
        descuento_porcentaje=_numero(datos.get("descuento_porcentaje")),
        precio_incluye_impuestos=datos.get("precio_incluye_impuestos", False),
    )


def _documento(caso):
    return calcular([_partida(p) for p in caso["partidas"]], redondeo=caso["redondeo"])


class CasosDorados(SimpleTestCase):
    def test_hay_al_menos_25_casos_con_origen(self):
        self.assertGreaterEqual(len(CASOS["casos"]), 25)
        ids = [caso["id"] for caso in CASOS["casos"]]
        self.assertEqual(len(ids), len(set(ids)))
        for caso in CASOS["casos"]:
            self.assertTrue(caso["origen"].strip(), caso["id"])

    def test_cada_caso_da_lo_esperado(self):
        for caso in CASOS["casos"]:
            with self.subTest(caso["id"]):
                documento = _documento(caso)
                esperado = caso["esperado"]
                for campo in ("subtotal", "descuento", "total_traslados", "total_retenciones", "total"):
                    self.assertEqual(getattr(documento, campo), Decimal(esperado[campo]), campo)
                traslados = [
                    {
                        "impuesto": t.impuesto,
                        "tipo_factor": t.tipo_factor,
                        "tasa": t.tasa,
                        "base": t.base,
                        "importe": t.importe,
                    }
                    for t in documento.traslados
                ]
                self.assertEqual(
                    traslados,
                    [{k: (_numero(v) if k in ("tasa", "base", "importe") else v) for k, v in t.items()}
                     for t in esperado["traslados"]],
                )  # fmt: skip
                self.assertEqual(
                    [(r.impuesto, r.importe) for r in documento.retenciones],
                    [(r["impuesto"], Decimal(r["importe"])) for r in esperado["retenciones"]],
                )
                for calculada, partida in zip(documento.partidas, esperado.get("partidas", []), strict=False):
                    for campo, valor in partida.items():
                        self.assertEqual(getattr(calculada, campo), Decimal(valor), f"partida.{campo}")

    def test_la_tasa_del_json_tiene_seis_decimales(self):
        # TasaOCuota del CFDI va con 6 decimales; el JSON lo fija para que otra implementación no use 0.16 a secas.
        for caso in CASOS["casos"]:
            for traslado in caso["esperado"]["traslados"]:
                if traslado["tasa"] is not None:
                    self.assertRegex(traslado["tasa"], r"^\d\.\d{6}$", caso["id"])


class Propiedades(SimpleTestCase):
    def test_total_es_subtotal_menos_descuento_mas_traslados_menos_retenciones(self):
        for caso in CASOS["casos"]:
            with self.subTest(caso["id"]):
                d = _documento(caso)
                self.assertEqual(d.total, d.subtotal - d.descuento + d.total_traslados - d.total_retenciones)

    def test_redondeo_por_partida_suma_exacto(self):
        for caso in CASOS["casos"]:
            if caso["redondeo"] != "partida":
                continue
            with self.subTest(caso["id"]):
                d = _documento(caso)
                self.assertEqual(d.total, sum(p.total for p in d.partidas))
                for traslado in d.traslados:
                    lineas = [
                        linea
                        for p in d.partidas
                        for linea in p.traslados
                        if (linea.impuesto, linea.tipo_factor, linea.tasa)
                        == (traslado.impuesto, traslado.tipo_factor, traslado.tasa)
                    ]
                    self.assertEqual(traslado.base, sum(linea.base for linea in lineas))
                    if traslado.importe is not None:
                        self.assertEqual(traslado.importe, sum(linea.importe for linea in lineas))

    def test_desglose_cuadra_al_centavo_en_todo_un_rango(self):
        configuraciones = [
            IVA16,
            {"objeto_impuesto": "02", "iva": "8"},
            {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": Decimal("0.08")},
            {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": Decimal("0.265")},
            {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": Decimal("1.6")},
            {"objeto_impuesto": "02", "iva": "0", "ieps_tasa": Decimal("0.30")},
        ]
        for fiscal in configuraciones:
            for centavos in range(1, 1500, 7):
                precio = Decimal(centavos).scaleb(-2)
                with self.subTest(fiscal=fiscal, precio=precio):
                    p = calcular_partida(Partida(Decimal(1), precio, fiscal, precio_incluye_impuestos=True))
                    self.assertEqual(p.total, precio)
                    self.assertLessEqual(abs(p.ajuste_desglose), Decimal("0.02"))

    def test_desglose_respeta_los_limites_del_anexo_20(self):
        p = calcular_partida(Partida(Decimal(1), Decimal("11.64"), IVA16, precio_incluye_impuestos=True))
        iva = p.traslados[0]
        media = Decimal("0.005")
        self.assertLessEqual(iva.importe, ((iva.base + media) * iva.tasa).quantize(Decimal("0.01"), "ROUND_CEILING"))
        self.assertGreaterEqual(iva.importe, ((iva.base - media) * iva.tasa).quantize(Decimal("0.01"), "ROUND_DOWN"))

    def test_desglose_por_documento_usa_la_misma_base_sin_ajuste(self):
        p = calcular_partida(
            Partida(Decimal(1), Decimal("11.64"), IVA16, precio_incluye_impuestos=True), redondeo="documento"
        )
        self.assertEqual(p.base, Decimal("10.03"))
        self.assertEqual(p.traslados[0].importe, Decimal("1.604800"))
        self.assertEqual(p.ajuste_desglose, 0)

    def test_redondeo_por_documento_guarda_seis_decimales_en_la_partida(self):
        p = calcular_partida(Partida(Decimal(1), Decimal("10.03"), IVA16), redondeo="documento")
        self.assertEqual(p.traslados[0].importe, Decimal("1.604800"))
        self.assertEqual(p.total, Decimal("11.634800"))

    def test_las_salidas_son_inmutables(self):
        d = calcular([Partida(Decimal(1), Decimal(100), IVA16)])
        with self.assertRaises(AttributeError):
            d.total = Decimal(0)
        with self.assertRaises(AttributeError):
            d.partidas[0].traslados[0].importe = Decimal(0)


class Validaciones(SimpleTestCase):
    def assertError(self, texto, funcion, *args, **kwargs):
        with self.assertRaisesMessage(ErrorImpuestos, texto):
            funcion(*args, **kwargs)

    def test_tasa_de_iva_invalida(self):
        self.assertError("Tasa de IVA inválida: «17»", Partida, 1, 100, {"objeto_impuesto": "02", "iva": "17"})
        self.assertError("Tasa de IVA inválida", ConfiguracionFiscal, iva="0.16")

    def test_cantidad_negativa_o_cero(self):
        self.assertError("La cantidad no puede ser negativa", Partida, Decimal("-1"), 100, IVA16)
        self.assertError("La cantidad debe ser mayor que cero", Partida, 0, 100, IVA16)

    def test_precio_negativo(self):
        self.assertError("El precio unitario no puede ser negativo", Partida, 1, Decimal("-5"), IVA16)

    def test_float_rechazado(self):
        self.assertError("nunca float", Partida, 1, 100.0, IVA16)
        self.assertError("nunca float", Partida, 1, 100, {**IVA16, "retiene_isr": 0.1})

    def test_descuento_mayor_al_importe(self):
        self.assertError(
            "El descuento (150.00) es mayor que el importe (100.00)",
            calcular_partida,
            Partida(1, Decimal("100.00"), IVA16, descuento=Decimal("150.00")),
        )

    def test_descuento_negativo_doble_o_porcentaje_fuera_de_rango(self):
        self.assertError("El descuento no puede ser negativo", Partida, 1, 100, IVA16, descuento=Decimal("-1"))
        self.assertError("no los dos", Partida, 1, 100, IVA16, descuento=1, descuento_porcentaje=10)
        self.assertError("entre 0 y 100", Partida, 1, 100, IVA16, descuento_porcentaje=150)

    def test_retencion_de_iva_mayor_al_iva_trasladado(self):
        partida = Partida(1, 100, {"objeto_impuesto": "02", "iva": "8", "retiene_iva": Decimal("0.106667")})
        self.assertError("La retención de IVA (10.67) es mayor que el IVA trasladado (8.00)", calcular_partida, partida)

    def test_retencion_mayor_al_importe(self):
        self.assertError("mayor que 1: el impuesto superaría", Partida, 1, 100, {**IVA16, "retiene_isr": 10})

    def test_retener_iva_sin_iva(self):
        for iva in ("0", "exento"):
            partida = Partida(1, 100, {"objeto_impuesto": "02", "iva": iva, "retiene_iva": Decimal("0.04")})
            self.assertError("No se puede retener IVA", calcular_partida, partida)

    def test_ieps_escrito_como_porcentaje(self):
        self.assertError("Escríbela como fracción", Partida, 1, 100, {**IVA16, "ieps_tasa": 8})

    def test_objeto_de_impuesto_no_soportado_o_invalido(self):
        self.assertError("«03» aún no soportado", Partida, 1, 100, {"objeto_impuesto": "03", "iva": "16"})
        self.assertError("«99» inválido", Partida, 1, 100, {"objeto_impuesto": "99", "iva": "16"})

    def test_demasiados_decimales(self):
        self.assertError("hasta 6 decimales", Partida, Decimal("1.0000001"), 100, IVA16)
        self.assertError("hasta 2 decimales", calcular_partida, Partida(1, 100, IVA16, descuento=Decimal("0.001")))

    def test_cifras_enormes_dan_error_del_dato_y_no_invalid_operation(self):
        """Consejo sobre la pieza: «1e30» llegaba a quantize, que pasa de 28 dígitos y lanzaba InvalidOperation (un 500)."""
        self.assertError("Cantidad: «1e30» es demasiado grande", Partida, "1e30", 1, IVA16)
        self.assertError("Precio unitario: «1E+30» es demasiado grande", Partida, 1, Decimal("1e30"), IVA16)
        self.assertError("Descuento: «1e30» es demasiado grande", Partida, 1, 1, IVA16, descuento="1e30")
        enorme = Partida(Decimal("999999999999"), Decimal("999999999999"), IVA16)
        self.assertEqual(calcular_partida(enorme).importe, Decimal("999999999998000000000001.00"))
        self.assertError("demasiado grande", calcular_partida, enorme, redondeo="documento")

    def test_desglose_sin_objeto_o_en_cero_no_divide_ni_se_queda_sin_base(self):
        """Consejo sobre la pieza: decía que el factor podía ser cero y que `_candidatas` podía volver vacía."""
        for fiscal in ({"objeto_impuesto": "01"}, IVA16, {**IVA16, "iva": "exento"}):
            for precio in (0, Decimal("0.01"), 100):
                calculada = calcular_partida(Partida(3, precio, fiscal, precio_incluye_impuestos=True))
                self.assertEqual(calculada.total, Decimal(precio) * 3)

    def test_documento_vacio_redondeo_y_moneda(self):
        self.assertError("no tiene partidas", calcular, [])
        self.assertError("Redondeo «linea» inválido", calcular, [Partida(1, 100, IVA16)], redondeo="linea")
        self.assertError("Moneda «ABC»", calcular, [Partida(1, 100, IVA16)], moneda="ABC")

    def test_el_error_del_documento_dice_la_partida(self):
        partidas = [Partida(1, 100, IVA16), Partida(1, 100, IVA16, descuento=200)]
        self.assertError("Partida 2: El descuento", calcular, partidas)

    def test_retencion_cero_es_no_retiene(self):
        fiscal = ConfiguracionFiscal.desde_dict({**IVA16, "retiene_isr": Decimal("0"), "otra_llave": "x"})
        self.assertIsNone(fiscal.retiene_isr)

    def test_objeto_01_ignora_la_configuracion_de_impuestos(self):
        fiscal = ConfiguracionFiscal.desde_dict({"objeto_impuesto": "01", "iva": "16", "retiene_isr": Decimal("0.1")})
        self.assertEqual((fiscal.ieps_tasa, fiscal.retiene_iva, fiscal.retiene_isr), (None, None, None))


class ResumenParaCfdi(SimpleTestCase):
    def test_honorarios(self):
        d = calcular([Partida(1, Decimal("10000.00"), HONORARIOS)])
        self.assertEqual(
            resumen_para_cfdi(d),
            {
                "TotalImpuestosRetenidos": "2066.67",
                "TotalImpuestosTrasladados": "1600.00",
                "Retenciones": [{"Impuesto": "001", "Importe": "1000.00"}, {"Impuesto": "002", "Importe": "1066.67"}],
                "Traslados": [
                    {
                        "Base": "10000.00",
                        "Impuesto": "002",
                        "TipoFactor": "Tasa",
                        "TasaOCuota": "0.160000",
                        "Importe": "1600.00",
                    }
                ],
            },
        )

    def test_solo_exento_no_lleva_total_trasladado(self):
        d = calcular([Partida(1, 350, {"objeto_impuesto": "02", "iva": "exento"})])
        self.assertEqual(
            resumen_para_cfdi(d), {"Traslados": [{"Base": "350.00", "Impuesto": "002", "TipoFactor": "Exento"}]}
        )

    def test_tasa_cero_si_lleva_total_trasladado(self):
        d = calcular([Partida(1, 100, {"objeto_impuesto": "02", "iva": "0"})])
        resumen = resumen_para_cfdi(d)
        self.assertEqual(resumen["TotalImpuestosTrasladados"], "0.00")
        self.assertEqual(resumen["Traslados"][0]["TasaOCuota"], "0.000000")
        self.assertEqual(resumen["Traslados"][0]["Importe"], "0.00")

    def test_por_documento_redondea_el_grupo(self):
        d = calcular([Partida(1, Decimal("10.03"), IVA16)] * 7, redondeo="documento")
        self.assertEqual(resumen_para_cfdi(d)["Traslados"][0]["Importe"], "11.23")

    def test_no_objeto_no_tiene_nodo(self):
        d = calcular([Partida(1, 100, {"objeto_impuesto": "01"})])
        self.assertEqual(resumen_para_cfdi(d), {})
