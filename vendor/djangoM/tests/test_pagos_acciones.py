"""djangom.pagos por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en Cobranza (cobrar, pagar a un proveedor, aplicar un anticipo,
devolver, revertir) lo hace un agente por `acciones.ejecutar`, con el mismo permiso, el mismo alcance (contacto y
documentos que ve), las mismas reglas del reparto y montos en Decimal. Las lecturas dan lo mismo que la pantalla.
Cada escritura deja su Ejecucion con la vía y su Evento; todas son de efecto «dinero».
"""

import uuid
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.contactos.models import Contacto
from djangom.pagos import acciones as acciones_pagos
from djangom.pagos import servicios as pagos
from djangom.pagos import vistas, vistas_cobro
from djangom.pagos.fuentes import ref_de
from djangom.pagos.models import Pago, Tipo
from tests.paginas import recorrer
from tests.pagos_base import AJUSTES_PAGOS, FETCH, Base, D

CONTRATO = {
    "pagos.antiguedad": ("lee", "pagos.ver"),
    "pagos.aplicar_anticipo": ("dinero", "pagos.editar"),
    "pagos.bandeja": ("lee", "pagos.ver"),
    "pagos.caja": ("lee", "pagos.administrar"),
    "pagos.clientes_con_saldo": ("lee", "pagos.editar"),
    "pagos.cuenta": ("lee", "pagos.ver"),
    "pagos.del_documento": ("lee", "pagos.ver"),
    "pagos.estado_de_cuenta": ("lee", "pagos.ver"),
    "pagos.proveedores": ("lee", "pagos.ver"),
    "pagos.recibo": ("lee", "pagos.ver"),
    "pagos.registrar_cobro": ("dinero", "pagos.editar"),
    "pagos.registrar_devolucion": ("dinero", "pagos.administrar"),
    "pagos.registrar_pago_a_persona": ("dinero", "pagos.administrar"),
    "pagos.registrar_pago_a_proveedor": ("dinero", "pagos.administrar"),
    "pagos.repartir": ("lee", "pagos.editar"),
    "pagos.revertir": ("dinero", "pagos.administrar"),
    "pagos.revertir_recibo": ("dinero", "pagos.administrar"),
}

POR_RESPONSABLE = override_settings(DJANGOM={**AJUSTES_PAGOS, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True})


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(pagos, acciones_pagos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_cobro):
            with self.subTest(modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), pagos), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("pagos.")}
        self.assertEqual(propias, CONTRATO)


class AccionesBase(Base):
    def setUp(self):
        self.a = self.pedido_de(20, date(2026, 1, 5), 30)  # 1000, vencido
        self.b = self.pedido_de(10)  # 500, por vencer hoy

    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def cobro(self, **extra):
        return {"cliente": self.cliente.pk, "monto": "1200", "forma_pago": "03", **extra}


