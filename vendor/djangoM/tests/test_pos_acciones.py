"""djangom.pos por acciones: un agente maneja la caja entera, con el mismo permiso y las mismas reglas. Nuevo, sin origen."""

import uuid
from pathlib import Path

from django.test import SimpleTestCase

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.pagos.models import Pago
from djangom.pos import acciones as acciones_pos
from djangom.pos import servicios as pos
from djangom.pos import vistas, vistas_cobro
from djangom.pos.corte import Recibido
from djangom.pos.models import Caja, EstadoMostrador, Turno, VentaMostrador
from tests.pos_base import Base, D

CONTRATO = {
    "pos.abrir_turno": ("dinero", "pos.editar"),
    "pos.buscar_producto": ("lee", "pos.ver"),
    "pos.cajas": ("lee", "pos.ver"),
    "pos.calcular": ("lee", "pos.ver"),
    "pos.calcular_devolucion": ("lee", "pos.ver"),
    "pos.cancelar_venta": ("dinero", "pos.administrar"),
    "pos.cerrar_turno": ("dinero", "pos.editar"),
    "pos.crear_caja": ("configuracion", "pos.administrar"),
    "pos.devolver_parcial": ("dinero", "pos.administrar"),
    "pos.devolver_venta": ("dinero", "pos.administrar"),
    "pos.editar_caja": ("configuracion", "pos.administrar"),
    "pos.marcar_facturadas": ("escribe", "pos.administrar"),
    "pos.registrar_movimiento": ("dinero", "pos.editar"),
    "pos.revertir_movimiento": ("dinero", "pos.editar"),
    "pos.turno": ("lee", "pos.ver"),
    "pos.turnos": ("lee", "pos.ver"),
    "pos.vender": ("dinero", "pos.editar"),
    "pos.venta": ("lee", "pos.ver"),
    "pos.ventas": ("lee", "pos.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(pos, acciones_pos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_cobro):
            with self.subTest(modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), pos), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("pos.")}
        self.assertEqual(propias, CONTRATO)


class AccionesTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def venta_datos(self, turno, **extra):
        return {
            "turno": turno.pk, "clave": str(uuid.uuid4()), "lineas": [{"codigo": "T-1", "cantidad": "2"}],
            "cobros": [{"forma": "01", "monto": "300"}], **extra,
        }  # fmt: skip

    def test_un_agente_maneja_la_caja_entera(self):
        caja = self.correr("pos.crear_caja", self.supervisor, {
            "nombre": "Caja agente", "almacen": self.tienda.pk, "cliente": self.publico.pk,
        })  # fmt: skip
        self.bitacora(caja, "pos.caja_creada")
        caja_id = caja.valor.pk
        editada = self.correr("pos.editar_caja", self.supervisor, {"id": caja_id, "lista": self.mayoreo.pk})
        self.bitacora(editada, "pos.caja_editada")
        turno = self.correr("pos.abrir_turno", self.cajero, {"caja": caja_id, "fondo": "100"})
        self.bitacora(turno, "pos.turno_abierto")
        turno_id = turno.salida["id"]
        hallado = self.correr("pos.buscar_producto", self.mirador, {"caja": caja_id, "texto": "t-1"})
        self.assertEqual(hallado.salida["productos"][0]["precio"], "80.0000")
        calculo = self.correr(
            "pos.calcular", self.mirador, {"caja": caja_id, "lineas": [{"codigo": "T-1", "cantidad": 2}]}
        )
        self.assertEqual(calculo.salida["total"], "185.60")
        venta = self.correr("pos.vender", self.cajero, {
            "turno": turno_id, "clave": str(uuid.uuid4()), "lineas": [{"codigo": "T-1", "cantidad": "2"}],
            "cobros": [{"forma": "04", "monto": "85.60", "referencia": "v-1"}, {"forma": "01", "monto": "200"}],
        })  # fmt: skip
        self.bitacora(venta, "pos.venta_registrada")
        self.assertEqual(venta.salida["cambio"], "100.00")
        self.assertEqual(venta.salida["formas"], {"01": "100.00", "04": "85.60"})
        movimiento = self.correr("pos.registrar_movimiento", self.cajero, {
            "turno": turno_id, "tipo": "retiro", "monto": "50", "motivo": "A la bóveda",
        })  # fmt: skip
        self.bitacora(movimiento, "pos.movimiento_registrado")
        reverso = self.correr(
            "pos.revertir_movimiento", self.cajero, {"id": movimiento.salida["id"], "motivo": "Error"}
        )
        self.bitacora(reverso, "pos.movimiento_revertido")
        detalle = self.correr("pos.turno", self.mirador, {"id": turno_id})
        self.assertEqual(detalle.salida["corte"]["esperado"], "285.60")
        self.assertEqual(detalle.salida["totales"]["MXN"]["total"], "185.60")
        cerrado = self.correr(
            "pos.cerrar_turno", self.cajero, {"id": turno_id, "contado": {"01": "200", "04": "85.60"}}
        )
        self.bitacora(cerrado, "pos.turno_cerrado")
        self.assertEqual(cerrado.salida["corte"]["diferencia"], "0.00")
        turnos = self.correr("pos.turnos", self.mirador, {"caja": caja_id, "estado": "cerrado"})
        self.assertEqual(turnos.salida["total"], 1)
        cajas = self.correr("pos.cajas", self.mirador, {"solo_activas": True})
        self.assertEqual(cajas.salida["total"], 2)

    def test_vender_dos_veces_con_la_misma_clave_es_repetida_y_sin_evento(self):
        turno = self.abrir()
        datos = self.venta_datos(turno)
        primera = self.correr("pos.vender", self.cajero, datos)
        segunda = self.correr("pos.vender", self.cajero, datos)
        self.assertFalse(primera.repetida)
        self.assertTrue(segunda.repetida)
        self.assertEqual(primera.salida["id"], segunda.salida["id"])
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(Evento.objects.filter(nombre="pos.venta_registrada").count(), 1)

    def test_cancelar_devolver_y_detalle(self):
        turno = self.abrir()
        uno = self.correr("pos.vender", self.cajero, self.venta_datos(turno)).salida["id"]
        dos = self.correr("pos.vender", self.cajero, self.venta_datos(turno)).salida["id"]
        cancelada = self.correr("pos.cancelar_venta", self.supervisor, {"id": uno, "motivo": "Mal"})
        self.bitacora(cancelada, "pos.venta_cancelada")
        self.assertEqual(cancelada.salida["estado"], EstadoMostrador.CANCELADA)
        devuelta = self.correr(
            "pos.devolver_venta", self.supervisor, {"id": dos, "motivo": "Regresó", "forma_pago": "03"}
        )
        self.bitacora(devuelta, "pos.venta_devuelta")
        detalle = self.correr("pos.venta", self.mirador, {"id": dos})
        self.assertEqual((detalle.salida["estado"], detalle.salida["motivo"]), ("devuelta", "Regresó"))
        self.assertEqual(detalle.salida["partidas"][0]["codigo"], "T-1")
        self.assertEqual(detalle.salida["cobros"][0]["monto"], "232.00")

    def test_ventas_y_no_facturadas(self):
        turno = self.abrir()
        uno = self.vender(turno)
        self.vender(turno)
        hoy = uno.venta.fecha
        lista = self.correr("pos.ventas", self.mirador, {"mes": f"{hoy:%Y-%m}", "no_facturadas": True})
        self.assertEqual((lista.salida["total"], lista.salida["totales"]["MXN"]["total"]), (2, "464.00"))
        marcadas = self.correr("pos.marcar_facturadas", self.supervisor, {"ventas": [uno.pk], "factura": "G-1"})
        self.bitacora(marcadas, "pos.ventas_facturadas")
        lista = self.correr(
            "pos.ventas", self.mirador, {"desde": hoy.isoformat(), "hasta": hoy.isoformat(), "no_facturadas": True}
        )
        self.assertEqual(lista.salida["total"], 1)
        self.assertEqual(self.correr("pos.ventas", self.mirador, {"turno": turno.pk}).salida["total"], 2)
        self.assertEqual(self.correr("pos.ventas", self.mirador, {"anio": hoy.year - 1}).salida["total"], 0)
        self.assertEqual(lista.salida["ventas"][0]["formas"], {"01": "232.00"})

    def test_permisos(self):
        turno = self.abrir()
        hecha = self.vender(turno)
        for nombre, usuario, datos in (
            ("pos.crear_caja", self.cajero, {"nombre": "X", "almacen": self.tienda.pk}),
            ("pos.editar_caja", self.cajero, {"id": self.caja.pk, "nombre": "X"}),
            ("pos.vender", self.mirador, self.venta_datos(turno)),
            ("pos.abrir_turno", self.mirador, {"caja": self.caja.pk}),
            (
                "pos.registrar_movimiento",
                self.mirador,
                {"turno": turno.pk, "tipo": "retiro", "monto": "1", "motivo": "m"},
            ),
            ("pos.cerrar_turno", self.mirador, {"id": turno.pk, "contado": {"01": "1"}}),
            ("pos.cancelar_venta", self.cajero, {"id": hecha.pk, "motivo": "m"}),
            ("pos.devolver_venta", self.cajero, {"id": hecha.pk, "motivo": "m"}),
            ("pos.marcar_facturadas", self.cajero, {"ventas": [hecha.pk], "factura": "F"}),
            ("pos.turnos", self.vendedor, {}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.SinPermiso):
                self.correr(nombre, usuario, datos)
        self.assertEqual(Caja.objects.count(), 1)

    def test_reglas_de_negocio_y_flotantes(self):
        turno = self.abrir()
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Faltan"):
            self.correr("pos.vender", self.cajero, self.venta_datos(turno, cobros=[{"forma": "01", "monto": "1"}]))
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("pos.vender", self.cajero, self.venta_datos(turno, lineas=[{"codigo": "NADA"}]))
        self.assertEqual(caso.exception.errores[0]["campo"], "lineas-0-codigo")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("pos.vender", self.cajero, self.venta_datos(turno, cobros=[{"forma": "01", "monto": 1.5}]))
        pos.cerrar_turno(turno, self.cajero, {"01": "500"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está cerrado"):
            self.correr("pos.vender", self.cajero, self.venta_datos(turno))


class DosOrganizacionesTests(Base):
    """Cada caja vende y cuenta en su organización; lo de la otra no se encuentra."""

    @classmethod
    def setUpTestData(cls):
        from djangom.organizacion.models import Membresia, Organizacion

        super().setUpTestData()
        cls.org_a = Organizacion.objects.create(nombre="Razón A", prefijo_folios="AAA")
        cls.org_b = Organizacion.objects.create(nombre="Razón B", prefijo_folios="BBB")
        Membresia.objects.create(usuario=cls.cajero, organizacion=cls.org_a)
        cls.cajero_b = cls.usuario("cajero_b", "cajero")
        Membresia.objects.create(usuario=cls.cajero_b, organizacion=cls.org_b)
        Membresia.objects.create(usuario=cls.supervisor, organizacion=cls.org_a)
        Membresia.objects.create(usuario=cls.mirador, organizacion=cls.org_a)
        Caja.objects.filter(pk=cls.caja.pk).update(organizacion=cls.org_a)
        cls.caja_b = Caja.objects.create(
            nombre="Caja B", almacen=cls.tienda, cliente=cls.publico, organizacion=cls.org_b
        )
        cls.caja.refresh_from_db()

    def test_lo_de_cada_una(self):
        turno_a = self.correr_abrir(self.cajero, self.caja)
        turno_b = self.correr_abrir(self.cajero_b, self.caja_b)
        self.assertEqual((turno_a.organizacion, turno_b.organizacion), (self.org_a, self.org_b))
        self.assertTrue(turno_a.folio.startswith("AAA-"))
        self.assertTrue(turno_b.folio.startswith("BBB-"))
        a = self.vender_como(self.cajero, turno_a)
        b = self.vender_como(self.cajero_b, turno_b)
        hecha_a, hecha_b = VentaMostrador.objects.get(pk=a), VentaMostrador.objects.get(pk=b)
        self.assertEqual((hecha_a.organizacion, hecha_b.organizacion), (self.org_a, self.org_b))
        self.assertEqual(hecha_a.venta.organizacion, self.org_a)
        self.assertEqual(hecha_b.venta.organizacion, self.org_b)
        self.assertTrue(hecha_a.venta.folio_pedido.startswith("AAA-"))
        self.assertTrue(hecha_b.venta.folio_pedido.startswith("BBB-"))
        self.assertEqual({p.organizacion for p in Pago.objects.filter(venta=hecha_b.venta)}, {self.org_b})
        self.assertEqual(hecha_b.turno.movimientos.count(), 0)
        for nombre, datos in (
            ("pos.turno", {"id": turno_b.pk}),
            ("pos.venta", {"id": b}),
            ("pos.cancelar_venta", {"id": b, "motivo": "m"}),
            ("pos.abrir_turno", {"caja": self.caja_b.pk}),
            ("pos.vender", {"turno": turno_b.pk, "clave": str(uuid.uuid4()), "lineas": [{"codigo": "T-1"}]}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                usuario = self.supervisor if nombre == "pos.cancelar_venta" else self.cajero
                acciones.ejecutar(nombre, usuario, datos, via="mcp")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("pos.marcar_facturadas", self.supervisor, {"ventas": [b], "factura": "F"}, via="mcp")
        vistas_a = acciones.ejecutar("pos.ventas", self.mirador, {}, via="mcp").salida
        self.assertEqual([v["id"] for v in vistas_a["ventas"]], [a])
        turnos_a = acciones.ejecutar("pos.turnos", self.mirador, {}, via="mcp").salida
        self.assertEqual([t["id"] for t in turnos_a["turnos"]], [turno_a.pk])
        cajas_a = acciones.ejecutar("pos.cajas", self.mirador, {}, via="mcp").salida
        self.assertEqual([c["id"] for c in cajas_a["cajas"]], [self.caja.pk])

    def test_cada_corte_cuenta_lo_suyo(self):
        from djangom.pos import consultas

        turno_a = self.correr_abrir(self.cajero, self.caja)
        turno_b = self.correr_abrir(self.cajero_b, self.caja_b)
        self.vender_como(self.cajero, turno_a)
        self.assertEqual(consultas.corte_de(turno_a).linea("01").esperado, D("232"))
        self.assertEqual(consultas.corte_de(turno_b).linea("01").esperado, D("0"))

    def test_una_clave_de_otra_organizacion_no_se_revela(self):
        turno_a = self.correr_abrir(self.cajero, self.caja)
        turno_b = self.correr_abrir(self.cajero_b, self.caja_b)
        clave = uuid.uuid4()
        pos.vender(turno_a, self.cajero, [pos.Linea(self.tornillo, D("2"))], [Recibido("01", D("232"))], clave=clave)
        with self.assertRaisesMessage(pos.ValidationError, "ya se usó"):
            pos.vender(
                turno_b, self.cajero_b, [pos.Linea(self.tornillo, D("2"))], [Recibido("01", D("232"))], clave=clave
            )

    def correr_abrir(self, usuario, caja) -> Turno:
        hecho = acciones.ejecutar("pos.abrir_turno", usuario, {"caja": caja.pk}, via="mcp")
        return Turno.objects.get(pk=hecho.salida["id"])

    def vender_como(self, usuario, turno) -> int:
        return acciones.ejecutar("pos.vender", usuario, {
            "turno": turno.pk, "clave": str(uuid.uuid4()), "lineas": [{"codigo": "T-1", "cantidad": "2"}],
            "cobros": [{"forma": "01", "monto": "232"}],
        }, via="mcp").salida["id"]  # fmt: skip
