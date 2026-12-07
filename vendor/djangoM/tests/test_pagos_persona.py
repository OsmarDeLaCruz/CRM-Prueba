"""djangom.pagos con una persona de beneficiaria: restricciones, casos dorados de caja, recibo, permisos y organización.

Regresión del hueco: antes el reembolso de un gasto y el pago de una comisión guardaban solo una referencia y ese dinero no
aparecía en caja. Sus pruebas viven en test_gastos_reembolso.py y test_comisiones_pago.py.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Sum
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones.models import Ejecucion
from djangom.organizacion.models import Membresia
from djangom.pagos import saldos, servicios
from djangom.pagos.models import Direccion, Pago, Tipo
from djangom.periodo import periodo_de
from djangom.pos import consultas as pos_consultas
from tests.organizacion_base import DosOrganizaciones
from tests.pagos_base import Base, D
from tests.pos_base import Base as PosBase

User = get_user_model()
HOY = timezone.localdate


def fila(**campos):
    base = {"folio": "X-1", "direccion": Direccion.PAGO, "tipo": Tipo.DIRECTO, "monto": D("10")}
    return Pago(**{**base, **campos})


class RestriccionesTests(Base):
    def rechaza(self, **campos):
        with self.assertRaises(IntegrityError), transaction.atomic():
            fila(**campos).save()

    def test_exactamente_un_beneficiario(self):
        self.rechaza()
        self.rechaza(persona=self.lector, contacto=self.proveedor)

    def test_un_cobro_no_va_a_una_persona(self):
        self.rechaza(direccion=Direccion.COBRO, persona=self.lector)

    def test_directo_solo_a_persona_y_persona_solo_directo_o_reverso(self):
        self.rechaza(contacto=self.proveedor)
        self.rechaza(persona=self.lector, tipo=Tipo.ANTICIPO)

    def test_lo_de_siempre_sigue_valiendo(self):
        fila(contacto=self.proveedor, tipo=Tipo.ANTICIPO).save()
        fila(folio="X-2", persona=self.lector).save()
        self.assertEqual(Pago.objects.count(), 2)


class RegistroTests(Base):
    def pagar(self, monto="500", **kw):
        return servicios.registrar_pago_a_persona(self.lector, monto, usuario=self.tesorero, forma_pago="03", **kw)

    def test_una_fila_directa_con_folio_de_pagos(self):
        p = self.pagar()[0]
        self.assertEqual((p.tipo, p.direccion, p.persona, p.contacto, p.monto, p.en_caja),
                         (Tipo.DIRECTO, Direccion.PAGO, self.lector, None, D("500.00"), True))  # fmt: skip
        self.assertTrue(p.folio.startswith("PAG-"))

    def test_reglas_de_captura(self):
        for monto in ("0", "-5", "10.005"):
            with self.assertRaises(ValidationError):
                self.pagar(monto)
        with self.assertRaises(ValidationError):
            self.pagar(fecha=HOY() + timedelta(days=1))
        with self.assertRaises(ValidationError):
            servicios.registrar_pago_a_persona(self.lector, "5", forma_pago="ZZ")
        self.assertFalse(Pago.objects.exists())

    def test_el_mismo_grupo_no_paga_dos_veces(self):
        grupo = uuid.uuid4()
        a, b = self.pagar(grupo=grupo), self.pagar(grupo=grupo)
        self.assertEqual(a[0].pk, b[0].pk)
        self.assertIsInstance(b, servicios.Reenvio)
        self.assertEqual(Pago.objects.count(), 1)

    def test_el_grupo_de_otra_operacion_se_rechaza(self):
        grupo = uuid.uuid4()
        self.pagar(grupo=grupo)
        with self.assertRaises(ValidationError):
            self.pagar("600", grupo=grupo)
        with self.assertRaises(ValidationError):
            servicios.registrar_pago_a_persona(self.cobrador, "500", grupo=grupo)
        with self.assertRaises(ValidationError):
            servicios.registrar_cobro(self.cliente, "500", documentos=[], anticipo=True, grupo=grupo)

    def test_revertir_anula_en_caja_y_no_dos_veces(self):
        p = self.pagar()[0]
        reverso = servicios.revertir(p, "Se pagó de más", self.tesorero)[0]
        self.assertEqual((reverso.persona, reverso.contacto, reverso.monto, reverso.tipo),
                         (self.lector, None, D("-500.00"), Tipo.REVERSO))  # fmt: skip
        self.assertEqual(Pago.objects.caja().aggregate(s=Sum("monto"))["s"], D("0.00"))
        with self.assertRaises(ValidationError):
            servicios.revertir(p, "Otra vez", self.tesorero)
        with self.assertRaises(ValidationError):
            servicios.revertir_recibo(p.grupo, "Otra vez", self.tesorero)

    def test_no_entra_a_saldos_de_contactos_ni_a_proveedores(self):
        self.pagar()
        self.assertEqual(saldos.antiguedad(HOY(), Direccion.PAGO).total, D("0"))
        self.assertEqual(servicios.saldo_de_contacto(self.proveedor, Direccion.PAGO).neto, D("0"))
        self.client.force_login(self.tesorero)
        self.assertEqual(self.client.get(reverse("djangom_pagos:proveedores")).status_code, 200)
        self.assertEqual(acciones.ejecutar("pagos.proveedores", self.tesorero, {}, via="mcp").valor["total"], 0)


# (movimientos, entradas, salidas, neto, por forma). Cada movimiento: (lado, monto con signo, forma).
CASOS_CAJA = [
    ("Sin movimientos", [], None),
    ("Solo un cobro", [("cobro", "1000.00", "01")], ("1000.00", "0", "1000.00", {"01": "1000.00"})),
    ("Solo un reembolso", [("persona", "232.00", "03")], ("0", "232.00", "-232.00", {"03": "-232.00"})),
    (
        "Cobro menos reembolso y comisión",
        [("cobro", "1000.00", "03"), ("persona", "232.00", "03"), ("persona", "100.10", "01")],
        ("1000.00", "332.10", "667.90", {"01": "-100.10", "03": "768.00"}),
    ),
    (
        "Proveedor y persona salen de la misma suma",
        [("proveedor", "400.00", "03"), ("persona", "0.01", "03")],
        ("0", "400.01", "-400.01", {"03": "-400.01"}),
    ),
    ("Un pago revertido no cuenta", [("persona", "232.00", "03"), ("reverso", "232.00", "03")], ("0", "0.00", "0.00", {"03": "0.00"})),
]


class CajaDoradaTests(Base):
    def registrar(self, lado, monto, forma):
        if lado == "cobro":
            return servicios.registrar_cobro(self.cliente, monto, documentos=[], anticipo=True, forma_pago=forma)
        if lado == "proveedor":
            return servicios.registrar_pago_a_proveedor(self.proveedor, monto, documentos=[], anticipo=True, forma_pago=forma)
        if lado == "persona":
            return servicios.registrar_pago_a_persona(self.lector, monto, forma_pago=forma)
        ultimo = Pago.objects.filter(tipo=Tipo.DIRECTO, monto=D(monto)).latest("pk")
        return servicios.revertir(ultimo, "Corrección")

    def test_casos_dorados(self):
        for nombre, movimientos, esperado in CASOS_CAJA:
            with self.subTest(nombre), transaction.atomic():
                for m in movimientos:
                    self.registrar(*m)
                cortes = saldos.corte_de_caja(saldos.filas_de_caja(HOY(), HOY()))
                if esperado is None:
                    self.assertEqual(cortes, [])
                else:
                    self.assertEqual(len(cortes), 1)
                    c = cortes[0]
                    self.assertEqual((c.entradas, c.salidas, c.neto), tuple(D(v) for v in esperado[:3]))
                    self.assertEqual(c.por_forma, {k: D(v) for k, v in esperado[3].items()})
                    self.assertIsInstance(c.neto, Decimal)
                transaction.set_rollback(True)

    def test_una_moneda_no_se_suma_con_otra(self):
        servicios.registrar_pago_a_persona(self.lector, "100", forma_pago="03")
        servicios.registrar_pago_a_persona(self.lector, "5", forma_pago="03", moneda="USD", tipo_cambio="18.5")
        cortes = {c.moneda: c.salidas for c in saldos.corte_de_caja(saldos.filas_de_caja(HOY(), HOY()))}
        self.assertEqual(cortes, {"MXN": D("100.00"), "USD": D("5.00")})

    def test_el_periodo_y_la_persona_acotan(self):
        ayer = HOY() - timedelta(days=1)
        servicios.registrar_pago_a_persona(self.lector, "100", fecha=ayer)
        servicios.registrar_pago_a_persona(self.cobrador, "7", fecha=HOY())
        self.assertEqual([p.monto for p in saldos.filas_de_caja(HOY(), HOY())], [D("7.00")])
        self.assertEqual([p.monto for p in saldos.filas_de_caja(ayer, HOY(), persona=self.lector.pk)], [D("100.00")])


class PantallasTests(Base):
    def setUp(self):
        self.filas = servicios.registrar_pago_a_persona(
            self.lector, "500", usuario=self.tesorero, forma_pago="03", referencia="SPEI 9", documento_texto="Comisiones 2026-10",
        )  # fmt: skip
        self.url = reverse("djangom_pagos:recibo", args=[self.filas[0].grupo])

    def test_recibo_de_una_persona_no_revienta(self):
        self.client.force_login(self.tesorero)
        r = self.client.get(self.url)
        self.assertContains(r, "Beneficiario")
        self.assertNotContains(r, "Estado de cuenta")
        r = self.client.get(reverse("djangom_pagos:recibo_pdf", args=[self.filas[0].grupo]), {"html": "1"})
        self.assertContains(r, "Beneficiario")

    def test_la_persona_ve_su_recibo_y_nadie_mas_sin_la_caja(self):
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.force_login(self.cobrador)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("pagos.recibo", self.cobrador, {"grupo": self.filas[0].grupo}, via="mcp")

    def test_revertir_desde_el_recibo(self):
        self.client.force_login(self.tesorero)
        r = self.client.post(reverse("djangom_pagos:revertir_fila", args=[self.filas[0].pk]), {"motivo": "Mal"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Pago.objects.get(pk=self.filas[0].pk).revertido)

    def test_caja_y_su_excel(self):
        self.client.force_login(self.tesorero)
        r = self.client.get(reverse("djangom_pagos:caja"))
        self.assertContains(r, self.filas[0].folio)
        self.assertContains(r, "Comisiones 2026-10")
        r = self.client.get(reverse("djangom_pagos:caja_excel"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])

    def test_la_caja_pide_administrar(self):
        self.client.force_login(self.cobrador)
        self.assertEqual(self.client.get(reverse("djangom_pagos:caja")).status_code, 403)
        self.assertEqual(self.client.get(reverse("djangom_pagos:caja_excel")).status_code, 403)


class AccionesTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def datos(self, **cambios):
        return {"persona": self.lector.pk, "monto": "500", "forma_pago": "03", **cambios}

    def test_registrar_lee_en_caja_y_deja_evento(self):
        hecho = self.correr("pagos.registrar_pago_a_persona", self.tesorero, self.datos())
        fila_ = hecho.valor["filas"][0]
        self.assertEqual(fila_["persona"]["id"], self.lector.pk)
        self.assertIsNone(fila_["contacto"])
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).eventos.get().nombre, "pagos.pago_a_persona_registrado")
        caja = self.correr("pagos.caja", self.tesorero, {"persona": self.lector.pk}).valor
        self.assertEqual(caja["cortes"][0]["salidas"], "500.00")
        self.assertEqual(caja["movimientos"][0]["folio"], fila_["folio"])
        recibo = self.correr("pagos.recibo", self.tesorero, {"grupo": hecho.valor["grupo"]}).valor
        self.assertIsNone(recibo["contacto"])

    def test_reenvio_con_el_mismo_grupo(self):
        grupo = str(uuid.uuid4())
        self.correr("pagos.registrar_pago_a_persona", self.tesorero, self.datos(grupo=grupo))
        self.correr("pagos.registrar_pago_a_persona", self.tesorero, self.datos(grupo=grupo))
        self.assertEqual(Pago.objects.count(), 1)

    def test_permiso_y_persona_inactiva(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.registrar_pago_a_persona", self.cobrador, self.datos())
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.caja", self.lector, {})
        User.objects.filter(pk=self.lector.pk).update(is_active=False)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("pagos.registrar_pago_a_persona", self.tesorero, self.datos())

    def test_el_monto_no_va_como_flotante(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("pagos.registrar_pago_a_persona", self.tesorero, self.datos(monto=10.5))


class OrganizacionesTests(DosOrganizaciones):
    """`uno` solo en A, `dos` solo en B, `ambos` en las dos, `jefa` con todo."""

    def pagar_en(self, org, monto):
        with contexto.usar(organizacion=org.pk):
            return servicios.registrar_pago_a_persona(self.uno, monto)[0]

    def test_sin_origen_exige_la_activa(self):
        with self.assertRaises(ValidationError):
            servicios.registrar_pago_a_persona(self.uno, "5", usuario=self.jefa)
        self.assertEqual(self.pagar_en(self.a, "5").organizacion, self.a)

    def test_la_caja_respeta_la_activa(self):
        self.pagar_en(self.a, "5")
        self.pagar_en(self.b, "7")
        periodo = HOY(), HOY()
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual([c.salidas for c in saldos.corte_de_caja(saldos.filas_de_caja(*periodo))], [D("5.00")])
        self.assertEqual([c.salidas for c in saldos.corte_de_caja(saldos.filas_de_caja(*periodo))], [D("12.00")])

    def test_con_varias_el_origen_sin_organizacion_queda_visible_para_todas(self):
        p = servicios.registrar_pago_a_persona(self.uno, "5", origenes=[self.uno])[0]
        self.assertIsNone(p.organizacion)

    def test_la_accion_pide_que_la_persona_sea_de_la_activa(self):
        permisos.asignar_rol(self.uno, "administra")
        Membresia.objects.get_or_create(usuario=self.uno, organizacion=self.a)
        with contexto.usar(organizacion=self.a.pk), self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("pagos.registrar_pago_a_persona", self.uno,
                              {"persona": self.dos.pk, "monto": "5", "forma_pago": "03"}, via="mcp")  # fmt: skip
        self.assertFalse(Pago.objects.filter(persona=self.dos).exists())

    def test_caja_de_otra_fecha_vacia_con_periodo_de_mes(self):
        self.pagar_en(self.a, "5")
        periodo = periodo_de({"periodo": "mes", "mes": "2021-01"}, HOY(), defecto="este_mes")
        self.assertEqual(periodo.desde, date(2021, 1, 1))
        self.assertFalse(saldos.filas_de_caja(periodo.desde, periodo.hasta).exists())


class CorteDeTurnoTests(PosBase):
    def test_un_pago_a_persona_no_entra_al_corte_del_turno_ni_lo_rompe(self):
        """pos solo suma los recibos ligados a su turno: lo que sale de tesorería no descuadra el arqueo del mostrador."""
        turno = self.abrir()
        antes = pos_consultas.corte_de(turno)
        p = servicios.registrar_pago_a_persona(self.cajero, "500", forma_pago="01")[0]
        servicios.revertir(p, "Error")
        servicios.registrar_pago_a_persona(self.cajero, "70", forma_pago="01")
        self.assertEqual(pos_consultas.corte_de(turno), antes)


class MigracionTests(TransactionTestCase):
    ANTES = [("djangom_pagos", "0004_organizacion"), ("djangom_gastos", "0001_initial"), ("djangom_comisiones", "0001_initial")]

    def test_las_filas_de_antes_siguen_validas_y_no_se_crea_dinero(self):
        ejecutor = MigrationExecutor(connection)
        ejecutor.migrate(self.ANTES)
        viejas = ejecutor.loader.project_state(self.ANTES).apps
        contacto = viejas.get_model("djangom_contactos", "Contacto").objects.create(nombre="Proveedor", es_proveedor=True)
        viejas.get_model("djangom_pagos", "Pago").objects.create(
            folio="PAG-1", direccion="pago", tipo="anticipo", contacto=contacto, monto=D("10"),
        )  # fmt: skip
        ejecutor = MigrationExecutor(connection)
        ejecutor.migrate(ejecutor.loader.graph.leaf_nodes())
        fila = Pago.objects.get()
        self.assertEqual((fila.contacto_id, fila.persona, fila.monto), (contacto.pk, None, D("10.00")))
        self.assertEqual(servicios.revertir(fila, "Sigue operando")[0].contacto_id, contacto.pk)