class EscrituraTests(AccionesBase):
    def test_registrar_cobro_reparte_del_que_vence_primero(self):
        hecho = self.correr("pagos.registrar_cobro", self.cobrador, self.cobro())
        self.assertEqual((pagos.saldo_de(self.a), pagos.saldo_de(self.b)), (D("0"), D("300")))
        self.assertEqual([f["monto"] for f in hecho.salida["filas"]], ["1000.00", "200.00"])
        self.assertEqual(hecho.salida["folio"], "REC-00001")
        ejecucion = self.bitacora(hecho, "pagos.cobro_registrado")
        self.assertEqual(ejecucion.object_id, str(self.cliente.pk))
        self.assertEqual(Pago.objects.get(venta=self.a).usuario, self.cobrador)

    def test_registrar_cobro_explicito_con_anticipo_y_la_misma_llave(self):
        grupo = str(uuid.uuid4())
        datos = self.cobro(monto="700", anticipo=True, grupo=grupo,
                           documentos=[{"documento": ref_de(self.b), "monto": "500.00"}])  # fmt: skip
        hecho = self.correr("pagos.registrar_cobro", self.cobrador, datos)
        self.assertEqual([f["tipo"] for f in hecho.salida["filas"]], [Tipo.LIQUIDACION, Tipo.ANTICIPO])
        self.correr("pagos.registrar_cobro", self.cobrador, datos)  # reenvío con el mismo grupo: no cobra dos veces
        self.assertEqual(Pago.objects.count(), 2)
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))

    def test_registrar_cobro_con_las_reglas_del_reparto(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Sobran $200.00"):
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro(monto="1700"))
        datos = self.cobro(monto="600", documentos=[{"documento": ref_de(self.b), "monto": "600"}])
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("pagos.registrar_cobro", self.cobrador, datos)
        self.assertEqual(caso.exception.errores[0]["campo"], f"documento-{self.b.pk}")
        self.assertIn("solo debe $500.00", caso.exception.errores[0]["mensaje"])
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "El monto tiene que ser mayor que cero."):
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro(monto="-5"))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "hasta 2 decimales"):
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro(monto="10.005"))
        with self.assertRaises(acciones.EntradaInvalida):  # un float nunca es monto
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro(monto=1200.0))
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro(saldo="0"))
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.registrar_cobro", self.lector, self.cobro())
        with self.assertRaises(acciones.NoEncontrado):
            datos = self.cobro(documentos=[{"documento": "djangom_ventas.venta:999999"}])
            self.correr("pagos.registrar_cobro", self.cobrador, datos)
        self.assertFalse(Pago.objects.exists())
        resultados = set(Ejecucion.objects.filter(accion="pagos.registrar_cobro").values_list("resultado", flat=True))
        self.assertEqual(
            resultados, {Resultado.RECHAZADA, Resultado.INVALIDA, Resultado.NEGADA, Resultado.NO_ENCONTRADO}
        )

    @POR_RESPONSABLE
    def test_lo_ajeno_no_existe(self):
        Contacto.objects.filter(pk=self.cliente.pk).update(responsable=self.gerente)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("pagos.registrar_cobro", self.cobrador, self.cobro())
        recibo = pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("pagos.recibo", self.cobrador, {"grupo": str(recibo[0].grupo)})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("pagos.aplicar_anticipo", self.cobrador,
                        {"id": recibo[0].pk, "documento": ref_de(self.b), "monto": "100"})  # fmt: skip
        self.assertEqual(pagos.saldo_de(self.b), D("500"))

    def test_aplicar_anticipo(self):
        anticipo = pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)[0]
        datos = {"id": anticipo.pk, "documento": ref_de(self.b), "monto": "200"}
        hecho = self.correr("pagos.aplicar_anticipo", self.cobrador, datos)
        self.assertEqual([f["tipo"] for f in hecho.salida["filas"]], [Tipo.APLICACION, Tipo.ABONO])
        self.assertEqual(pagos.saldo_de(self.b), D("300"))
        self.bitacora(hecho, "pagos.anticipo_aplicado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Del anticipo quedan $100.00"):
            self.correr("pagos.aplicar_anticipo", self.cobrador, {**datos, "monto": "150"})
        abono = Pago.objects.get(venta=self.b)
        with self.assertRaises(acciones.NoEncontrado):  # lo que no es anticipo no se aplica
            self.correr("pagos.aplicar_anticipo", self.cobrador, {**datos, "id": abono.pk})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.aplicar_anticipo", self.lector, datos)

    def test_pago_a_proveedor(self):
        datos = {"proveedor": self.proveedor.pk, "monto": "800", "forma_pago": "03", "documentos": [], "anticipo": True}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.registrar_pago_a_proveedor", self.cobrador, datos)
        hecho = self.correr("pagos.registrar_pago_a_proveedor", self.tesorero, datos)
        self.assertEqual((hecho.salida["folio"], hecho.salida["filas"][0]["tipo"]), ("PAG-00001", Tipo.ANTICIPO))
        self.bitacora(hecho, "pagos.pago_registrado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está marcado como proveedor"):
            self.correr("pagos.registrar_pago_a_proveedor", self.tesorero, {**datos, "proveedor": self.cliente.pk})
        Contacto.objects.filter(pk=self.proveedor.pk).update(activo=False)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "está inactivo"):
            self.correr("pagos.registrar_pago_a_proveedor", self.tesorero, datos)

    def test_devolucion_del_saldo_a_favor(self):
        pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)
        datos = {"contacto": self.cliente.pk, "monto": "100", "forma_pago": "03"}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.registrar_devolucion", self.cobrador, datos)
        hecho = self.correr("pagos.registrar_devolucion", self.tesorero, datos)
        self.assertEqual(hecho.salida["filas"][0]["monto"], "-100.00")
        self.bitacora(hecho, "pagos.devolucion_registrada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "El saldo a favor es de $200.00"):
            self.correr("pagos.registrar_devolucion", self.tesorero, {**datos, "monto": "1000"})

    def test_revertir_una_fila_y_un_recibo(self):
        recibo = pagos.registrar_cobro(self.cliente, "1200", documentos=[(self.a, None), (self.b, None)])
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pagos.revertir", self.cobrador, {"id": recibo[0].pk, "motivo": "Error"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Escribe el motivo del reverso."):
            self.correr("pagos.revertir", self.tesorero, {"id": recibo[0].pk, "motivo": "  "})
        hecho = self.correr("pagos.revertir", self.tesorero, {"id": recibo[0].pk, "motivo": "Pedido equivocado"})
        self.assertEqual(hecho.salida["filas"][0]["monto"], "-1000.00")
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))
        self.bitacora(hecho, "pagos.revertido")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya estaba revertido"):
            self.correr("pagos.revertir", self.tesorero, {"id": recibo[0].pk, "motivo": "Otra vez"})
        hecho = self.correr("pagos.revertir_recibo", self.tesorero, {"grupo": str(recibo[0].grupo), "motivo": "Cheque"})
        self.assertEqual(pagos.saldo_de(self.b), D("500"))
        self.bitacora(hecho, "pagos.recibo_revertido")
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("pagos.revertir_recibo", self.tesorero, {"grupo": str(uuid.uuid4()), "motivo": "x"})

    def test_la_pantalla_pasa_por_el_ejecutor(self):
        self.client.force_login(self.cobrador)
        datos = {"cliente": self.cliente.pk, "monto": "1,200", "fecha": date.today().isoformat(), "forma_pago": "03",
                 "moneda": "MXN", "tipo_cambio": "1", "grupo": str(uuid.uuid4()), "accion": "registrar"}  # fmt: skip
        r = self.client.post(reverse("djangom_pagos:cobrar"), {**datos, f"aplicar-{self.b.pk}": "x"})
        self.assertContains(r, "no es un número", status_code=422)
        self.client.post(reverse("djangom_pagos:cobrar"), datos)
        ejecucion = Ejecucion.objects.get(accion="pagos.registrar_cobro")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.cobrador, Resultado.OK))
        self.assertEqual(pagos.saldo_de(self.b), D("300"))


