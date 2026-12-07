"""djangom.ventas por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en el listado, la captura, el detalle y las entregas lo hace un agente
por `acciones.ejecutar`, con el mismo permiso, el mismo alcance «solo mis ventas», las mismas reglas del formulario de
la captura y los mismos filtros del listado. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.ventas import acciones as acciones_ventas
from djangom.ventas import documentos, servicios, vistas, vistas_captura
from djangom.ventas.models import Estado, Venta
from tests.test_ventas_vistas import datos_captura
from tests.ventas_base import AJUSTES, FETCH, Base, D, partida

PDF_FALSO = b"%PDF-1.7 falso"
ALCANCE = override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True})

CONTRATO = {
    "ventas.aceptar": ("escribe", "ventas.editar"),
    "ventas.agregar_partida": ("escribe", "ventas.editar"),
    "ventas.calcular_nota": ("lee", "ventas.ver"),
    "ventas.cancelar": ("destructiva", "ventas.editar"),
    "ventas.cancelar_nota": ("dinero", "ventas.administrar"),
    "ventas.crear": ("escribe", "ventas.editar"),
    "ventas.detalle": ("lee", "ventas.ver"),
    "ventas.duplicar": ("escribe", "ventas.editar"),
    "ventas.nueva_version": ("escribe", "ventas.editar"),
    "ventas.editar": ("escribe", "ventas.editar"),
    "ventas.emitir_nota": ("dinero", "ventas.administrar"),
    "ventas.enviar": ("escribe", "ventas.editar"),
    "ventas.enviar_correo": ("escribe", "ventas.editar"),
    "ventas.listado": ("lee", "ventas.ver"),
    "ventas.marcar_nota_timbrada": ("fiscal", "ventas.administrar"),
    "ventas.mover_partida": ("escribe", "ventas.editar"),
    "ventas.nota": ("lee", "ventas.ver"),
    "ventas.notas": ("lee", "ventas.ver"),
    "ventas.quitar_partida": ("destructiva", "ventas.editar"),
    "ventas.reabrir": ("escribe", "ventas.editar"),
    "ventas.registrar_entrega": ("escribe", "ventas.editar"),
    "ventas.revertir_entrega": ("escribe", "ventas.editar"),
    "ventas.vista_previa": ("lee", "ventas.editar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_ventas.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_captura):
            with self.subTest(vistas=modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("ventas.")}
        self.assertEqual(propias, CONTRATO)
        externas = {a.nombre for a in registro.todas() if a.nombre.startswith("ventas.") and a.externa}
        self.assertEqual(externas, {"ventas.enviar_correo"})


class Acciones(Base):
    def correr(self, nombre, datos, usuario=None):
        return acciones.ejecutar(nombre, usuario or self.vendedor, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion


class CapturaTests(Acciones):
    def test_crear_con_partidas(self):
        datos = {
            "cliente": self.cliente.pk, "direccion_entrega": self.direccion.pk, "notas": "Entrega en mostrador",
            "partidas": [
                {"producto": self.tornillo.pk, "cantidad": "2"},
                {"descripcion": "Flete", "cantidad": "1", "precio_unitario": "250"},
            ],
        }  # fmt: skip
        hecho = self.correr("ventas.crear", datos)
        v = hecho.valor
        self.assertEqual((v.estado, v.vendedor, v.creado_por, v.notas), (Estado.BORRADOR, self.vendedor, self.vendedor,
                                                                          "Entrega en mostrador"))  # fmt: skip
        self.assertEqual([p.descripcion for p in v.partidas.all()], ["Tornillo", "Flete"])
        self.assertEqual(v.partidas.first().precio_unitario, D("100"))
        self.assertEqual(v.total, D("522.00"))  # (200 + 250) con IVA 16 %
        self.assertEqual(self.bitacora(hecho, "ventas.creada").object_id, str(v.pk))
        self.assertEqual(hecho.salida["id"], v.pk)

    def test_crear_con_las_reglas_de_la_captura(self):
        inactivo = self.cliente.__class__.objects.create(tipo="persona", nombre="Sin activar", activo=False)
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("ventas.crear", {"cliente": inactivo.pk})
        self.assertEqual(caso.exception.errores[0]["campo"], "cliente")
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("ventas.crear", {"cliente": self.cliente.pk, "moneda": "USD"})
        self.assertEqual(caso.exception.errores[0]["campo"], "tipo_cambio")
        sin_producto = [{"producto": self.tornillo.pk}, {"producto": 999999}]
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No hay un producto con id 999999."):
            self.correr("ventas.crear", {"cliente": self.cliente.pk, "partidas": sin_producto})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("ventas.crear", {"cliente": self.cliente.pk, "folio": "COT-9"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("ventas.crear", {"cliente": self.cliente.pk, "moneda": "ZZZ"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("ventas.crear", {"cliente": self.cliente.pk}, self.consulta)
        self.assertFalse(Venta.objects.exists())
        with ALCANCE:
            hecho = self.correr("ventas.crear", {"cliente": self.cliente.pk, "vendedor": self.otro.pk})
        self.assertEqual(hecho.valor.vendedor, self.vendedor)  # con «solo mis ventas» no se la pasa a otro

    def test_editar_solo_lo_que_viene(self):
        v = self.venta([partida(self.tornillo, "2"), partida(self.libro, "1")], notas="Antes")
        hecho = self.correr("ventas.editar", {"id": v.pk, "notas_internas": "Llamar antes"})
        v.refresh_from_db()
        self.assertEqual((v.notas, v.notas_internas, v.partidas.count()), ("Antes", "Llamar antes", 2))
        self.bitacora(hecho, "ventas.editada")
        libro = v.partidas.get(codigo="L-1")
        self.correr("ventas.editar", {"id": v.pk, "partidas": [{"id": libro.pk, "producto": self.libro.pk}]})
        self.assertEqual(list(v.partidas.values_list("pk", flat=True)), [libro.pk])
        servicios.enviar(v, self.vendedor)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Solo se edita un borrador; está enviada."):
            self.correr("ventas.editar", {"id": v.pk, "notas": "Tarde"})
        ajena = self.venta(usuario=self.otro)
        with ALCANCE, self.assertRaises(acciones.NoEncontrado):
            self.correr("ventas.editar", {"id": ajena.pk, "notas": "Mía"})

    def test_agregar_mover_y_quitar_partida(self):
        v = self.venta([partida(self.tornillo, "1")])
        hecho = self.correr("ventas.agregar_partida", {"id": v.pk, "producto": self.libro.pk, "cantidad": "3"})
        self.assertEqual((hecho.valor.descripcion, hecho.valor.orden), ("Libro", 2))
        self.bitacora(hecho, "ventas.partida_agregada")
        self.correr("ventas.mover_partida", {"partida": hecho.valor.pk, "posicion": 1})
        self.assertEqual([p.descripcion for p in v.partidas.all()], ["Libro", "Tornillo"])
        hecho = self.correr("ventas.quitar_partida", {"partida": hecho.valor.pk})
        self.assertEqual(hecho.valor.total, D("116.00"))
        self.bitacora(hecho, "ventas.partida_quitada")
        ajena = self.venta(usuario=self.otro)
        with ALCANCE, self.assertRaises(acciones.NoEncontrado):
            self.correr("ventas.quitar_partida", {"partida": ajena.partidas.get().pk})

    def test_la_captura_pasa_por_el_ejecutor(self):
        self.client.force_login(self.vendedor)
        datos = datos_captura(self.cliente, [{"buscar": "T-1", "cantidad": "2"}])
        self.client.post(reverse("djangom_ventas:nueva"), datos)
        ejecucion = Ejecucion.objects.get(accion="ventas.crear")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.vendedor, Resultado.OK))
        v = Venta.objects.get()
        datos = datos_captura(self.cliente, [{"buscar": "T-1", "cantidad": "0"}])
        r = self.client.post(reverse("djangom_ventas:editar", args=[v.pk]), datos, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("partidas-0-cantidad", r.json()["errores"])
        self.assertEqual(Ejecucion.objects.get(accion="ventas.editar").resultado, Resultado.RECHAZADA)


class EstadoTests(Acciones):
    def test_enviar_reabrir_aceptar(self):
        v = self.venta()
        hecho = self.correr("ventas.enviar", {"id": v.pk, "nota": "Por WhatsApp"})
        self.assertEqual((hecho.valor.estado, hecho.salida["id"]), (Estado.ENVIADA, v.pk))
        self.bitacora(hecho, "ventas.enviada")
        self.bitacora(self.correr("ventas.reabrir", {"id": v.pk}), "ventas.reabierta")
        hecho = self.correr("ventas.aceptar", {"id": v.pk})
        self.assertEqual((hecho.valor.estado, hecho.valor.folio_pedido), (Estado.ACEPTADA, "PED-00001"))
        self.bitacora(hecho, "ventas.aceptada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No se puede enviar: está pedido."):
            self.correr("ventas.enviar", {"id": v.pk})
        self.assertEqual(Ejecucion.objects.order_by("-pk").first().resultado, Resultado.RECHAZADA)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("ventas.reabrir", {"id": v.pk}, self.consulta)
        sin_partidas = self.venta([])
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Agrega al menos una partida"):
            self.correr("ventas.aceptar", {"id": sin_partidas.pk})

    def test_entregar_revertir_y_cancelar(self):
        v = self.pedido([partida(self.tornillo, "3")])
        p = v.partidas.get()
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("ventas.registrar_entrega", {"id": v.pk, "partidas": [{"partida": p.pk, "cantidad": "5"}]})
        self.assertEqual(caso.exception.errores[0]["campo"], f"cantidad_{p.pk}")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no lleva almacén"):
            self.correr("ventas.registrar_entrega", {"id": v.pk, "partidas": [], "almacen": 1})
        datos = {"id": v.pk, "partidas": [{"partida": p.pk, "cantidad": "2"}], "notas": "Paquetería"}
        hecho = self.correr("ventas.registrar_entrega", datos)
        entrega = hecho.valor
        self.assertEqual((entrega.numero, Venta.objects.get(pk=v.pk).estado), (1, Estado.ENTREGA_PARCIAL))
        self.bitacora(hecho, "ventas.entrega_registrada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "reviértela antes de cancelar"):
            self.correr("ventas.cancelar", {"id": v.pk, "motivo": "Ya no lo quiere"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Escribe por qué se revierte la entrega."):
            self.correr("ventas.revertir_entrega", {"id": entrega.pk})
        with ALCANCE, self.assertRaises(acciones.NoEncontrado):
            self.correr("ventas.revertir_entrega", {"id": entrega.pk, "motivo": "Error"}, self.otro)
        hecho = self.correr("ventas.revertir_entrega", {"id": entrega.pk, "motivo": "Salió de más"})
        self.assertEqual(Venta.objects.get(pk=v.pk).estado, Estado.ACEPTADA)
        self.bitacora(hecho, "ventas.entrega_revertida")
        hecho = self.correr("ventas.cancelar", {"id": v.pk, "motivo": "Ya no lo quiere"})
        self.assertEqual((hecho.valor.estado, hecho.valor.motivo_cancelacion), (Estado.CANCELADA, "Ya no lo quiere"))
        self.bitacora(hecho, "ventas.cancelada")

    def test_duplicar(self):
        v = self.pedido([partida(self.tornillo, "2")])
        hecho = self.correr("ventas.duplicar", {"id": v.pk})
        copia = hecho.valor
        self.assertEqual((copia.estado, copia.cliente, copia.total), (Estado.BORRADOR, v.cliente, v.total))
        self.assertNotEqual(copia.pk, v.pk)
        self.bitacora(hecho, "ventas.duplicada")

    @mock.patch.object(documentos, "pdf_de", return_value=PDF_FALSO)
    def test_correo_con_lo_que_propone_la_pantalla(self, _pdf):
        v = self.venta()
        with self.assertRaises(acciones.NoSimulable):
            acciones.ejecutar("ventas.enviar_correo", self.vendedor, {"id": v.pk}, simular=True)
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("ventas.enviar_correo", {"id": v.pk, "para": "no-es-correo"})
        self.assertEqual(caso.exception.errores[0]["campo"], "para")
        hecho = self.correr("ventas.enviar_correo", {"id": v.pk})
        self.assertEqual(hecho.salida, {"enviados": ["compras@ejemplo.test"]})
        self.assertEqual(mail.outbox[0].subject, v.titulo)
        self.assertEqual(Venta.objects.get(pk=v.pk).estado, Estado.ENVIADA)
        self.bitacora(hecho, "ventas.correo_enviado")

    def test_la_pantalla_pasa_por_el_ejecutor(self):
        v = self.venta()
        self.client.force_login(self.vendedor)
        self.client.post(reverse("djangom_ventas:enviar", args=[v.pk]))
        ejecucion = Ejecucion.objects.get(accion="ventas.enviar")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.vendedor, Resultado.OK))
        r = self.client.post(reverse("djangom_ventas:enviar", args=[v.pk]), **FETCH)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "No se puede enviar: está enviada."))


class LecturaTests(Acciones):
    def setUp(self):
        hoy = timezone.localdate()
        self.borrador = self.venta([partida(self.tornillo, "1")])
        self.enviada = servicios.enviar(self.venta([partida(self.libro, "2")]), self.vendedor)
        self.pedido_ = self.pedido([partida(self.tornillo, "3")], usuario=self.otro)
        self.cancelada = servicios.cancelar(self.venta(), self.vendedor, "No")
        self.vieja = self.venta(fecha=hoy - timedelta(days=70), vigencia=hoy - timedelta(days=60))

    def por_vista(self, usuario, params):
        self.client.force_login(usuario)
        r = self.client.get(reverse("djangom_ventas:listado"), params, **FETCH)
        return [f["id"] for f in r.json()["resultados"]], r.json()["sumas"]

    def por_accion(self, usuario, datos):
        salida = acciones.ejecutar("ventas.listado", usuario, datos, via="mcp").salida
        sumas = [
            {"moneda": s["moneda"], "total": f"{D(s['total']):.2f}", "ventas": s["ventas"]} for s in salida["sumas"]
        ]
        return [f["id"] for f in salida["ventas"]], sumas

    def test_listado_da_lo_mismo_que_la_vista(self):
        mes = f"{self.vieja.fecha:%Y-%m}"
        casos = [
            (self.vendedor, {}, {}),
            (self.vendedor, {"estado": "cotizaciones"}, {"estado": "cotizaciones"}),
            (self.vendedor, {"estado": "cancelada"}, {"estado": "cancelada"}),
            (self.vendedor, {"vendedor": "yo"}, {"vendedor": "yo"}),
            (self.vendedor, {"q": self.pedido_.folio_pedido}, {"q": self.pedido_.folio_pedido}),
            (self.vendedor, {"cliente": str(self.cliente.pk)}, {"cliente": self.cliente.pk}),
            (self.vendedor, {"periodo": "mes", "mes": mes}, {"mes": mes}),
            (self.vendedor, {"periodo": "este_mes"}, {"atajo": "este_mes"}),
            (self.consulta, {"periodo": "rango", "desde": str(timezone.localdate())}, {"desde": timezone.localdate()}),
        ]
        for usuario, params, datos in casos:
            with self.subTest(usuario=usuario.username, params=params):
                self.assertEqual(self.por_accion(usuario, datos), self.por_vista(usuario, params))
        with ALCANCE:
            self.assertEqual(self.por_accion(self.otro, {}), self.por_vista(self.otro, {}))

    def test_listado_con_tope_y_filtros_invalidos(self):
        salida = acciones.ejecutar("ventas.listado", self.vendedor, {"limite": 2}).salida
        self.assertEqual((len(salida["ventas"]), salida["total"], salida["ocultas"]), (2, 5, 3))
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("ventas.listado", self.vendedor, {"estado": "perdida"})
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("ventas.listado", self.vendedor, {"mes": "2026-01", "anio": 2026})
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("ventas.listado", self.vendedor, {"limite": 500})

    def test_detalle_con_entregas_y_acciones(self):
        p = self.pedido_.partidas.get()
        servicios.registrar_entrega(self.pedido_, self.otro, {p.pk: D("1")})
        salida = acciones.ejecutar("ventas.detalle", self.vendedor, {"id": self.pedido_.pk}, via="mcp").salida
        self.assertEqual((salida["estado"], salida["total"]), (Estado.ENTREGA_PARCIAL, "348.00"))
        fila = salida["partidas"][0]
        self.assertEqual((D(fila["entregado"]), D(fila["pendiente"])), (1, 2))
        self.assertEqual(salida["entregas"][0]["partidas"], [{"partida": p.pk, "cantidad": "1.0000"}])
        self.assertEqual(salida["impuestos"], [{"texto": "IVA 16 %", "importe": "48.00", "resta": False}])
        self.assertTrue(salida["acciones"]["entregar"])
        self.assertFalse(acciones.ejecutar("ventas.detalle", self.consulta, {"id": self.pedido_.pk}).salida[
            "acciones"]["entregar"])  # fmt: skip
        with ALCANCE, self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("ventas.detalle", self.vendedor, {"id": self.pedido_.pk}, via="mcp")

    def test_vista_previa_no_guarda(self):
        antes = Venta.objects.count()
        datos = {"cliente": self.cliente.pk, "partidas": [{"producto": self.tornillo.pk, "cantidad": "2"}]}
        salida = acciones.ejecutar("ventas.vista_previa", self.vendedor, datos, via="mcp").salida
        self.assertEqual((salida["total"], salida["partidas"][0]["precio_unitario"]), ("232.00", "100.0000"))
        self.assertEqual(Venta.objects.count(), antes)
        datos = {"id": self.enviada.pk, "partidas": []}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya no es un borrador"):
            acciones.ejecutar("ventas.vista_previa", self.vendedor, datos)
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("ventas.vista_previa", self.consulta, {"cliente": self.cliente.pk})
