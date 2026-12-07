"""djangom.compras por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace con órdenes, recepciones y facturas de proveedor lo hace un agente por
`acciones.ejecutar`, con el mismo permiso (pagar pide «pagos.administrar»), el mismo alcance «solo mis compras», las
mismas reglas del formulario y los mismos filtros de los listados. El XML del proveedor marca el contexto como
contaminado. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

import base64
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.adjuntos.models import Adjunto
from djangom.compras import acciones as acciones_compras
from djangom.compras import documentos, facturas, servicios, vistas, vistas_captura, vistas_facturas
from djangom.compras.models import Estado, EstadoFactura, EstadoRecepcion, OrdenCompra
from tests.compras_base import AJUSTES, FETCH, Base, D, User, xml
from tests.paginas import recorrer

VISTAS = [Path(m.__file__) for m in (vistas, vistas_captura, vistas_facturas)]

CONTRATO = {
    "compras.buscar_producto": ("lee", "compras.editar"),
    "compras.calcular": ("lee", "compras.editar"),
    "compras.cancelar": ("destructiva", "compras.editar"),
    "compras.cancelar_factura": ("destructiva", "compras.editar"),
    "compras.crear": ("escribe", "compras.editar"),
    "compras.editar": ("escribe", "compras.editar"),
    "compras.enviar": ("escribe", "compras.editar"),
    "compras.enviar_correo": ("escribe", "compras.editar"),
    "compras.factura": ("lee", "compras.ver"),
    "compras.facturas": ("lee", "compras.ver"),
    "compras.orden": ("lee", "compras.ver"),
    "compras.ordenes": ("lee", "compras.ver"),
    "compras.pagar_factura": ("dinero", "pagos.administrar"),
    "compras.reabrir": ("escribe", "compras.editar"),
    "compras.recibir": ("escribe", "compras.editar"),
    "compras.registrar_factura": ("escribe", "compras.editar"),
    "compras.revertir_recepcion": ("destructiva", "compras.editar"),
}
SOLO_MIS_COMPRAS = override_settings(DJANGOM={**AJUSTES, "COMPRAS_ALCANCE_POR_COMPRADOR": True})


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_compras.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        # servicios, y también facturas y documentos, que las vistas importan directo.
        for ruta in VISTAS:
            for modulo in (servicios, facturas, documentos):
                with self.subTest(vista=ruta.name, modulo=modulo.__name__):
                    self.assertEqual(paridad.escrituras_directas(ruta, modulo), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("compras.")}
        self.assertEqual(propias, CONTRATO)
        externas = {a.nombre for a in registro.todas() if a.nombre.startswith("compras.") and a.externa}
        self.assertEqual(externas, {"compras.enviar_correo", "compras.registrar_factura"})


class Ejecutor(Base):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion


class OrdenTests(Ejecutor):
    def test_crear_editar_y_enviar(self):
        datos = {"proveedor": self.proveedor.pk, "partidas": [{"producto": self.tornillo.pk, "cantidad": "10"}]}
        hecho = self.correr("compras.crear", self.comprador, datos)
        orden = hecho.valor
        self.assertEqual((orden.estado, orden.comprador, orden.total), (Estado.BORRADOR, self.comprador, D("580.00")))
        self.assertEqual(self.bitacora(hecho, "compras.creada").object_id, str(orden.pk))
        hecho = self.correr("compras.editar", self.comprador, {"id": orden.pk, "notas": "Urgente"})
        orden.refresh_from_db()
        self.assertEqual((orden.notas, orden.partidas.count(), orden.total), ("Urgente", 1, D("580.00")))
        self.bitacora(hecho, "compras.editada")
        libre = {"descripcion": "Flete", "cantidad": "1", "costo_unitario": "100"}
        self.correr("compras.editar", self.comprador, {"id": orden.pk, "partidas": [libre]})
        self.assertEqual(list(orden.partidas.values_list("descripcion", flat=True)), ["Flete"])
        hecho = self.correr("compras.enviar", self.comprador, {"id": orden.pk})
        self.assertEqual(hecho.valor.estado, Estado.ENVIADA)
        self.bitacora(hecho, "compras.enviada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Solo se edita un borrador"):
            self.correr("compras.editar", self.comprador, {"id": orden.pk, "notas": "Tarde"})
        hecho = self.correr("compras.reabrir", self.comprador, {"id": orden.pk, "nota": "Corregir"})
        self.assertEqual(hecho.valor.estado, Estado.BORRADOR)
        self.bitacora(hecho, "compras.reabierta")

    def test_crear_con_las_reglas_del_formulario(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está activo como proveedor"):
            self.correr("compras.crear", self.comprador, {"proveedor": self.cliente.pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige una moneda del catálogo"):
            self.correr("compras.crear", self.comprador, {"proveedor": self.proveedor.pk, "moneda": "XYZ"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No hay un producto con ese id"):
            datos = {"proveedor": self.proveedor.pk, "partidas": [{"producto": 999999, "cantidad": "1"}]}
            self.correr("compras.crear", self.comprador, datos)
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("compras.crear", self.comprador, {"proveedor": self.proveedor.pk, "estado": "enviada"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("compras.crear", self.consulta, {"proveedor": self.proveedor.pk})
        self.assertFalse(OrdenCompra.objects.exists())

    def test_token_no_repite_la_orden(self):
        datos = {"proveedor": self.proveedor.pk, "token": "6f1d2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b"}
        primera = self.correr("compras.crear", self.comprador, datos).valor
        self.assertEqual(self.correr("compras.crear", self.comprador, datos).valor.pk, primera.pk)
        self.assertEqual(OrdenCompra.objects.count(), 1)

    @SOLO_MIS_COMPRAS
    def test_solo_mis_compras(self):
        orden = self.orden()
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("compras.enviar", self.otro, {"id": orden.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("compras.orden", self.otro, {"id": orden.pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "se queda con su comprador"):
            self.correr("compras.crear", self.otro, {"proveedor": self.proveedor.pk, "comprador": self.comprador.pk})
        self.assertEqual(self.correr("compras.ordenes", self.otro, {}).salida["total"], 0)

    def test_recibir_revertir_y_cancelar(self):
        orden = self.enviada()
        pk = orden.partidas.get().pk
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "solo falta recibir 10"):
            self.correr(
                "compras.recibir", self.comprador, {"id": orden.pk, "partidas": [{"partida": pk, "cantidad": "11"}]}
            )
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de esta orden"):
            self.correr(
                "compras.recibir", self.comprador, {"id": orden.pk, "partidas": [{"partida": 999, "cantidad": "1"}]}
            )
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("compras.recibir", self.comprador,
                        {"id": orden.pk, "partidas": [{"partida": pk, "cantidad": "4", "costo": "-1"}]})  # fmt: skip
        hecho = self.correr(
            "compras.recibir", self.comprador,
            {"id": orden.pk, "partidas": [{"partida": pk, "cantidad": "4", "costo": "48.5"}]},
        )  # fmt: skip
        recepcion = hecho.valor
        # T2-04: el costo de la factura queda en la recepción.
        self.assertEqual(recepcion.partidas.get().costo_unitario, Decimal("48.5"))
        self.bitacora(hecho, "compras.recibida")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, Estado.RECIBIDA_PARCIAL)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "reviértela antes de cancelar"):
            self.correr("compras.cancelar", self.comprador, {"id": orden.pk, "motivo": "Ya no"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Escribe por qué"):
            self.correr("compras.revertir_recepcion", self.comprador, {"id": recepcion.pk, "motivo": " "})
        hecho = self.correr("compras.revertir_recepcion", self.comprador, {"id": recepcion.pk, "motivo": "Error"})
        self.assertEqual(hecho.valor.estado, EstadoRecepcion.REVERTIDA)
        self.bitacora(hecho, "compras.recepcion_revertida")
        hecho = self.correr("compras.cancelar", self.comprador, {"id": orden.pk, "motivo": "Ya no"})
        self.assertEqual((hecho.valor.estado, hecho.valor.motivo_cancelacion), (Estado.CANCELADA, "Ya no"))
        self.bitacora(hecho, "compras.cancelada")

    @SOLO_MIS_COMPRAS
    def test_revertir_recepcion_ajena(self):
        orden = self.recibida("4")
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("compras.revertir_recepcion", self.otro, {"id": orden.recepciones.get().pk, "motivo": "X"})

    @mock.patch.object(documentos, "pdf_de", return_value=b"%PDF-1.4 falso")
    def test_correo_envia_el_borrador_y_no_se_simula(self, _pdf):
        orden = self.orden()
        datos = {"id": orden.pk, "para": "ventas@proveedora.test", "asunto": "Orden", "mensaje": "Va"}
        with self.assertRaises(acciones.NoSimulable):
            acciones.ejecutar("compras.enviar_correo", self.comprador, datos, via="mcp", simular=True)
        hecho = self.correr("compras.enviar_correo", self.comprador, datos)
        self.assertEqual(hecho.valor["enviados"], ["ventas@proveedora.test"])
        self.assertEqual(hecho.valor["orden"].estado, Estado.ENVIADA)
        self.bitacora(hecho, "compras.correo_enviado")

    @override_settings(ROOT_URLCONF="tests.compras_urls")
    def test_la_pantalla_pasa_por_el_ejecutor(self):
        orden = self.orden()
        self.client.force_login(self.comprador)
        self.client.post(reverse("djangom_compras:enviar", args=[orden.pk]))
        ejecucion = Ejecucion.objects.get(accion="compras.enviar")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.comprador, Resultado.OK))


class FacturaTests(Ejecutor):
    def test_registrar_por_xml_contamina(self):
        orden = self.recibida("10")
        datos = {"xml": xml().decode("utf-8"), "xml_nombre": "factura.xml", "ordenes": [orden.pk]}
        with mock.patch.object(contexto, "contaminar", wraps=contexto.contaminar) as contaminar:
            hecho = self.correr("compras.registrar_factura", self.comprador, datos)
        contaminar.assert_called_once()
        factura = hecho.valor
        self.assertEqual(
            (factura.proveedor, factura.total, list(factura.ordenes.all())), (self.proveedor, D("580.00"), [orden])
        )
        self.assertEqual(Adjunto.objects.get(object_id=str(factura.pk)).nombre, "factura.xml")
        self.bitacora(hecho, "compras.factura_registrada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está registrado"):
            self.correr("compras.registrar_factura", self.comprador, {"xml_base64": base64.b64encode(xml()).decode()})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No es base64"):
            self.correr("compras.registrar_factura", self.comprador, {"xml_base64": "no es base64!"})
        with self.assertRaises(acciones.NoSimulable):
            acciones.ejecutar("compras.registrar_factura", self.comprador, datos, via="mcp", simular=True)

    def test_registrar_a_mano_sobre_lo_ajeno(self):
        datos = {"proveedor": self.proveedor.pk, "folio": "B-9", "fecha": str(timezone.localdate()), "total": "1160",
                 "traslados": "160"}  # fmt: skip
        factura = self.correr("compras.registrar_factura", self.comprador, datos).valor
        self.assertEqual((factura.subtotal, factura.rfc_emisor), (D("1000.00"), "PRV020202CD3"))
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("compras.registrar_factura", self.comprador, {**datos, "folio": "B-10", "ordenes": [999999]})

    def test_pagar_y_cancelar(self):
        factura = servicios.registrar_factura(self.comprador, {}, xml=xml())
        pago = {"id": factura.pk, "monto": "100", "fecha": str(timezone.localdate()), "forma_pago": "03"}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("compras.pagar_factura", self.comprador, pago)
        hecho = self.correr("compras.pagar_factura", self.tesorero, pago)
        self.assertEqual(hecho.valor[0].monto, D("100.00"))
        self.bitacora(hecho, "compras.factura_pagada")
        factura.refresh_from_db()
        self.assertEqual(factura.estado, EstadoFactura.PAGADA_PARCIAL)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Tiene pagos"):
            self.correr("compras.cancelar_factura", self.comprador, {"id": factura.pk, "motivo": "Error"})
        otra = servicios.registrar_factura(
            self.comprador, {"proveedor": self.proveedor, "folio": "X", "fecha": timezone.localdate(), "total": "10"}
        )
        hecho = self.correr("compras.cancelar_factura", self.comprador, {"id": otra.pk, "motivo": "Error"})
        self.assertEqual(hecho.valor.estado, EstadoFactura.CANCELADA)
        self.bitacora(hecho, "compras.factura_cancelada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "cancelada: no se paga"):
            self.correr("compras.pagar_factura", self.tesorero, {**pago, "id": otra.pk})


@override_settings(ROOT_URLCONF="tests.compras_urls")
class LecturaTests(Ejecutor):
    def setUp(self):
        self.borrador = self.orden(notas="borrador")
        self.enviada_ = self.enviada()
        self.recibida_ = self.recibida("4")
        self.ajena = self.orden(usuario=self.otro, proveedor=self.otro_proveedor)
        self.cancelada = servicios.cancelar(self.orden(), self.comprador, "No")
        self.f1 = servicios.registrar_factura(self.comprador, {}, ordenes=[self.recibida_], xml=xml())
        hoy = timezone.localdate()
        self.f2 = servicios.registrar_factura(
            self.comprador, {"proveedor": self.otro_proveedor, "folio": "Z", "fecha": hoy, "total": "50"}
        )
        servicios.pagar_factura(self.f2, self.tesorero, "50", fecha=hoy)

    def por_vista(self, nombre, usuario, params, llave="resultados"):
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse(nombre), params, **FETCH)
        return [r["id"] for r in respuesta.json()[llave]]

    def test_ordenes_da_lo_mismo_que_la_vista(self):
        mes = f"{timezone.localdate():%Y-%m}"
        casos = [
            (self.comprador, {}, {}),
            (self.comprador, {"estado": "abiertas"}, {"estado": "abiertas"}),
            (self.comprador, {"estado": "cancelada"}, {"estado": "cancelada"}),
            (self.comprador, {"proveedor": self.otro_proveedor.pk}, {"proveedor": self.otro_proveedor.pk}),
            (self.otro, {"comprador": "yo"}, {"comprador": "yo"}),
            (self.comprador, {"q": self.enviada_.folio}, {"q": self.enviada_.folio}),
            (self.comprador, {"periodo": "mes", "mes": mes}, {"mes": mes}),
            (self.comprador, {"periodo": "mes", "mes": "2021-01"}, {"mes": "2021-01"}),
        ]
        for usuario, params, datos in casos:
            with self.subTest(params=params):
                salida = self.correr("compras.ordenes", usuario, datos).salida
                vista = self.por_vista("djangom_compras:listado", usuario, params)
                self.assertEqual([o["id"] for o in salida["ordenes"]], vista)
        salida = self.correr("compras.ordenes", self.comprador, {"limite": 2}).salida
        self.assertEqual((len(salida["ordenes"]), salida["total"], salida["ocultas"]), (2, 5, 3))
        self.assertEqual(salida["sumas"][0]["moneda"], "MXN")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("compras.ordenes", User.objects.create_user("nadie", password="x"), {})

    def test_facturas_da_lo_mismo_que_la_vista(self):
        casos = [{}, {"estado": "todas"}, {"estado": "pagada"}, {"proveedor": self.proveedor.pk}, {"q": "Z"}]
        for params in casos:
            with self.subTest(params=params):
                salida = self.correr("compras.facturas", self.consulta, params).salida
                vista = self.por_vista("djangom_compras:facturas", self.consulta, params)
                self.assertEqual([f["id"] for f in salida["facturas"]], vista)
        fila = self.correr("compras.facturas", self.consulta, {}).salida["facturas"][0]
        self.assertEqual((fila["id"], fila["pagado"], fila["saldo"]), (self.f1.pk, "0", "580.00"))

    def test_facturas_pagina(self):
        ids = recorrer(self, "compras.facturas", self.consulta, {"estado": "todas"}, "facturas")
        self.assertEqual(len(ids), 2)

    def test_detalle_de_orden(self):
        salida = self.correr("compras.orden", self.consulta, {"id": self.recibida_.pk}).salida
        p = salida["partidas"][0]
        self.assertEqual((D(p["recibido"]), D(p["pendiente"])), (D("4"), D("6")))
        self.assertEqual(salida["valor_recibido"], "232.00")
        self.assertEqual([f["id"] for f in salida["facturas"]], [self.f1.pk])
        self.assertEqual(salida["recepciones"][0]["vigente"], True)
        self.assertEqual(salida["acciones"]["recibir"], False)  # consulta no edita
        acciones_ = self.correr("compras.orden", self.comprador, {"id": self.recibida_.pk}).salida["acciones"]
        self.assertEqual((acciones_["recibir"], acciones_["cancelar"], acciones_["editar"]), (True, True, False))

    def test_detalle_de_factura_contamina(self):
        with mock.patch.object(contexto, "contaminar") as contaminar:
            salida = self.correr("compras.factura", self.consulta, {"id": self.f1.pk}).salida
        contaminar.assert_called_once()
        self.assertEqual((salida["uuid"], salida["saldo"], salida["puede_pagar"]), (self.f1.uuid, "580.00", False))
        self.assertEqual([o["id"] for o in salida["ordenes"]], [self.recibida_.pk])
        salida = self.correr("compras.factura", self.tesorero, {"id": self.f2.pk}).salida
        self.assertEqual((salida["estado"], len(salida["pagos"]), salida["puede_pagar"]), ("pagada", 1, False))

    def test_calcular_no_guarda(self):
        partidas = [{"producto": self.tornillo.pk, "cantidad": "2"}, {"descripcion": "Flete", "cantidad": "1",
                                                                       "costo_unitario": "100"}]  # fmt: skip
        salida = self.correr("compras.calcular", self.comprador, {"partidas": partidas}).salida
        self.assertEqual((salida["total"], salida["partidas"][0]["importe"]), ("232.00", "100.00"))
        antes = OrdenCompra.objects.count()
        salida = self.correr("compras.calcular", self.comprador, {"id": self.borrador.pk, "partidas": partidas}).salida
        self.assertEqual(OrdenCompra.objects.count(), antes)
        self.borrador.refresh_from_db()
        self.assertEqual(self.borrador.total, D("580.00"))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya no es un borrador"):
            self.correr("compras.calcular", self.comprador, {"id": self.enviada_.pk, "partidas": partidas})

    def test_buscar_producto_como_la_captura(self):
        salida = self.correr("compras.buscar_producto", self.comprador, {"q": "t-1"}).salida
        self.client.force_login(self.comprador)
        vista = self.client.get(reverse("djangom_compras:buscar_producto"), {"q": "t-1"}).json()
        self.assertEqual(salida, vista)
        self.assertEqual(D(salida["resultados"][0]["costo"]), D("50"))
        with self.assertRaises(acciones.SinPermiso):
            self.correr("compras.buscar_producto", self.consulta, {"q": "t"})
