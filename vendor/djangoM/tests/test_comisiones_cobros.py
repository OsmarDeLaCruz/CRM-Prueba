"""La fuente de referencia sobre cobros de djangom.pagos y las comisiones en dos organizaciones.

Los montos dorados salen del producto «Libro» de tests/ventas_base.py: $50 sin IVA, y «con_iva» a $100 más 16 %.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import models
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.comisiones import fuentes, servicios
from djangom.comisiones.models import Comision, PeriodoComision, ReglaComision
from djangom.organizacion.models import Membresia
from djangom.organizacion.servicios import asignar_huerfanos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago
from djangom.permisos import registro
from djangom.ventas import notas
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta
from tests.organizacion_base import ACTIVA, DosOrganizaciones
from tests.pagos_base import Base as PagosBase
from tests.pagos_base import D
from tests.ventas_base import partida, producto

HOY = timezone.localdate


def mes_actual():
    return HOY().replace(day=1)


class CobrosTests(PagosBase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("jefe_comisiones", "Jefe", {"comisiones": "administrar", "pagos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.jefa = cls.usuario("jefa_c", "jefe_comisiones")

    def setUp(self):
        servicios.crear_regla({"nombre": "General", "porcentaje": D("10"), "vigente_desde": date(2020, 1, 1)}, self.jefa)

    def calcular(self):
        return servicios.calcular(mes_actual(), self.jefa)

    def test_el_cobro_comisiona_para_el_vendedor(self):
        pedido = self.pedido_de(4)
        pagos.registrar_cobro(self.cliente, "150", documentos=[(pedido, "150")], forma_pago="03", usuario=self.tesorero)
        self.assertEqual(self.calcular()["creadas"], 1)
        c = Comision.objects.get()
        self.assertEqual((c.comisionista, c.base, c.monto, c.fuente), (self.vendedor, D("150.00"), D("15.00"), "cobros"))
        self.assertIn(pedido.folio, c.referencia)

    def test_recalcular_no_duplica(self):
        pedido = self.pedido_de(4)
        pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", usuario=self.tesorero)
        self.calcular()
        hecho = self.calcular()
        self.assertEqual((hecho["creadas"], hecho["reversas"], hecho["sin_cambios"]), (0, 0, 1))

    def test_sin_impuestos_y_en_moneda_base(self):
        con_iva = producto("IVA", "100", iva="16")
        venta = self.pedido_de(1, precio="100")
        venta_iva = self._pedido_con(con_iva)
        self.assertEqual(venta_iva.total, D("116.00"))
        pagos.registrar_cobro(self.cliente, "58", documentos=[(venta_iva, "58")], forma_pago="03", usuario=self.tesorero)
        pagos.registrar_cobro(self.cliente, "10", documentos=[(venta, "10")], forma_pago="03", usuario=self.tesorero,
                              moneda="MXN", tipo_cambio=1)  # fmt: skip
        self.calcular()
        self.assertEqual(sorted(c.base for c in Comision.objects.all()), [D("10.00"), D("50.00")])

    def _pedido_con(self, prod):
        return ventas.aceptar(
            ventas.guardar_borrador(None, self.vendedor, {"cliente": self.cliente}, [partida(prod, "1")]), self.vendedor
        )

    def test_el_reverso_de_pagos_revierte_la_comision(self):
        pedido = self.pedido_de(4)
        fila = pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03",
                                     usuario=self.tesorero)[0]  # fmt: skip
        self.calcular()
        pagos.revertir(fila, "Se capturó mal", self.tesorero)
        hecho = self.calcular()
        self.assertEqual(hecho["reversas"], 1)
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("0.00"))
        self.assertEqual(self.calcular()["reversas"], 0)

    def test_reverso_de_un_mes_ya_cerrado(self):
        anterior = (mes_actual() - timedelta(days=1)).replace(day=1)
        pedido = self.pedido_de(4, aceptado=anterior)
        fila = pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", fecha=anterior,
                                     usuario=self.tesorero)[0]  # fmt: skip
        servicios.calcular(anterior, self.jefa)
        servicios.cerrar_periodo(anterior, self.jefa)
        pagos.revertir(fila, "Se capturó mal", self.tesorero)
        self.assertEqual(self.calcular()["reversas"], 1)
        reversa = Comision.objects.get(tipo="reversa")
        self.assertEqual((reversa.periodo, reversa.monto), (mes_actual(), D("-20.00")))
        self.assertEqual(PeriodoComision.objects.get(mes=anterior).total, D("20.00"))

    def test_anticipo_comisiona_al_aplicarse_y_no_antes(self):
        anticipo = pagos.registrar_cobro(self.cliente, "100", anticipo=True, forma_pago="03", usuario=self.tesorero)[0]
        self.assertEqual(self.calcular()["creadas"], 0)
        pagos.aplicar_anticipo(anticipo, self.pedido_de(2), "100", self.tesorero)
        self.assertEqual(self.calcular()["creadas"], 1)
        self.assertEqual(Comision.objects.get().monto, D("10.00"))

    def test_una_devolucion_sobre_la_venta_resta(self):
        pedido = self.pedido_de(4)
        pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", usuario=self.tesorero)
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        pagos.registrar_devolucion(self.cliente, "50", documento=pedido, forma_pago="03", usuario=self.tesorero)
        self.calcular()
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("15.00"))

    def cobrado_en_dolares(self):
        pedido = self.pedido_de(2, precio="50", moneda="USD", tipo_cambio=D("18"))
        pagos.registrar_cobro(self.cliente, "100", documentos=[(pedido, "100")], forma_pago="03", usuario=self.tesorero,
                              moneda="USD", tipo_cambio=D("18"))  # fmt: skip
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        return pedido

    def test_devolucion_en_dolares_resta_a_su_tipo_de_cambio(self):
        """Venta USD a 18: 100 USD son base 1800 y devolver 40 USD resta 720, no 40."""
        pedido = self.cobrado_en_dolares()
        fila = pagos.registrar_devolucion(self.cliente, "40", documento=pedido, forma_pago="03", usuario=self.tesorero,
                                          moneda="USD")[0]  # fmt: skip
        self.assertEqual(fila.tipo_cambio, D("18"))
        self.calcular()
        self.assertEqual(sorted(c.base for c in Comision.objects.all()), [D("-720.00"), D("1800.00")])

    def test_el_tipo_de_cambio_de_la_devolucion_se_puede_capturar(self):
        pedido = self.cobrado_en_dolares()
        fila = pagos.registrar_devolucion(self.cliente, "40", documento=pedido, forma_pago="03", usuario=self.tesorero,
                                          moneda="USD", tipo_cambio=D("19"))[0]  # fmt: skip
        self.assertEqual(fila.tipo_cambio, D("19"))
        with self.assertRaises(ValidationError):
            pagos.registrar_devolucion(self.cliente, "1", documento=pedido, forma_pago="03", usuario=self.tesorero,
                                       moneda="USD", tipo_cambio=D("-1"))  # fmt: skip

    def test_la_devolucion_del_saldo_a_favor_lleva_el_tipo_de_cambio_del_anticipo(self):
        pagos.registrar_cobro(self.cliente, "100", anticipo=True, forma_pago="03", usuario=self.tesorero, moneda="USD",
                              tipo_cambio=D("18"))  # fmt: skip
        fila = pagos.registrar_devolucion(self.cliente, "40", forma_pago="03", usuario=self.tesorero, moneda="USD")[0]
        self.assertEqual(fila.tipo_cambio, D("18"))

    def test_una_nota_sin_reembolso_no_baja_la_comision(self):
        """Decisión pendiente del usuario: la comisión sale de cobros, no de lo que la venta sigue exigiendo."""
        pedido = self.pedido_de(4)
        pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", usuario=self.tesorero)
        notas.emitir(pedido, self.gerente, {pedido.partidas.get().pk: D("1")}, "Regresó")
        self.calcular()
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("20.00"))

    def regla_fija(self):
        ReglaComision.objects.all().delete()
        servicios.crear_regla(
            {"nombre": "Fija", "modo": "monto", "monto": D("250"), "vigente_desde": date(2020, 1, 1)}, self.jefa
        )

    def test_una_devolucion_parcial_no_revierte_el_monto_fijo(self):
        """Decisión comisiones-monto-fijo-devolucion (2026-11-08): la base negativa parcial no paga ni descuenta el fijo."""
        self.regla_fija()
        pedido = self.pedido_de(4)
        pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", usuario=self.tesorero)
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        pagos.registrar_devolucion(self.cliente, "50", documento=pedido, forma_pago="03", usuario=self.tesorero)
        self.calcular()
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("250.00"))

    def test_la_devolucion_total_revierte_el_monto_fijo(self):
        """Decisión comisiones-monto-fijo-devolucion (2026-11-08): devuelta por completo, el fijo se revierte como el
        porcentaje. Dos cobros pagaron dos fijos; las dos devoluciones parciales y luego la que deja en cero quitan los dos,
        y la que deja en cero es la única que descuenta."""
        self.regla_fija()
        pedido = self.pedido_de(4)
        for monto in ("120", "80"):
            pagos.registrar_cobro(self.cliente, monto, documentos=[(pedido, monto)], forma_pago="03", usuario=self.tesorero)
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        pagos.registrar_devolucion(self.cliente, "150", documento=pedido, forma_pago="03", usuario=self.tesorero)
        self.calcular()
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("500.00"))
        ultima = pagos.registrar_devolucion(self.cliente, "50", documento=pedido, forma_pago="03", usuario=self.tesorero)[0]
        self.calcular()
        self.assertEqual(sum(c.monto for c in Comision.objects.all()), D("0.00"))
        self.assertEqual(Comision.objects.get(clave=f"pago:{ultima.pk}").monto, D("-500.00"))

    def devolucion_total_con_reglas(self, *reglas):
        """Un cobro el mes pasado y otro este, y la devolución de todo este mes. `reglas`: (datos de la regla del mes pasado,
        datos de la de este). Da la comisión de la devolución."""
        ReglaComision.objects.all().delete()
        anterior = (mes_actual() - timedelta(days=1)).replace(day=1)
        cierre = mes_actual() - timedelta(days=1)
        servicios.crear_regla({"nombre": "Antes", "vigente_desde": date(2020, 1, 1), "vigente_hasta": cierre,
                               **reglas[0]}, self.jefa)  # fmt: skip
        servicios.crear_regla({"nombre": "Ahora", "vigente_desde": mes_actual(), **reglas[1]}, self.jefa)
        pedido = self.pedido_de(4, aceptado=anterior)
        pagos.registrar_cobro(self.cliente, "120", documentos=[(pedido, "120")], forma_pago="03", fecha=anterior,
                              usuario=self.tesorero)  # fmt: skip
        pagos.registrar_cobro(self.cliente, "80", documentos=[(pedido, "80")], forma_pago="03", usuario=self.tesorero)
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        fila = pagos.registrar_devolucion(self.cliente, "200", documento=pedido, forma_pago="03", usuario=self.tesorero)[0]
        self.calcular()
        return Comision.objects.get(clave=f"pago:{fila.pk}").monto

    def test_la_devolucion_total_no_revierte_un_fijo_que_no_se_pago(self):
        """Consejo sobre 3dbf07a, caso a: el cobro que se rigió por porcentaje antes de entrar la regla fija no pagó fijo,
        y la devolución total solo descuenta el del cobro que sí (antes descontaba dos: -500)."""
        monto = self.devolucion_total_con_reglas({"porcentaje": D("10")}, {"modo": "monto", "monto": D("250")})
        self.assertEqual(monto, D("-250.00"))

    def test_la_devolucion_total_revierte_el_fijo_de_la_regla_de_cada_cobro(self):
        """Consejo sobre 3dbf07a: si el fijo pasó de 250 a 300, se descuenta lo que pagó cada cobro, 250 + 300, y no dos
        veces el de la regla vigente en la fecha de la devolución (antes: -600)."""
        monto = self.devolucion_total_con_reglas({"modo": "monto", "monto": D("250")}, {"modo": "monto", "monto": D("300")})
        self.assertEqual(monto, D("-550.00"))

    def test_un_cobro_con_base_en_cero_no_cuenta_como_fijo_pagado(self):
        """Consejo sobre 3dbf07a, caso c: el cobro cuya base sin impuestos redondea a 0.00 no pagó el fijo, así que la
        devolución total descuenta uno y no dos (antes: -500). Venta de 200 con 199 de descuento: 0.99 cobrados son
        0.00495 de base."""
        self.regla_fija()
        pedido = self.pedido_de(4)
        Venta.objects.filter(pk=pedido.pk).update(descuento=D("199"))
        for monto in ("0.99", "199.01"):
            pagos.registrar_cobro(self.cliente, monto, documentos=[(pedido, monto)], forma_pago="03", usuario=self.tesorero)
        ventas.cancelar(pedido, self.gerente, "Se canceló")
        fila = pagos.registrar_devolucion(self.cliente, "200", documento=pedido, forma_pago="03", usuario=self.tesorero)[0]
        self.calcular()
        self.assertEqual(sorted(c.monto for c in Comision.objects.all()), [D("-250.00"), D("0.00"), D("250.00")])
        self.assertEqual(Comision.objects.get(clave=f"pago:{fila.pk}").monto, D("-250.00"))

    def test_marcar_pagada_escribe_su_fila_en_pagos(self):
        anterior = (mes_actual() - timedelta(days=1)).replace(day=1)
        pedido = self.pedido_de(4, aceptado=anterior)
        pagos.registrar_cobro(self.cliente, "200", documentos=[(pedido, "200")], forma_pago="03", fecha=anterior,
                              usuario=self.tesorero)  # fmt: skip
        servicios.calcular(anterior, self.jefa)
        servicios.cerrar_periodo(anterior, self.jefa)
        filas = Pago.objects.count()
        servicios.marcar_pagadas([Comision.objects.get().pk], "NOM-1", self.jefa)
        self.assertEqual(Pago.objects.count(), filas + 1)
        self.assertEqual(Comision.objects.get().pago.persona, Comision.objects.get().comisionista)


class DosOrganizacionesTests(DosOrganizaciones):
    """`uno` solo en A, `dos` solo en B, `ambos` en las dos, `jefa` con todo."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("jefe_comisiones", "Jefe", {"comisiones": "administrar", "pagos": "administrar", "organizacion": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.jefe_a = cls.usuario("jefe_a", "jefe_comisiones")
        cls.jefe_b = cls.usuario("jefe_b", "jefe_comisiones")
        Membresia.objects.create(usuario=cls.jefe_a, organizacion=cls.a)
        Membresia.objects.create(usuario=cls.jefe_b, organizacion=cls.b)

    def regla_en(self, org, porcentaje):
        with contexto.usar(organizacion=org.pk):
            return servicios.crear_regla(
                {"nombre": f"Regla {org.nombre}", "porcentaje": D(porcentaje), "vigente_desde": date(2020, 1, 1)}, None
            )

    def preparar(self):
        self.regla_en(self.a, "10")
        self.regla_en(self.b, "20")
        pedido_a, pedido_b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.cobro([(pedido_a, "100")])
        self.cobro([(pedido_b, "100")])

    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")

    def test_cada_una_calcula_lo_suyo_con_su_regla(self):
        self.preparar()
        self.assertEqual(servicios.calcular(mes_actual(), self.jefe_a)["creadas"], 1)
        self.assertEqual(servicios.calcular(mes_actual(), self.jefe_b)["creadas"], 1)
        self.assertEqual(Comision.objects.get(organizacion=self.a).monto, D("10.00"))
        self.assertEqual(Comision.objects.get(organizacion=self.b).monto, D("20.00"))

    def test_recalcular_una_no_revierte_a_la_otra(self):
        self.preparar()
        servicios.calcular(mes_actual(), self.jefe_a)
        servicios.calcular(mes_actual(), self.jefe_b)
        self.assertEqual(servicios.calcular(mes_actual(), self.jefe_a)["reversas"], 0)
        self.assertEqual(Comision.objects.count(), 2)

    def test_sin_activa_pide_elegir(self):
        self.preparar()
        with self.assertRaises(ValidationError):
            servicios.calcular(mes_actual(), self.ambos)

    def test_cerrar_una_no_cierra_la_otra(self):
        mes = date(2025, 1, 1)
        servicios.cerrar_periodo(mes, self.jefe_a)
        with self.assertRaises(ValidationError):
            servicios.calcular(mes, self.jefe_a)
        self.assertEqual(servicios.calcular(mes, self.jefe_b)["creadas"], 0)
        self.assertEqual(PeriodoComision.objects.filter(mes=mes).count(), 2)

    def test_lo_de_otra_organizacion_da_no_encontrado(self):
        self.preparar()
        servicios.calcular(mes_actual(), self.jefe_a)
        servicios.calcular(mes_actual(), self.jefe_b)
        ajena = Comision.objects.get(organizacion=self.b)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("comisiones.detalle", self.jefe_a, {"id": ajena.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("comisiones.marcar_pagadas", self.jefe_a, {"ids": [ajena.pk], "referencia": "P"})
        regla_ajena = ajena.regla
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("comisiones.regla_detalle", self.jefe_a, {"id": regla_ajena.pk})
        filas = self.correr("comisiones.listado", self.jefe_a, {"mes": f"{mes_actual():%Y-%m}"}).valor
        self.assertEqual([c["id"] for c in filas["comisiones"]], [Comision.objects.get(organizacion=self.a).pk])
        periodos = self.correr("comisiones.periodos", self.jefe_a).valor["periodos"]
        self.assertEqual({p["organizacion"] for p in periodos}, {self.a.pk})

    def test_la_regla_sin_organizacion_aplica_a_las_dos_y_pierde_con_la_propia(self):
        ReglaComision.objects.create(nombre="Global", porcentaje=D("5"), vigente_desde=date(2020, 1, 1))
        self.regla_en(self.a, "10")
        pedido_a, pedido_b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.cobro([(pedido_a, "100")])
        self.cobro([(pedido_b, "100")])
        servicios.calcular(mes_actual(), self.jefe_a)
        servicios.calcular(mes_actual(), self.jefe_b)
        self.assertEqual(Comision.objects.get(organizacion=self.a).monto, D("10.00"))
        self.assertEqual(Comision.objects.get(organizacion=self.b).monto, D("5.00"))


class HuerfanosTests(DosOrganizaciones):
    def test_asignar_huerfanos_no_choca_con_el_periodo_y_el_cierre_sigue(self):
        mes = date(2025, 1, 1)
        PeriodoComision.objects.create(mes=mes, estado="cerrado")
        PeriodoComision.objects.create(mes=mes, organizacion=self.a)
        fila = Comision(tipo="ajuste", periodo=mes, fecha=mes, comisionista=self.uno, monto=D("5"), motivo="x")
        fila.save()
        asignar_huerfanos(self.a, self.jefa)
        fila.refresh_from_db()
        self.assertEqual(fila.organizacion, self.a)
        self.assertEqual(PeriodoComision.objects.filter(mes=mes).count(), 2)
        with contexto.usar(organizacion=self.a.pk), self.assertRaises(ValidationError):
            servicios.ajustar(self.uno, mes, D("1"), "x", None)


@override_settings(ROOT_URLCONF="tests.comisiones_urls", MIDDLEWARE=ACTIVA["MIDDLEWARE"])
class CobrosSinOrganizacionTests(DosOrganizaciones):
    """Con dos organizaciones, un cobro sin ella no comisiona hasta asignarla: el cálculo lo dice y no cambia de monto."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("jefe_comisiones", "Jefe", {"comisiones": "administrar", "organizacion": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.jefe_a = cls.usuario("jefe_a", "jefe_comisiones")
        Membresia.objects.create(usuario=cls.jefe_a, organizacion=cls.a)

    def setUp(self):
        with contexto.usar(organizacion=self.a.pk):
            servicios.crear_regla({"nombre": "General", "porcentaje": D("10"), "vigente_desde": date(2020, 1, 1)}, None)
        self.cobro([(self.pedido_en(self.a), "100")])

    def calcular(self, **datos):
        entrada = {"mes": f"{mes_actual():%Y-%m}", **datos}
        return acciones.ejecutar("comisiones.calcular", self.jefe_a, entrada, via="mcp").valor

    def neto(self):
        return sum(Comision.objects.filter(organizacion=self.a).values_list("monto", flat=True), D("0"))

    def huerfanos(self):
        """Caso dorado: $100 de libros sin IVA, y $58 de una venta de $116 con IVA, que son $50 sin impuestos."""
        self.cobro([(self.huerfano(), "100")])
        con_iva = ventas.aceptar(
            ventas.guardar_borrador(
                None, self._jefa(), {"cliente": self.cliente}, [partida(producto("IVA", "100", iva="16"), "1")],
                organizacion=self.a,
            ),
            self._jefa(),
        )  # fmt: skip
        Venta.objects.filter(pk=con_iva.pk).update(organizacion=None)
        con_iva.refresh_from_db()
        self.assertEqual(con_iva.total, D("116.00"))
        self.cobro([(con_iva, "58")], monto="58")

    def test_sin_huerfanos_no_aparece(self):
        self.assertNotIn("sin_organizacion", self.calcular())

    def test_caso_dorado_cuenta_y_monto(self):
        self.huerfanos()
        self.assertEqual(
            self.calcular()["sin_organizacion"],
            [{"fuente": "cobros", "etiqueta": "Cobros de ventas", "cuantos": 2, "monto": D("150.00")}],
        )

    def test_no_cambia_el_monto_del_calculo(self):
        self.calcular()
        self.assertEqual(self.neto(), D("10.00"))
        self.huerfanos()
        hecho = self.calcular()
        self.assertEqual(self.neto(), D("10.00"))
        self.assertEqual((hecho["creadas"], hecho["reversas"], hecho["sin_cambios"]), (0, 0, 1))

    def test_un_cobro_de_otra_organizacion_no_es_omitido(self):
        self.cobro([(self.pedido_en(self.b), "100")])
        self.assertNotIn("sin_organizacion", self.calcular())

    def test_otro_mes_no_lo_cuenta(self):
        self.huerfanos()
        anterior = (mes_actual() - timedelta(days=1)).replace(day=1)
        self.assertNotIn("sin_organizacion", self.calcular(mes=f"{anterior:%Y-%m}"))

    def test_un_cobro_revertido_no_cuenta(self):
        self.cobro([(self.huerfano(), "100")])
        fila = Pago.objects.get(organizacion__isnull=True)
        pagos.revertir(fila, "Error", self._jefa())
        self.assertNotIn("sin_organizacion", self.calcular())

    def test_asignar_y_recalcular_lo_comisiona_y_quita_el_aviso(self):
        self.huerfanos()
        self.calcular()
        asignar_huerfanos(self.a, self._jefa())
        self.assertNotIn("sin_organizacion", self.calcular())
        self.assertEqual(self.neto(), D("25.00"))

    def test_la_devolucion_total_no_revierte_el_fijo_de_un_cobro_sin_organizacion(self):
        """Consejo sobre 3dbf07a, caso b: el cobro que quedó sin organización no comisionó en A, así que la devolución total
        en A descuenta un fijo y no dos (antes: -500)."""
        ReglaComision.objects.all().delete()
        with contexto.usar(organizacion=self.a.pk):
            servicios.crear_regla({"nombre": "Fija", "modo": "monto", "monto": D("250"),
                                   "vigente_desde": date(2020, 1, 1)}, None)  # fmt: skip
        pedido = self.pedido_en(self.a, "4")
        self.cobro([(pedido, "120")], monto="120")
        suelto = self.cobro([(pedido, "80")], monto="80")[0]
        models.QuerySet(Pago).filter(pk=suelto.pk).update(organizacion=None)
        ventas.cancelar(pedido, self._jefa(), "Se canceló")
        fila = pagos.registrar_devolucion(self.cliente, "200", documento=pedido, forma_pago="03", usuario=self._jefa())[0]
        self.assertEqual(fila.organizacion, self.a)
        self.calcular()
        self.assertEqual(Comision.objects.get(clave=f"pago:{fila.pk}").monto, D("-250.00"))

    def test_sin_organizacion_que_calcular_no_hay_omitidos(self):
        self.assertEqual(servicios._sin_organizacion(fuentes.todas(), mes_actual(), None), [])

    def test_la_pantalla_lo_dice_solo_si_los_hay(self):
        self.client.force_login(self.jefe_a)
        url = reverse("djangom_comisiones:calcular")
        datos = {"mes": f"{mes_actual():%Y-%m}"}
        self.assertNotContains(self.client.post(url, datos, follow=True), "sin organización")
        self.huerfanos()
        respuesta = self.client.post(url, datos, follow=True)
        self.assertContains(respuesta, "Cobros de ventas: 2 sin organización, $150.00 sin impuestos")