class LecturaTests(AccionesBase):
    def setUp(self):
        super().setUp()
        self.c = self.pedido_de(4, date(2026, 2, 10), cliente=self.otro_cliente)  # 200, vencido
        self.recibo = pagos.registrar_cobro(self.cliente, "1300", documentos=[(self.a, None)], anticipo=True)
        pagos.registrar_pago_a_proveedor(self.proveedor, "450", documentos=[], anticipo=True, fecha=date(2026, 2, 3))

    def vista(self, nombre, params=None, *args, usuario=None):
        self.client.force_login(usuario or self.lector)
        return self.client.get(reverse(f"djangom_pagos:{nombre}", args=args), params or {}, **FETCH).json()

    def leer(self, nombre, datos=None, usuario=None):
        return acciones.ejecutar(nombre, usuario or self.lector, datos or {}, via="mcp").salida

    def test_bandeja_da_lo_mismo_que_la_vista(self):
        casos = [
            ({}, {}),
            ({"vencimiento": "vencidos"}, {"vencimiento": "vencidos"}),
            ({"cliente": str(self.otro_cliente.pk)}, {"cliente": self.otro_cliente.pk}),
            ({"q": self.c.folio_pedido}, {"q": self.c.folio_pedido}),
            ({"periodo": "mes", "mes": "2026-02"}, {"mes": "2026-02"}),
            ({"periodo": "rango", "desde": "2026-01-01", "hasta": "2026-12-31"}, {"desde": "2026-01-01", "hasta": "2026-12-31"}),
        ]  # fmt: skip
        for params, datos in casos:
            with self.subTest(params=params):
                vista = self.vista("bandeja", params)
                salida = self.leer("pagos.bandeja", datos)
                self.assertEqual([p["id"] for p in salida["pendientes"]], [x["id"] for x in vista["resultados"]])
                self.assertEqual((salida["saldo"], salida["vencido"]), (vista["saldo"], vista["vencido"]))
        salida = self.leer("pagos.bandeja", {"limite": 1})
        self.assertEqual((len(salida["pendientes"]), salida["total"], salida["ocultas"]), (1, 2, 1))
        self.assertEqual(salida["pendientes"][0]["ref"], ref_de(self.c))
        with self.assertRaises(acciones.EntradaInvalida):
            self.leer("pagos.bandeja", {"mes": "2026-01", "desde": "2026-01-01"})
        with self.assertRaises(acciones.SinPermiso):
            self.leer("pagos.bandeja", usuario=self.vendedor)

    def test_antiguedad_y_estado_de_cuenta_como_la_vista(self):
        for params in ({}, {"direccion": "pago"}, {"corte": "2026-03-01"}):
            with self.subTest(params=params):
                vista = self.vista("antiguedad", params)
                salida = self.leer("pagos.antiguedad", params)
                self.assertEqual((salida["tramos"], salida["total"]), (vista["tramos"], vista["total"]))
                self.assertEqual([c["id"] for c in salida["contactos"]], [c["id"] for c in vista["contactos"]])
        for params, datos in (({}, {}), ({"periodo": "anio", "anio": "2026"}, {"anio": 2026})):
            with self.subTest(params=params):
                vista = self.vista("cuenta", params, self.cliente.pk)
                salida = self.leer("pagos.estado_de_cuenta", {"contacto": self.cliente.pk, **datos})
                self.assertEqual(
                    (salida["saldo_inicial"], salida["saldo_final"]), (vista["saldo_inicial"], vista["saldo_final"])
                )
                self.assertEqual(
                    [(m["concepto"], m["saldo"]) for m in salida["movimientos"]],
                    [(m["concepto"], m["saldo"]) for m in vista["movimientos"]],
                )

    def test_paginas(self):
        recorrer(self, "pagos.bandeja", self.lector, {}, "pendientes")
        recorrer(self, "pagos.antiguedad", self.lector, {}, "contactos", total="total_contactos")
        pagos.registrar_pago_a_proveedor(self.proveedor, "10", documentos=[], anticipo=True, fecha=date(2026, 2, 4))
        recorrer(self, "pagos.proveedores", self.lector, {"mes": "2026-02"}, "pagos")
        recorrer(self, "pagos.clientes_con_saldo", self.cobrador, {}, "clientes")
        datos = {"contacto": self.cliente.pk, "anio": 2026}
        completo = self.leer("pagos.estado_de_cuenta", datos)["movimientos"]
        pagina2 = self.leer("pagos.estado_de_cuenta", {**datos, "limite": 1, "pagina": 2})
        self.assertEqual(pagina2["movimientos"], completo[1:2])
        self.assertEqual(recorrer(self, "pagos.estado_de_cuenta", self.lector, datos, "movimientos"), completo)
        for monto in ("20", "30"):
            pagos.registrar_cobro(self.otro_cliente, monto, documentos=[(self.c, None)])
        recorrer(self, "pagos.del_documento", self.lector, {"documento": ref_de(self.c)}, "pagos")

    def test_recibo_cuenta_y_documento(self):
        salida = self.leer("pagos.recibo", {"grupo": str(self.recibo[0].grupo)})
        self.assertEqual((salida["folio"], salida["total"]), ("REC-00001", "1300.00"))
        self.assertEqual([(f["tipo"], f["disponible"]) for f in salida["filas"]],
                         [(Tipo.LIQUIDACION, None), (Tipo.ANTICIPO, "300.00")])  # fmt: skip
        cuenta = self.leer("pagos.cuenta", {"contacto": self.cliente.pk})
        self.assertEqual([(a["id"], a["disponible"]) for a in cuenta["anticipos"]], [(self.recibo[1].pk, "300.00")])
        cobro = next(c for c in cuenta["cuentas"] if c["direccion"] == "cobro")
        self.assertEqual((cobro["por_cobrar"], cobro["a_favor"]), ("500.00", "300.00"))
        documento = self.leer("pagos.del_documento", {"documento": ref_de(self.a)})
        self.assertEqual((documento["estado"]["saldo"], documento["total"]), ("0.00", 1))
        with self.assertRaises(acciones.NoEncontrado):
            self.leer("pagos.recibo", {"grupo": str(uuid.uuid4())})

    def test_proveedores_clientes_y_vista_previa(self):
        vista = self.vista("proveedores", {"periodo": "mes", "mes": "2026-02"})
        salida = self.leer("pagos.proveedores", {"mes": "2026-02"})
        self.assertEqual([p["folio"] for p in salida["pagos"]], [p["folio"] for p in vista["resultados"]])
        self.assertEqual(salida["sumas"], vista["sumas"])
        clientes = self.leer("pagos.clientes_con_saldo", usuario=self.cobrador)["clientes"]
        self.assertEqual(
            [(c["id"], c["saldo"]) for c in clientes], [(self.cliente.pk, "500.00"), (self.otro_cliente.pk, "200.00")]
        )
        datos = {"cliente": self.cliente.pk, "monto": "450", "fecha": date.today().isoformat(), "forma_pago": "03",
                 "moneda": "MXN", "tipo_cambio": "1", "grupo": str(uuid.uuid4()), "anticipo": "on"}  # fmt: skip
        self.client.force_login(self.cobrador)
        previa = self.client.post(reverse("djangom_pagos:previa"), datos, **FETCH).json()
        salida = self.leer(
            "pagos.repartir", {"cliente": self.cliente.pk, "monto": "450", "anticipo": True}, self.cobrador
        )
        self.assertEqual(
            {k: salida[k] for k in ("monto", "aplicado", "anticipo")},
            {k: previa[k] for k in ("monto", "aplicado", "anticipo")},
        )
        self.assertEqual(
            [(f["id"], f["monto"]) for f in salida["filas"]], [(f["id"], f["monto"]) for f in previa["filas"]]
        )
        self.assertEqual(Pago.objects.count(), 3)
        with self.assertRaises(acciones.SinPermiso):
            self.leer("pagos.repartir", {"cliente": self.cliente.pk, "monto": "450"})


