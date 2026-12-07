"""djangom.produccion por acciones: paridad, contrato, eventos, permisos y alcance 404."""

from decimal import Decimal as D
from pathlib import Path

from django.test import SimpleTestCase, override_settings

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.inventario.models import Movimiento
from djangom.produccion import acciones as acciones_produccion
from djangom.produccion import servicios, tablero, vistas
from djangom.produccion.models import EstadoOrden, Etapa
from tests.produccion_base import AJUSTES, Base

CONTRATO = {
    "produccion.cancelar": ("destructiva", "produccion.administrar"),
    "produccion.consumir": ("escribe", "produccion.editar"),
    "produccion.crear": ("escribe", "produccion.editar"),
    "produccion.crear_lista": ("escribe", "produccion.editar"),
    "produccion.detalle": ("lee", "produccion.ver"),
    "produccion.editar": ("escribe", "produccion.editar"),
    "produccion.editar_lista": ("escribe", "produccion.editar"),
    "produccion.etapas": ("lee", "produccion.ver"),
    "produccion.faltantes": ("lee", "produccion.ver"),
    "produccion.guardar_etapa": ("configuracion", "produccion.administrar"),
    "produccion.liberar": ("escribe", "produccion.editar"),
    "produccion.lista_detalle": ("lee", "produccion.ver"),
    "produccion.listado": ("lee", "produccion.ver"),
    "produccion.listas": ("lee", "produccion.ver"),
    "produccion.mover_etapa": ("escribe", "produccion.editar"),
    "produccion.nueva_version": ("escribe", "produccion.editar"),
    "produccion.publicar_lista": ("escribe", "produccion.administrar"),
    "produccion.registrar_avance": ("escribe", "produccion.editar"),
    "produccion.reservar": ("escribe", "produccion.editar"),
    "produccion.retirar_lista": ("escribe", "produccion.administrar"),
    "produccion.retrasos": ("lee", "produccion.ver"),
    "produccion.revertir_avance": ("destructiva", "produccion.administrar"),
    "produccion.revertir_consumo": ("destructiva", "produccion.administrar"),
    "produccion.soltar_reservas": ("escribe", "produccion.editar"),
    "produccion.terminar": ("escribe", "produccion.editar"),
    "produccion.variacion": ("lee", "produccion.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_produccion.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for archivo in (vistas.__file__, tablero.__file__):
            self.assertEqual(paridad.escrituras_directas(Path(archivo), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("produccion.")}
        self.assertEqual(propias, CONTRATO)


class CicloPorAgenteTests(Base):
    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def test_un_agente_maneja_el_ciclo_entero(self):
        lista = self.correr("produccion.nueva_version", self.jefa, {"id": self.lista.pk})
        self.bitacora(lista, "produccion.lista_versionada")
        editada = self.correr("produccion.editar_lista", self.operador, {
            "id": lista.valor["id"],
            "componentes": [
                {"producto": self.tabla.pk, "cantidad": "2"},
                {"producto": self.tornillo.pk, "cantidad": "4", "merma": "10"},
            ],
        })  # fmt: skip
        self.bitacora(editada, "produccion.lista_editada")
        publicada = self.correr("produccion.publicar_lista", self.jefa, {"id": lista.valor["id"]})
        self.bitacora(publicada, "produccion.lista_publicada")

        creada = self.correr("produccion.crear", self.operador, {
            "producto": self.mesa.pk, "cantidad": "10", "almacen_materiales": self.bodega.pk,
            "almacen_destino": self.terminado.pk, "responsable": self.operador.pk,
        })  # fmt: skip
        self.bitacora(creada, "produccion.creada")
        pk = creada.valor["id"]
        self.assertTrue(creada.valor["folio"].startswith("OP-"))

        previo = self.correr("produccion.faltantes", self.lector, {"id": pk})
        self.assertTrue(previo.valor["alcanza"])
        self.assertEqual(previo.valor["materiales"][0]["requerido"], "20.0000")

        self.bitacora(self.correr("produccion.liberar", self.operador, {"id": pk}), "produccion.liberada")
        reservada = self.correr("produccion.reservar", self.operador, {"id": pk})
        self.bitacora(reservada, "produccion.reservada")
        self.assertEqual(reservada.valor["reservado"]["T-1"], "20.0000")

        detalle = self.correr("produccion.detalle", self.lector, {"id": pk}).valor
        materiales = {m["codigo"]: m["id"] for m in detalle["materiales"]}
        consumo = self.correr("produccion.consumir", self.operador, {"id": pk, "partidas": [
            {"material": materiales["T-1"], "cantidad": "20"},
            {"material": materiales["R-1"], "cantidad": "44"},
        ]})  # fmt: skip
        self.bitacora(consumo, "produccion.material_consumido")
        self.assertEqual(consumo.valor["estado"], EstadoOrden.EN_PROCESO)

        etapa = Etapa.objects.exclude(pk=detalle["etapa"]).first()
        self.bitacora(
            self.correr("produccion.mover_etapa", self.operador, {"id": pk, "etapa": etapa.pk}),
            "produccion.etapa_cambiada",
        )

        parcial = self.correr("produccion.registrar_avance", self.operador, {"id": pk, "cantidad": "4"})
        self.bitacora(parcial, "produccion.avance_registrado")
        self.assertEqual(parcial.valor["costo_unitario"], "133.2000")
        ultimo = self.correr("produccion.registrar_avance", self.operador, {"id": pk, "cantidad": "6"})
        self.assertEqual(ultimo.valor["estado"], EstadoOrden.TERMINADA)

        variacion = self.correr("produccion.variacion", self.lector, {}).valor
        self.assertEqual(variacion["totales"]["diferencia"], "244.0000")
        self.assertEqual(variacion["ordenes"][0]["fraccion"], "0.2243")
        self.assertEqual(self.correr("produccion.listado", self.lector, {"estado": "terminada"}).valor["total"], 1)

        cancelada = self.correr("produccion.cancelar", self.jefa, {"id": pk, "motivo": "Prueba"})
        self.bitacora(cancelada, "produccion.cancelada")
        self.assertEqual(self.existencia(self.mesa, self.terminado), D("0"))
        self.assertLibroCuadra()

    def test_revertir_por_agente(self):
        orden = self.liberada()
        consumo = self.consumir(orden, self.tabla, "20")
        avance = servicios.registrar_avance(orden, self.jefa, D("5"))
        hecho = self.correr("produccion.revertir_avance", self.jefa, {"id": orden.pk, "avance": avance.pk, "motivo": "Mal"})
        self.bitacora(hecho, "produccion.avance_revertido")
        hecho = self.correr("produccion.revertir_consumo", self.jefa, {"id": orden.pk, "consumo": consumo.pk, "motivo": "Mal"})
        self.bitacora(hecho, "produccion.consumo_revertido")
        self.assertEqual(self.existencia(self.tabla, self.bodega), D("100"))
        self.assertLibroCuadra()

    def test_terminar_soltar_retirar_y_guardar_etapa(self):
        orden = self.liberada()
        servicios.reservar_materiales(orden, self.jefa)
        self.consumir(orden, self.tabla, "20")
        servicios.registrar_avance(orden, self.jefa, D("3"))
        self.bitacora(self.correr("produccion.soltar_reservas", self.operador, {"id": orden.pk}), "produccion.reservas_soltadas")
        self.bitacora(self.correr("produccion.terminar", self.operador, {"id": orden.pk}), "produccion.terminada")
        repetida = self.correr("produccion.terminar", self.operador, {"id": orden.pk})
        self.assertEqual(repetida.valor["estado"], EstadoOrden.TERMINADA)
        self.bitacora(
            self.correr("produccion.guardar_etapa", self.jefa, {"nombre": "Empaque", "orden": 99}),
            "produccion.etapa_guardada",
        )
        self.assertIn("Empaque", [e["nombre"] for e in self.correr("produccion.etapas", self.lector).valor["etapas"]])
        self.bitacora(self.correr("produccion.retirar_lista", self.jefa, {"id": self.lista.pk}), "produccion.lista_retirada")
        self.assertEqual(self.correr("produccion.listas", self.lector, {"estado": "retirada"}).valor["total"], 1)
        self.assertTrue(self.correr("produccion.lista_detalle", self.lector, {"id": self.lista.pk}).valor["usada"])

    def test_crear_lista_con_componentes(self):
        hecho = self.correr("produccion.crear_lista", self.operador, {
            "producto": self.tabla.pk, "componentes": [{"producto": self.tornillo.pk, "cantidad": "8"}],
        })  # fmt: skip
        self.bitacora(hecho, "produccion.lista_creada")

    def test_reglas_llegan_como_rechazo(self):
        orden = self.liberada("60")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("produccion.reservar", self.operador, {"id": orden.pk})
        material = self.material(orden, self.tabla)
        antes = Movimiento.objects.count()
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("produccion.consumir", self.operador, {"id": orden.pk, "partidas": [
                {"material": material.pk, "cantidad": "101"},
            ]})  # fmt: skip
        self.assertIn("No alcanza", caso.exception.mensaje)
        self.assertEqual(Movimiento.objects.count(), antes)

    def test_material_de_otra_orden_se_rechaza(self):
        orden, otra = self.liberada(), self.liberada()
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("produccion.consumir", self.operador, {"id": orden.pk, "partidas": [
                {"material": self.material(otra, self.tabla).pk, "cantidad": "1"},
            ]})  # fmt: skip

    def test_campo_de_mas_y_motivo_vacio_son_entrada_invalida(self):
        orden = self.liberada()
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("produccion.cancelar", self.jefa, {"id": orden.pk, "motivo": ""})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("produccion.liberar", self.jefa, {"id": orden.pk, "x": 1})

    def test_editar_no_quita_lo_obligatorio(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("produccion.editar", self.operador, {"id": self.orden().pk, "cantidad": None})


class PermisosTests(Base):
    def test_el_lector_no_escribe(self):
        orden = self.liberada()
        for nombre, datos in (("produccion.liberar", {"id": orden.pk}), ("produccion.crear", {"producto": self.mesa.pk, "cantidad": "1"})):
            with self.subTest(nombre), self.assertRaises(acciones.SinPermiso):
                self.correr(nombre, self.lector, datos)

    def test_el_operador_no_cancela_ni_publica(self):
        orden = self.liberada()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("produccion.cancelar", self.operador, {"id": orden.pk, "motivo": "x"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("produccion.publicar_lista", self.operador, {"id": self.lista.pk})


@override_settings(DJANGOM={**AJUSTES, "PRODUCCION_ALCANCE_POR_RESPONSABLE": True})
class AlcanceTests(Base):
    def test_lo_ajeno_no_se_encuentra_y_no_sale_en_listas(self):
        ajena = self.liberada(responsable=self.otro)
        propia = self.liberada(responsable=self.operador)
        for nombre, datos in (
            ("produccion.detalle", {"id": ajena.pk}),
            ("produccion.faltantes", {"id": ajena.pk}),
            ("produccion.reservar", {"id": ajena.pk}),
            ("produccion.mover_etapa", {"id": ajena.pk, "etapa": ajena.etapa_id}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.operador, datos)
        filas = self.correr("produccion.listado", self.operador).valor["ordenes"]
        self.assertEqual([f["id"] for f in filas], [propia.pk])
        self.assertEqual(self.correr("produccion.detalle", self.jefa, {"id": ajena.pk}).valor["id"], ajena.pk)
