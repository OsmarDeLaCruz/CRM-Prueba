"""djangom.gastos por acciones: paridad con la UI, contrato, alcance y bitácora de lo que hace un agente."""

import base64
import io
from pathlib import Path

from django.test import SimpleTestCase
from openpyxl import load_workbook

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.gastos import acciones as acciones_gastos
from djangom.gastos import servicios, vistas
from djangom.gastos.models import Estado, Gasto
from tests.gastos_base import FECHA, UUID, Base, D, pdf, xml

CONTRATO = {
    "gastos.aprobar": ("escribe", "gastos.administrar"),
    "gastos.cancelar": ("destructiva", "gastos.editar"),
    "gastos.categoria_crear": ("configuracion", "gastos.administrar"),
    "gastos.categoria_editar": ("configuracion", "gastos.administrar"),
    "gastos.categorias": ("lee", "gastos.ver"),
    "gastos.comprobante_adjuntar": ("escribe", "gastos.editar"),
    "gastos.comprobante_quitar": ("destructiva", "gastos.editar"),
    "gastos.corregir": ("escribe", "gastos.editar"),
    "gastos.crear": ("escribe", "gastos.editar"),
    "gastos.detalle": ("lee", "gastos.ver"),
    "gastos.editar": ("escribe", "gastos.editar"),
    "gastos.enviar": ("escribe", "gastos.editar"),
    "gastos.exportar": ("lee", "gastos.ver"),
    "gastos.exportar_reporte": ("lee", "gastos.ver"),
    "gastos.listado": ("lee", "gastos.ver"),
    "gastos.personas": ("lee", "gastos.ver"),
    "gastos.rechazar": ("escribe", "gastos.administrar"),
    "gastos.reembolsar": ("dinero", "gastos.administrar"),
    "gastos.reporte": ("lee", "gastos.ver"),
    "gastos.revertir_reembolso": ("dinero", "gastos.administrar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_gastos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso_base) for a in registro.todas() if a.nombre.startswith("gastos.")}
        self.assertEqual(propias, CONTRATO)


def en_base64(contenido: bytes) -> str:
    return base64.b64encode(contenido).decode()


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def alta(self, usuario=None, **datos):
        entrada = {"categoria": self.papeleria.pk, "concepto": "Taxi", "fecha": "2026-10-05", "importe": "116.00", **datos}
        return self.correr("gastos.crear", usuario or self.ana, entrada)

    def test_flujo_entero_como_agente(self):
        hecho = self.alta()
        self.bitacora(hecho, "gastos.creado")
        pk = hecho.valor.pk
        self.bitacora(self.correr("gastos.editar", self.ana, {"id": pk, "importe": "232.00"}), "gastos.editado")
        adjunto = self.correr("gastos.comprobante_adjuntar", self.ana, {
            "id": pk, "archivo": {"nombre": "t.pdf", "contenido": en_base64(b"%PDF-1.4 ticket")},
        })  # fmt: skip
        self.bitacora(adjunto, "gastos.comprobante_adjuntado")
        self.bitacora(self.correr("gastos.enviar", self.ana, {"id": pk}), "gastos.enviado")
        self.bitacora(self.correr("gastos.rechazar", self.jefa, {"id": pk, "motivo": "Falta firma"}), "gastos.rechazado")
        self.bitacora(self.correr("gastos.corregir", self.ana, {"id": pk}), "gastos.corregido")
        quitar = self.correr("gastos.comprobante_quitar", self.ana, {"id": pk, "comprobante": adjunto.valor.pk})
        self.bitacora(quitar, "gastos.comprobante_quitado")
        self.correr("gastos.enviar", self.ana, {"id": pk})
        self.bitacora(self.correr("gastos.aprobar", self.jefa, {"id": pk}), "gastos.aprobado")
        hecho = self.correr("gastos.reembolsar", self.jefa, {"id": pk, "referencia": "SPEI 9", "forma_pago": "03"})
        self.bitacora(hecho, "gastos.reembolsado")
        g = Gasto.objects.get(pk=pk)
        self.assertEqual((g.estado, g.total, g.reembolso_referencia), (Estado.REEMBOLSADO, D("232.00"), "SPEI 9"))

    def test_cancelar(self):
        pk = self.alta().valor.pk
        self.bitacora(self.correr("gastos.cancelar", self.ana, {"id": pk, "motivo": "Error"}), "gastos.cancelado")

    def test_categorias(self):
        hecho = self.correr("gastos.categoria_crear", self.jefa, {"nombre": "Comidas", "tope": "500.00"})
        self.bitacora(hecho, "gastos.categoria_creada")
        pk = hecho.valor.pk
        self.bitacora(self.correr("gastos.categoria_editar", self.jefa, {"id": pk, "tope": None}), "gastos.categoria_editada")
        hecho.valor.refresh_from_db()
        self.assertIsNone(hecho.valor.tope)
        nombres = [f["nombre"] for f in self.correr("gastos.categorias", self.ana, {}).valor["filas"]]
        self.assertIn("Comidas", nombres)

    def test_xml_marca_contaminado_y_el_malicioso_se_rechaza(self):
        hecho = self.alta(concepto="x", xml={"nombre": "f.xml", "contenido": en_base64(xml())})
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)
        self.assertEqual(hecho.valor.uuid, UUID)
        self.assertFalse(Ejecucion.objects.get(pk=self.alta(self.beto).ejecucion).contaminado)
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.alta(xml={"nombre": "m.xml", "contenido": en_base64(xml("malicioso_xxe.xml"))})
        self.assertEqual(caso.exception.errores[0]["campo"], "xml")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.alta(xml={"nombre": "m.xml", "contenido": "no es base64!"})

    def test_uuid_repetido_es_regla_de_negocio(self):
        self.alta(uuid=UUID)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.alta(self.beto, uuid=UUID)

    def test_comprobante_rechazado_deshace_el_alta(self):
        ejecutable = {"nombre": "virus.exe", "contenido": en_base64(b"MZ\x90\x00")}
        with self.assertRaises(acciones.ErrorDeAccion):
            self.alta(comprobante=ejecutable)
        self.assertEqual(Gasto.objects.count(), 0)

    def test_autoaprobacion_es_regla_de_negocio(self):
        pk = self.alta(self.jefa).valor.pk
        self.correr("gastos.enviar", self.jefa, {"id": pk})
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("gastos.aprobar", self.jefa, {"id": pk})

    def test_capturar_por_otro(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.alta(hecho_por=self.beto.pk)
        self.assertEqual(self.alta(self.jefa, hecho_por=self.beto.pk).valor.hecho_por, self.beto)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.alta(self.jefa, hecho_por=999999)

    def test_lo_que_no_alcanza_el_rol(self):
        pk = self.enviado().pk
        with self.assertRaises(acciones.SinPermiso):
            self.alta(self.lectora)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.aprobar", self.ana, {"id": pk})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.rechazar", self.ana, {"id": pk, "motivo": "x"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.reembolsar", self.ana, {"id": pk, "referencia": "x"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.categoria_crear", self.ana, {"nombre": "x"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.listado", self.sin_rol, {})

    def test_lo_ajeno_no_se_encuentra(self):
        pk = self.gasto().pk
        for nombre, datos in (
            ("gastos.detalle", {"id": pk}),
            ("gastos.editar", {"id": pk, "concepto": "x"}),
            ("gastos.enviar", {"id": pk}),
            ("gastos.cancelar", {"id": pk, "motivo": "x"}),
            ("gastos.comprobante_quitar", {"id": pk, "comprobante": 1}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.beto, datos)

    def test_comprobante_de_otro_gasto_no_se_encuentra(self):
        mio, otro = self.gasto(), self.gasto()
        adjunto = servicios.adjuntar_comprobante(otro, self.ana, pdf())
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("gastos.comprobante_quitar", self.ana, {"id": mio.pk, "comprobante": adjunto.pk})


class LecturaTests(Base):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp").valor

    def test_listado_con_alcance_y_filtros(self):
        mio, ajeno = self.gasto(), self.gasto(self.beto, concepto="Comida")
        self.assertEqual([f["id"] for f in self.correr("gastos.listado", self.ana)["filas"]], [mio.pk])
        todos = self.correr("gastos.listado", self.jefa)
        self.assertEqual({f["id"] for f in todos["filas"]}, {mio.pk, ajeno.pk})
        self.assertEqual([f["id"] for f in self.correr("gastos.listado", self.jefa, {"q": "comida"})["filas"]], [ajeno.pk])
        rango = {"desde": "2026-10-01", "hasta": "2026-10-31", "persona": self.beto.pk}
        self.assertEqual([f["id"] for f in self.correr("gastos.listado", self.jefa, rango)["filas"]], [ajeno.pk])
        self.assertEqual(self.correr("gastos.listado", self.jefa, {"mes": "2020-01"})["filas"], [])

    def test_detalle_con_cfdi_marca_contaminado(self):
        g = servicios.crear(self.ana, {"categoria": self.papeleria}, xml=xml())
        hecho = acciones.ejecutar("gastos.detalle", self.ana, {"id": g.pk}, via="mcp")
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)
        salida = hecho.valor
        self.assertEqual(salida["cfdi"]["emisor"]["rfc"], "PRV020202CD3")
        self.assertEqual(salida["comprobantes"][0]["url"], f"/gastos/{g.pk}/comprobantes/{salida['comprobantes'][0]['id']}/")
        self.assertTrue(salida["historial"])

    def test_listado_con_cfdi_marca_contaminado(self):
        servicios.crear(self.ana, {"categoria": self.papeleria}, xml=xml())
        hecho = acciones.ejecutar("gastos.listado", self.ana, {}, via="mcp")
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_reporte_y_excel(self):
        self.aprobado(fecha=FECHA)
        salida = self.correr("gastos.reporte", self.jefa, {"mes": "2026-10", "agrupar": "persona"})
        self.assertEqual((salida["suma"], salida["total"]), (D("116.00"), 1))
        self.assertEqual(self.correr("gastos.reporte", self.beto, {"mes": "2026-10"})["filas"], [])
        archivo = self.correr("gastos.exportar", self.jefa, {"mes": "2026-10"})
        libro = load_workbook(io.BytesIO(base64.b64decode(archivo["contenido"])))
        self.assertIn("Taxi", [c.value for fila in libro.active.iter_rows() for c in fila])
        archivo = self.correr("gastos.exportar_reporte", self.jefa, {"mes": "2026-10", "agrupar": "persona"})
        libro = load_workbook(io.BytesIO(base64.b64decode(archivo["contenido"])))
        self.assertIn("Ana Uno", [c.value for fila in libro.active.iter_rows() for c in fila])

    def test_personas(self):
        self.gasto()
        self.gasto(self.beto)
        self.assertEqual([p["id"] for p in self.correr("gastos.personas", self.ana)["filas"]], [self.ana.pk])
        self.assertEqual(self.correr("gastos.personas", self.jefa)["total"], 2)