class ReenvioTests(AccionesBase):
    def test_cobro_reenviado_no_emite_otro_evento(self):
        datos = self.cobro(monto="300", grupo=str(uuid.uuid4()))
        primera = self.correr("pagos.registrar_cobro", self.cobrador, datos)
        segunda = self.correr("pagos.registrar_cobro", self.cobrador, datos)
        self.assertFalse(primera.repetida)
        self.assertTrue(segunda.repetida)
        self.assertEqual(segunda.salida["grupo"], primera.salida["grupo"])
        self.assertEqual(Evento.objects.filter(nombre="pagos.cobro_registrado").count(), 1)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(Ejecucion.objects.filter(accion="pagos.registrar_cobro", resultado=Resultado.OK).count(), 2)

    def test_aplicacion_y_devolucion_reenviadas(self):
        anticipo = pagos.registrar_cobro(self.cliente, "400", documentos=[], anticipo=True)[0]
        datos = {"id": anticipo.pk, "documento": ref_de(self.b), "monto": "100", "grupo": str(uuid.uuid4())}
        self.correr("pagos.aplicar_anticipo", self.cobrador, datos)
        self.assertTrue(self.correr("pagos.aplicar_anticipo", self.cobrador, datos).repetida)
        self.assertEqual(Evento.objects.filter(nombre="pagos.anticipo_aplicado").count(), 1)
        dev = {"contacto": self.cliente.pk, "monto": "50", "forma_pago": "03", "grupo": str(uuid.uuid4())}
        self.correr("pagos.registrar_devolucion", self.tesorero, dev)
        self.assertTrue(self.correr("pagos.registrar_devolucion", self.tesorero, dev).repetida)
        self.assertEqual(Evento.objects.filter(nombre="pagos.devolucion_registrada").count(), 1)

    def test_la_vista_reenviada_cobra_una_vez(self):
        self.client.force_login(self.cobrador)
        datos = {"cliente": self.cliente.pk, "monto": "300", "forma_pago": "03", "fecha": date.today().isoformat(),
                 "moneda": "MXN", "tipo_cambio": "1", "grupo": str(uuid.uuid4()), "accion": "registrar"}  # fmt: skip
        r1 = self.client.post(reverse("djangom_pagos:cobrar"), datos)
        r2 = self.client.post(reverse("djangom_pagos:cobrar"), datos)
        self.assertEqual((r1.status_code, r2.status_code, r1.url), (302, 302, r2.url))
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(Evento.objects.filter(nombre="pagos.cobro_registrado").count(), 1)


