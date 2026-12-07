"""Casos dorados del dinero de producción: requerido, estándar, absorción de avances parciales y variación."""

from decimal import Decimal as D

from django.test import SimpleTestCase

from djangom.produccion.costos import Bolsa, absorber, costo_estandar, costo_unitario, importe, requerido, variacion


class RequeridoTests(SimpleTestCase):
    def test_con_y_sin_merma(self):
        self.assertEqual(requerido(D("2"), D("0"), D("10")), D("20.0000"))
        self.assertEqual(requerido(D("4"), D("10"), D("10")), D("44.0000"))
        self.assertEqual(requerido(D("0.0125"), D("2.5"), D("3")), D("0.0384"))

    def test_lo_muy_chico_no_se_vuelve_cero(self):
        self.assertEqual(requerido(D("0.0001"), D("0"), D("0.0001")), D("0.0001"))


class EstandarTests(SimpleTestCase):
    def test_suma_de_renglones(self):
        self.assertEqual(costo_estandar([(D("20"), D("50")), (D("44"), D("2"))]), D("1088.0000"))
        self.assertEqual(costo_estandar([]), D("0"))

    def test_importe_redondea_mitad_arriba(self):
        self.assertEqual(importe(D("3"), D("0.33335")), D("1.0001"))
        self.assertEqual(importe(D("0.5"), D("0.0001")), D("0.0001"))


class AbsorcionTests(SimpleTestCase):
    def bolsa(self, consumido="100", importe="1000", absorbido="0", requerido="100", clave="a"):
        return Bolsa(clave, D(requerido), D(consumido), D(importe), D(absorbido))

    def test_todo_consumido_de_entrada_reparte_parejo(self):
        primero = absorber([self.bolsa()], D("10"), D("0"), D("4"), False)
        self.assertEqual(primero, {"a": D("400.0000")})
        segundo = absorber([self.bolsa(absorbido="400")], D("10"), D("4"), D("6"), True)
        self.assertEqual(segundo, {"a": D("600")})

    def test_consumir_y_producir_por_tandas_no_castiga_a_las_siguientes(self):
        """40 de 100 a $10 cubren 4 de 10: las 4 absorben todo lo consumido, $100 c/u; los otros 60 a $12 van a las 6."""
        primero = absorber([self.bolsa("40", "400")], D("10"), D("0"), D("4"), False)
        self.assertEqual(primero, {"a": D("400.0000")})
        segundo = absorber([self.bolsa("100", "1120", "400")], D("10"), D("4"), D("6"), True)
        self.assertEqual(segundo, {"a": D("720")})

    def test_cada_material_a_su_ritmo(self):
        """Tabla toda consumida y tornillo sin empezar: la mitad de las piezas absorbe la mitad de la tabla y nada más."""
        bolsas = [self.bolsa(clave="tabla"), self.bolsa("0", "0", clave="tornillo")]
        self.assertEqual(absorber(bolsas, D("10"), D("0"), D("5"), False), {"tabla": D("500.0000"), "tornillo": D("0.0000")})

    def test_producir_mas_de_lo_que_cubre_no_absorbe_de_mas(self):
        desglose = absorber([self.bolsa("10", "100")], D("10"), D("0"), D("5"), False)
        self.assertEqual(desglose, {"a": D("100.0000")})

    def test_la_merma_real_cuesta_sin_cubrir_unidades(self):
        """Salieron 50 piezas buenas ($500) y 10 de merma ($100): cubren 5 de 10 y las 5 cargan los $600."""
        desglose = absorber([self.bolsa("50", "600")], D("10"), D("0"), D("5"), False)
        self.assertEqual(desglose, {"a": D("600.0000")})

    def test_el_final_absorbe_lo_que_quede_y_la_suma_es_exacta(self):
        """Tercios: tres avances de 1 sobre $100 suman $100 exactos aunque cada uno se redondee."""
        bolsa, absorbido = self.bolsa("3", "100", requerido="3"), D("0")
        for producido, final in ((0, False), (1, False), (2, True)):
            actual = Bolsa("a", bolsa.requerido, bolsa.consumido, bolsa.importe, absorbido)
            absorbido += absorber([actual], D("3"), D(producido), D("1"), final)["a"]
        self.assertEqual(absorbido, D("100"))

    def test_costo_unitario_a_cuatro_decimales(self):
        self.assertEqual(costo_unitario(D("100"), D("3")), D("33.3333"))
        self.assertEqual(costo_unitario(D("0"), D("3")), D("0.0000"))


class VariacionTests(SimpleTestCase):
    def test_desfavorable_sobre_lo_producido(self):
        v = variacion(D("1088"), D("10"), D("10"), D("1332"))
        self.assertEqual((v.estandar, v.diferencia, v.fraccion), (D("1088.0000"), D("244.0000"), D("0.2243")))

    def test_terminada_en_corto_se_mide_contra_lo_que_produjo(self):
        v = variacion(D("1000"), D("10"), D("8"), D("1000"))
        self.assertEqual((v.estandar, v.diferencia, v.fraccion), (D("800.0000"), D("200.0000"), D("0.2500")))

    def test_sin_estandar_no_hay_fraccion(self):
        v = variacion(D("0"), D("10"), D("10"), D("5"))
        self.assertEqual((v.diferencia, v.fraccion), (D("5.0000"), None))
