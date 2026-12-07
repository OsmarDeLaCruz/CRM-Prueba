"""Una entrada de existencia lleva costo: ajuste manual, conteo físico, importación y devolución no entran a cero."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.importar import ErrorDeFila
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Conteo, Existencia, Movimiento

from almacen import servicios as s
from almacen.models import FichaProducto
from catalogos.importaciones import ImportarProductos
from nucleo.models import Parametros
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Comun(Base):
    def setUp(self):
        self.u = self.usuario("direccion", "dueno@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.almacen = s.almacen_de(self.coe)
        self.p = fabrica.producto("E2E-EXI", costo="0")
        self.client.force_login(self.u)

    def ficha(self, costo="250", moneda="MXN"):
        FichaProducto.objects.update_or_create(producto=self.p, defaults={"costo_ultimo": D(costo), "moneda_costo": moneda})

    def promedio(self):
        return Existencia.objects.get(producto=self.p, almacen=self.almacen).costo_promedio

    def ultimo(self):
        return Movimiento.objects.filter(producto=self.p).order_by("-pk").first()


class AjusteManual(Comun):
    def ajustar(self, cantidad="10", modo="nueva", **extra):
        datos = {"producto": self.p.codigo, "empresa": self.coe.pk, "modo": modo, "cantidad": cantidad, "motivo": "Conteo"}
        return self.client.post(reverse("almacen:ajuste"), {**datos, **extra})

    def test_toma_el_costo_del_producto(self):
        self.p.costo = D("114")
        self.p.save(update_fields=["costo"])
        self.assertEqual(self.ajustar().status_code, 302)
        self.assertEqual(self.ultimo().costo_unitario, D("114"))
        self.assertEqual(self.promedio(), D("114"))

    def test_sin_costo_del_producto_toma_el_ultimo_de_la_ficha(self):
        self.ficha()
        self.assertEqual(self.ajustar().status_code, 302)
        self.assertEqual(self.promedio(), D("250"))

    def test_el_ultimo_costo_en_dolares_entra_en_pesos(self):
        parametros = Parametros.actuales()
        parametros.tc_usd = D("18")
        parametros.save()
        self.ficha("10", "USD")
        self.assertEqual(self.ajustar().status_code, 302)
        self.assertEqual(self.promedio(), D("180"))

    def test_dolares_sin_tipo_de_cambio_no_es_un_costo_conocido(self):
        parametros = Parametros.actuales()
        parametros.tc_usd = D("0")
        parametros.save()
        self.ficha("10", "USD")
        self.assertEqual(self.ajustar().status_code, 422)
        self.assertFalse(Movimiento.objects.filter(producto=self.p).exists())

    def test_un_costo_enviado_por_fuera_de_la_pantalla_se_ignora(self):
        """2026-11-13: el almacenista no captura el costo; entra siempre al conocido del producto."""
        self.ficha()
        self.assertEqual(self.ajustar(costo="300.50").status_code, 302)
        self.assertEqual(self.promedio(), D("250"))
        self.assertNotIn("costo", self.client.get(reverse("almacen:ajuste")).context["form"].fields)

    def test_sin_costo_conocido_no_entra_y_dice_que_lo_capturen_en_la_ficha(self):
        r = self.ajustar()
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "pide que lo capturen en su ficha", status_code=422)
        self.assertFalse(Movimiento.objects.filter(producto=self.p).exists())
        self.p.costo = D("99")
        self.p.save(update_fields=["costo"])
        self.assertEqual(self.ajustar().status_code, 302)
        self.assertEqual(self.promedio(), D("99"))

    def test_no_diluye_el_promedio_al_recibir_despues(self):
        self.p.costo = D("114")
        self.p.save(update_fields=["costo"])
        self.ajustar("2")
        inventario.entrada(self.p, self.almacen, D("2"), D("114"), motivo="Recepción")
        self.assertEqual(self.promedio(), D("114"))

    def test_lo_que_baja_no_pide_costo_y_sale_al_promedio(self):
        inventario.entrada(self.p, self.almacen, D("5"), D("0"), motivo="Existencia vieja a cero")
        self.assertEqual(self.ajustar("-2", "diferencia").status_code, 302)
        self.assertEqual(self.ultimo().costo_unitario, D("0"))
        self.assertEqual(inventario.existencia(self.p, self.almacen), 3)

    def test_con_existencia_y_sin_costo_de_catalogo_usa_su_promedio(self):
        inventario.entrada(self.p, self.almacen, D("5"), D("40"), motivo="Inicial")
        self.assertEqual(self.ajustar("2", "diferencia").status_code, 302)
        self.assertEqual(self.ultimo().costo_unitario, D("40"))

    def test_la_pantalla_no_muestra_ningun_costo_a_nadie(self):
        self.ficha("987")
        url = reverse("almacen:ajuste") + f"?producto={self.p.pk}"
        self.assertNotContains(self.client.get(url), "987")
        self.client.force_login(self.usuario("almacen", "almacen@prueba.mx"))
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "987")


class ConteoFisico(Comun):
    def conteo(self, contado="10"):
        conteo = inventario.crear_conteo(self.almacen, usuario=self.u)
        inventario.capturar_conteo(conteo, {conteo.partidas.get(producto=self.p).pk: D(contado)}, self.u)
        return Conteo.objects.get(pk=conteo.pk)

    def aplicar(self, conteo):
        return self.client.post(reverse("almacen:conteo_aplicar", args=[conteo.pk]))

    def test_sobrante_toma_el_ultimo_de_la_ficha(self):
        self.ficha()
        conteo = self.conteo()
        self.aplicar(conteo)
        conteo.refresh_from_db()
        self.assertEqual(conteo.estado, "aplicado")
        movimiento = self.ultimo()
        self.assertEqual((movimiento.costo_unitario, movimiento.cantidad), (D("250"), D("10")))
        self.assertEqual(movimiento.motivo, f"Conteo físico {conteo.folio}")
        self.assertEqual(movimiento.referencia_id, str(conteo.pk))
        partida = conteo.partidas.get(producto=self.p)
        self.assertEqual((partida.sistema, partida.contado), (D("0"), D("10")))

    def test_sobrante_sobre_existencia_a_cero_entra_al_costo_conocido(self):
        inventario.entrada(self.p, self.almacen, D("5"), D("0"), motivo="Existencia vieja a cero")
        self.ficha()
        self.aplicar(self.conteo("8"))
        self.assertEqual(inventario.existencia(self.p, self.almacen), 8)
        self.assertEqual(self.ultimo().costo_unitario, D("250"))

    def test_sin_costo_conocido_no_se_aplica_nada_y_dice_cual(self):
        otro = fabrica.producto("E2E-OTRO", costo="50", existencia=4)
        conteo = inventario.crear_conteo(self.almacen, usuario=self.u)
        inventario.capturar_conteo(conteo, {conteo.partidas.get(producto=self.p).pk: D("10"),
                                            conteo.partidas.get(producto=otro).pk: D("6")}, self.u)  # fmt: skip
        with self.assertRaisesMessage(ValidationError, "E2E-EXI"):
            s.aplicar_conteo(conteo, self.u)
        self.aplicar(conteo)
        conteo.refresh_from_db()
        self.assertEqual(conteo.estado, "abierto")
        self.assertEqual(inventario.existencia(otro, self.almacen), 4)
        self.assertEqual(inventario.existencia(self.p, self.almacen), 0)

    def test_con_promedio_o_a_la_baja_sigue_igual(self):
        inventario.entrada(self.p, self.almacen, D("5"), D("40"), motivo="Inicial")
        self.aplicar(self.conteo("7"))
        self.assertEqual(self.ultimo().costo_unitario, D("40"))
        self.aplicar(self.conteo("1"))
        self.assertEqual(inventario.existencia(self.p, self.almacen), 1)
        self.assertEqual(self.ultimo().costo_unitario, D("40"))


class Importacion(Comun):
    def test_existencia_sin_costo_es_error_de_fila(self):
        fila = {"codigo": "imp-1", "nombre": "Sello", "existencia": D("4")}
        with self.assertRaisesMessage(ErrorDeFila, "costo"):
            ImportarProductos(self.u).revisar(fila, None)
        with self.assertRaisesMessage(ErrorDeFila, "costo"):
            ImportarProductos(self.u).revisar({**fila, "costo_unitario": D("0")}, None)
        ImportarProductos(self.u).revisar({**fila, "existencia": D("0")}, None)
        ImportarProductos(self.u).revisar({**fila, "costo_unitario": D("10")}, None)

    def test_en_dolares_sin_tipo_de_cambio_es_error_de_fila(self):
        parametros = Parametros.actuales()
        parametros.tc_usd = D("0")
        parametros.save()
        fila = {"codigo": "imp-1", "nombre": "Sello", "existencia": D("4"), "costo_unitario": D("10"), "moneda_costo": "USD"}
        with self.assertRaisesMessage(ErrorDeFila, "tipo de cambio"):
            ImportarProductos(self.u).revisar(fila, None)

    def test_en_dolares_entra_en_pesos(self):
        from djangom.catalogo.models import Producto

        parametros = Parametros.actuales()
        parametros.tc_usd = D("18")
        parametros.save()
        ImportarProductos(self.u, razon_social=self.coe).guardar(
            {"codigo": "IMP-1", "nombre": "Sello", "existencia": D("4"), "costo_unitario": D("10"), "moneda_costo": "USD"},
            None,
        )  # fmt: skip
        nuevo = Producto.objects.get(codigo="IMP-1")
        self.assertEqual(Existencia.objects.get(producto=nuevo, almacen=self.almacen).costo_promedio, D("180"))

    def test_producto_existente_no_mete_existencia_y_no_pide_costo(self):
        ImportarProductos(self.u).revisar({"codigo": self.p.codigo, "nombre": "Sello", "existencia": D("4")}, self.p)
