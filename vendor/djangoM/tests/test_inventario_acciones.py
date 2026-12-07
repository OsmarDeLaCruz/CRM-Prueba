"""djangom.inventario por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en las pantallas del inventario (movimientos manuales, reverso, conteo
físico, almacenes) lo hace un agente por `acciones.ejecutar`, con el mismo permiso, las mismas reglas del formulario
(producto inventariable, almacén activo, traspaso entre almacenes distintos) y los mismos filtros de existencias y
kardex. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.inventario import acciones as acciones_inventario
from djangom.inventario import servicios, vistas, vistas_conteo
from djangom.inventario.models import Almacen, Conteo, Existencia, Movimiento
from tests.paginas import recorrer
from tests.test_inventario_vistas import Base, url

D = Decimal

CONTRATO = {
    "inventario.ajuste": ("escribe", "inventario.editar"),
    "inventario.almacenes": ("lee", "inventario.ver"),
    "inventario.aplicar_conteo": ("escribe", "inventario.administrar"),
    "inventario.cancelar_conteo": ("destructiva", "inventario.administrar"),
    "inventario.capturar_conteo": ("escribe", "inventario.editar"),
    "inventario.conteo": ("lee", "inventario.ver"),
    "inventario.conteos": ("lee", "inventario.ver"),
    "inventario.crear_conteo": ("escribe", "inventario.editar"),
    "inventario.entrada": ("escribe", "inventario.editar"),
    "inventario.existencia": ("lee", "inventario.ver"),
    "inventario.existencias": ("lee", "inventario.ver"),
    "inventario.guardar_almacen": ("configuracion", "inventario.administrar"),
    "inventario.kardex": ("lee", "inventario.ver"),
    "inventario.movimiento": ("lee", "inventario.ver"),
    "inventario.recalcular_existencias": ("configuracion", "inventario.administrar"),
    "inventario.revertir": ("destructiva", "inventario.administrar"),
    "inventario.salida": ("escribe", "inventario.editar"),
    "inventario.traspaso": ("escribe", "inventario.editar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_inventario.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_conteo):
            with self.subTest(vistas=modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {
            a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("inventario.")
        }
        self.assertEqual(propias, CONTRATO)


class Acciones(Base):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion


class MovimientosTests(Acciones):
    def test_cada_tipo_por_mcp(self):
        hecho = self.correr(
            "inventario.entrada", self.almacenista, {"producto": "tor-1", "cantidad": "10", "costo": "2.5"}
        )
        self.assertEqual((hecho.valor.destino, hecho.valor.usuario), (self.central, self.almacenista))
        self.assertEqual(self.bitacora(hecho, "inventario.entrada_registrada").object_id, str(hecho.valor.pk))
        hecho = self.correr("inventario.salida", self.almacenista, {"producto": self.tornillo.pk, "cantidad": 2})
        self.bitacora(hecho, "inventario.salida_registrada")
        datos = {"producto": "TOR-1", "origen": self.central.pk, "destino": self.tienda.pk, "cantidad": "3"}
        self.bitacora(self.correr("inventario.traspaso", self.almacenista, datos), "inventario.traspaso_registrado")
        datos = {"producto": "TOR-1", "almacen": self.tienda.pk, "cantidad": "-1", "motivo": "Rota"}
        self.bitacora(self.correr("inventario.ajuste", self.almacenista, datos), "inventario.ajuste_registrado")
        self.assertEqual(
            list(Movimiento.objects.values_list("tipo", flat=True)), ["entrada", "salida", "traspaso", "ajuste"]
        )
        self.assertEqual((servicios.existencia(self.tornillo, self.central), servicios.existencia(self.tornillo, self.tienda)), (5, 2))  # fmt: skip

    def test_las_reglas_del_formulario(self):
        casos = [
            ("inventario.salida", {"producto": "TOR-1", "cantidad": "2"}, "No alcanza"),
            ("inventario.entrada", {"producto": "SRV-1", "cantidad": "1", "costo": "1"}, "no es inventariable"),
            ("inventario.entrada", {"producto": "NADA", "cantidad": "1", "costo": "1"}, "No hay un producto"),
            ("inventario.entrada", {"producto": "TOR-1", "cantidad": "0", "costo": "1"}, "mayor que cero"),
            ("inventario.entrada", {"producto": "TOR-1", "cantidad": "1", "costo": "-1"}, "no puede ser negativo"),
            (
                "inventario.traspaso",
                {"producto": "TOR-1", "origen": self.central.pk, "destino": self.central.pk, "cantidad": "1"},
                "distinto del de salida",
            ),
            ("inventario.ajuste", {"producto": "TOR-1", "cantidad": "1", "motivo": "  "}, "motivo del ajuste"),
            ("inventario.ajuste", {"producto": "TOR-1", "cantidad": "0", "motivo": "X"}, "de cero no mueve"),
        ]
        for nombre, datos, mensaje in casos:
            with self.subTest(nombre=nombre, datos=datos):
                with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
                    self.correr(nombre, self.almacenista, datos)
        Almacen.objects.filter(pk=self.tienda.pk).update(activo=False)
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("inventario.salida", self.almacenista, {"producto": "TOR-1", "almacen": self.tienda.pk, "cantidad": 1})  # fmt: skip
        self.assertEqual(caso.exception.errores[0]["campo"], "almacen")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("inventario.entrada", self.almacenista, {"producto": "TOR-1", "cantidad": "1"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("inventario.salida", self.almacenista, {"producto": "TOR-1", "cantidad": "1", "folio": "X"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.entrada", self.consulta, {"producto": "TOR-1", "cantidad": "1", "costo": "1"})
        self.assertFalse(Movimiento.objects.exists())

    def test_revertir(self):
        mov = servicios.entrada(self.tornillo, self.central, 5, 1)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.revertir", self.almacenista, {"id": mov.pk, "motivo": "Duplicada"})
        hecho = self.correr("inventario.revertir", self.jefe, {"id": mov.pk, "motivo": "Duplicada"})
        self.assertEqual((hecho.valor.revierte, servicios.existencia(self.tornillo)), (mov, 0))
        self.assertEqual(self.bitacora(hecho, "inventario.movimiento_revertido").object_id, str(mov.pk))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya se revirtió"):
            self.correr("inventario.revertir", self.jefe, {"id": mov.pk, "motivo": "Otra"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("inventario.revertir", self.jefe, {"id": mov.pk + 999, "motivo": "X"})

    def test_la_pantalla_pasa_por_el_ejecutor(self):
        self.entrar(self.almacenista)
        datos = {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": "1", "costo": "1"}
        self.client.post(url("movimiento_nuevo", "entrada"), datos)
        ejecucion = Ejecucion.objects.get(accion="inventario.entrada")
        self.assertEqual(
            (ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.almacenista, Resultado.OK)
        )


class ConteoYAlmacenesTests(Acciones):
    def test_ciclo_del_conteo(self):
        servicios.entrada(self.tornillo, self.central, 10, D("2"))
        hecho = self.correr("inventario.crear_conteo", self.almacenista, {"almacen": self.central.pk})
        conteo = hecho.valor
        self.bitacora(hecho, "inventario.conteo_creado")
        partidas = {p.producto.codigo: p.pk for p in conteo.partidas.select_related("producto")}
        datos = {"id": conteo.pk, "contados": {str(partidas["TOR-1"]): 8, str(partidas["TUE-1"]): None}}
        hecho = self.correr("inventario.capturar_conteo", self.almacenista, datos)
        self.assertEqual(hecho.salida["cambiaron"], 1)
        self.bitacora(hecho, "inventario.conteo_capturado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no puede ser negativo"):
            self.correr("inventario.capturar_conteo", self.almacenista, {"id": conteo.pk, "contados": {partidas["TOR-1"]: "-2"}})  # fmt: skip
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.aplicar_conteo", self.almacenista, {"id": conteo.pk})
        hecho = self.correr("inventario.aplicar_conteo", self.jefe, {"id": conteo.pk})
        self.assertEqual((len(hecho.valor["ajustes"]), servicios.existencia(self.tornillo)), (1, 8))
        self.bitacora(hecho, "inventario.conteo_aplicado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está aplicado"):
            self.correr("inventario.cancelar_conteo", self.jefe, {"id": conteo.pk})
        otro = servicios.crear_conteo(self.central)
        hecho = self.correr("inventario.cancelar_conteo", self.jefe, {"id": otro.pk, "motivo": "Se repite"})
        self.assertEqual(Conteo.objects.get(pk=otro.pk).estado, "cancelado")
        self.bitacora(hecho, "inventario.conteo_cancelado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esa categoría no existe."):
            self.correr("inventario.crear_conteo", self.almacenista, {"almacen": self.central.pk, "categoria": self.ferreteria.pk + 999})  # fmt: skip

    def test_guardar_almacen(self):
        datos = {"nombre": "Bodega", "clave": "bod", "por_defecto": True}
        hecho = self.correr("inventario.guardar_almacen", self.jefe, datos)
        bodega = hecho.valor
        self.assertEqual((bodega.clave, bodega.activo, bodega.por_defecto), ("BOD", True, True))
        self.assertFalse(Almacen.objects.get(pk=self.central.pk).por_defecto)
        self.bitacora(hecho, "inventario.almacen_guardado")
        self.correr("inventario.guardar_almacen", self.jefe, {"id": bodega.pk, "notas": "Atrás"})
        bodega.refresh_from_db()
        self.assertEqual((bodega.nombre, bodega.por_defecto, bodega.notas), ("Bodega", True, "Atrás"))
        servicios.entrada(self.tornillo, self.tienda, 1, 1)
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("inventario.guardar_almacen", self.jefe, {"id": self.tienda.pk, "activo": False})
        self.assertEqual(caso.exception.errores[0]["campo"], "activo")
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("inventario.guardar_almacen", self.jefe, {"nombre": "Otra", "clave": "BOD"})
        self.assertIn("clave", [e["campo"] for e in caso.exception.errores])
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("inventario.guardar_almacen", self.jefe, {"id": 99999, "notas": "X"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.guardar_almacen", self.almacenista, {"nombre": "X", "clave": "X"})

    def test_recalcular_existencias(self):
        servicios.entrada(self.tornillo, self.central, 4, 1)
        Existencia.objects.filter(producto=self.tornillo).update(cantidad=7)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.recalcular_existencias", self.almacenista)
        salida = self.correr("inventario.recalcular_existencias", self.jefe).salida
        self.assertEqual(salida["total"], 1)
        self.assertEqual(
            salida["diferencias"][0],
            {"producto": {"id": self.tornillo.pk, "codigo": "TOR-1"}, "almacen": {"id": self.central.pk, "clave": "CEN"},
             "campo": "cantidad", "guardado": "7.0000", "esperado": "4.0000"},
        )  # fmt: skip
        hecho = self.correr("inventario.recalcular_existencias", self.jefe, {"corregir": True})
        self.assertTrue(hecho.salida["corregidas"])
        self.bitacora(hecho, "inventario.existencias_recalculadas")
        self.assertEqual(servicios.recalcular_existencias(), [])


class LecturaTests(Acciones):
    def setUp(self):
        servicios.entrada(self.tornillo, self.central, 10, D("2"), motivo="Compra inicial")
        servicios.entrada(self.tornillo, self.tienda, 5, D("3"))
        self.salida = servicios.salida(self.tornillo, self.central, 3)
        servicios.revertir(self.salida, self.jefe, "Devolución")
        servicios.entrada(self.tuerca, self.central, 4, D("1.5"))
        servicios.reservar(self.tuerca, self.central, 1, referencia=self.ferreteria)
        self.entrar(self.consulta)

    def test_existencias_da_lo_mismo_que_la_vista(self):
        casos = [
            ({}, {}),
            ({"almacen": self.tienda.pk}, {"almacen": self.tienda.pk}),
            ({"estado": "bajo_minimo"}, {"estado": "bajo_minimo"}),
            ({"estado": "apartados"}, {"estado": "apartados"}),
            ({"categoria": self.ferreteria.pk, "q": "tornillo"}, {"categoria": self.ferreteria.pk, "q": "tornillo"}),
        ]
        for params, datos in casos:
            with self.subTest(params=params):
                r = self.client.get(url("existencias"), params)
                salida = self.correr("inventario.existencias", self.consulta, datos).salida
                self.assertEqual(
                    [(p["codigo"], p["existencia"], p["disponible"], p["valor"]) for p in salida["productos"]],
                    [(p.codigo, str(p.existencia), str(p.disponible), str(p.valor)) for p in r.context["pagina"]],
                )
                self.assertEqual(
                    (salida["valor_total"], salida["bajo_minimo"]),
                    (str(r.context["valor_total"]), r.context["bajo_minimo"]),
                )
        salida = self.correr("inventario.existencias", self.consulta, {"limite": 1}).salida
        self.assertEqual((len(salida["productos"]), salida["total"], salida["ocultas"]), (1, 2, 1))
        with self.assertRaises(acciones.SinPermiso):
            self.correr("inventario.existencias", self.usuario("nadie"))

    def test_kardex_da_lo_mismo_que_la_vista(self):
        mes = f"{timezone.localdate():%Y-%m}"
        casos = [
            ({}, {}),
            ({"almacen": self.central.pk}, {"almacen": self.central.pk}),
            ({"almacen": self.central.pk, "periodo": "mes", "mes": mes}, {"almacen": self.central.pk, "mes": mes}),
            (
                {"periodo": "rango", "desde": "2001-01-01", "hasta": "2001-12-31"},
                {"desde": "2001-01-01", "hasta": "2001-12-31"},
            ),  # fmt: skip
        ]
        for params, datos in casos:
            with self.subTest(params=params):
                r = self.client.get(url("kardex", self.tornillo.pk), params)
                salida = self.correr("inventario.kardex", self.consulta, {"producto": "TOR-1", **datos}).salida
                self.assertEqual(
                    [(m["folio"], m["saldo"], m["revertido"]) for m in salida["renglones"]],
                    [(m.folio, str(m.saldo), m.revertido) for m in r.context["renglones"]],
                )
                self.assertEqual((salida["inicial"], salida["final"]), (str(r.context["inicial"]), str(r.context["final"])))  # fmt: skip
        salida = self.correr("inventario.kardex", self.consulta, {"producto": "TOR-1", "limite": 1}).salida
        self.assertEqual((len(salida["renglones"]), salida["total"], salida["final"]), (1, 4, "15.0000"))
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("inventario.kardex", self.consulta, {"producto": "SRV-1"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("inventario.kardex", self.consulta, {"producto": "TOR-1", "mes": mes, "anio": 2026})

    def test_paginas_y_el_saldo_del_kardex_continua(self):
        recorrer(self, "inventario.existencias", self.consulta, {}, "productos")
        recorrer(self, "inventario.almacenes", self.consulta, {}, "almacenes")
        servicios.crear_conteo(self.central)
        conteo = servicios.crear_conteo(self.tienda)
        recorrer(self, "inventario.conteos", self.consulta, {}, "conteos")
        recorrer(self, "inventario.conteo", self.consulta, {"id": conteo.pk}, "partidas")
        pedido = {"producto": "TOR-1"}
        completo = self.correr("inventario.kardex", self.consulta, pedido).salida["renglones"]
        pagina2 = self.correr("inventario.kardex", self.consulta, {**pedido, "limite": 2, "pagina": 2}).salida
        self.assertEqual([m["saldo"] for m in pagina2["renglones"]], [m["saldo"] for m in completo[2:]])
        self.assertEqual((pagina2["siguiente"], pagina2["final"]), (None, completo[-1]["saldo"]))
        renglones = recorrer(self, "inventario.kardex", self.consulta, pedido, "renglones")
        self.assertEqual([m["saldo"] for m in renglones], [m["saldo"] for m in completo])

    def test_existencia_movimiento_almacenes_y_conteos(self):
        salida = self.correr("inventario.existencia", self.consulta, {"producto": "TUE-1"}).salida
        self.assertEqual((D(salida["existencia"]), D(salida["disponible"])), (4, 3))
        self.assertEqual(salida["reservas"][0]["documento"], str(self.ferreteria))
        salida = self.correr("inventario.existencia", self.consulta, {"producto": "TOR-1", "almacen": self.tienda.pk}).salida  # fmt: skip
        self.assertEqual([a["almacen"]["clave"] for a in salida["por_almacen"]], ["T1"])

        salida = self.correr("inventario.movimiento", self.consulta, {"id": self.salida.pk}).salida
        self.assertEqual((salida["reverso"]["id"], salida["revertible"]), (self.salida.pk + 1, False))
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("inventario.movimiento", self.consulta, {"id": 99999})

        salida = self.correr("inventario.almacenes", self.consulta).salida
        self.assertEqual([(a["clave"], a["por_defecto"]) for a in salida["almacenes"]], [("CEN", True), ("T1", False)])

        conteo = servicios.crear_conteo(self.central)
        partida = conteo.partidas.get(producto=self.tornillo)
        servicios.capturar_conteo(conteo, {partida.pk: "9"})
        servicios.salida(self.tuerca, self.central, 1)
        lista = self.correr("inventario.conteos", self.consulta).salida["conteos"]
        self.assertEqual((lista[0]["folio"], lista[0]["n_contadas"], lista[0]["n_diferencias"]), (conteo.folio, 1, 1))
        salida = self.correr("inventario.conteo", self.consulta, {"id": conteo.pk, "ver": "diferencias"}).salida
        r = self.client.get(url("conteo", conteo.pk), {"ver": "diferencias"})
        self.assertEqual([p["id"] for p in salida["partidas"]], [p.pk for p in r.context["pagina"]])
        self.assertEqual((salida["partidas"][0]["diferencia"], salida["hay_movidos"]), ("-1.0000", True))