class CajaParcialTests(AccionesBase):
    """Decisión caja-alcance-recortado (2026-11-08): el corte de quien no ve todos los contactos dice que es parcial."""

    @POR_RESPONSABLE
    def test_el_corte_avisa_si_el_alcance_deja_fuera_contactos(self):
        pagos.registrar_cobro(self.cliente, "100", documentos=[], anticipo=True)
        Contacto.objects.filter(pk=self.cliente.pk).update(responsable=self.gerente)
        salida = self.correr("pagos.caja", self.tesorero, {}).salida
        self.assertEqual((salida["parcial"], salida["aviso_parcial"]), (True, vistas_cobro.CORTE_PARCIAL))
        self.assertEqual((salida["movimientos"], salida["cortes"]), ([], []))
        self.client.force_login(self.tesorero)
        self.assertContains(self.client.get(reverse("djangom_pagos:caja")), vistas_cobro.CORTE_PARCIAL)

    @POR_RESPONSABLE
    def test_sin_contactos_fuera_el_corte_es_completo(self):
        pagos.registrar_cobro(self.cliente, "100", documentos=[], anticipo=True)
        Contacto.objects.filter(pk=self.cliente.pk).update(responsable=self.tesorero)
        salida = self.correr("pagos.caja", self.tesorero, {}).salida
        self.assertEqual((salida["parcial"], salida["aviso_parcial"]), (False, ""))
        self.client.force_login(self.tesorero)
        self.assertNotContains(self.client.get(reverse("djangom_pagos:caja")), vistas_cobro.CORTE_PARCIAL)
