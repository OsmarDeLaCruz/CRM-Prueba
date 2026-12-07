"""djangom.comisiones por acciones: paridad con la UI, contrato, alcance y bitácora de lo que hace un agente."""

import base64
import io
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase
from openpyxl import load_workbook

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.comisiones import acciones as acciones_comisiones
from djangom.comisiones import servicios, vistas
from djangom.comisiones.models import Comision, ReglaComision
from tests.comisiones_base import ENERO, Base, D

CONTRATO = {
    "comisiones.ajustar": ("dinero", "comisiones.administrar"),
    "comisiones.calcular": ("escribe", "comisiones.administrar"),
    "comisiones.cerrar_periodo": ("escribe", "comisiones.administrar"),
    "comisiones.desmarcar_pagadas": ("destructiva", "comisiones.administrar"),
    "comisiones.detalle": ("lee", "comisiones.ver"),
    "comisiones.exportar": ("lee", "comisiones.ver"),
    "comisiones.fuentes": ("lee", "comisiones.administrar"),
    "comisiones.listado": ("lee", "comisiones.ver"),
    "comisiones.marcar_pagadas": ("dinero", "comisiones.administrar"),
    "comisiones.periodos": ("lee", "comisiones.ver"),
    "comisiones.personas": ("lee", "comisiones.administrar"),
    "comisiones.reabrir_periodo": ("destructiva", "comisiones.administrar"),
    "comisiones.revertir_pago": ("dinero", "comisiones.administrar"),
    "comisiones.regla_crear": ("configuracion", "comisiones.administrar"),
    "comisiones.regla_detalle": ("lee", "comisiones.administrar"),
    "comisiones.regla_editar": ("configuracion", "comisiones.administrar"),
    "comisiones.regla_eliminar": ("destructiva", "comisiones.administrar"),
    "comisiones.reglas": ("lee", "comisiones.administrar"),
    "comisiones.reporte": ("lee", "comisiones.ver"),
    "comisiones.revertir_ajuste": ("destructiva", "comisiones.administrar"),
}
ENERO_TXT = {"mes": "2025-01"}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_comisiones.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {
            a.nombre: (a.efecto.value, a.permiso_base) for a in registro.todas() if a.nombre.startswith("comisiones.")
        }
        self.assertEqual(propias, CONTRATO)


class AccionesBase(Base):
    def dejar_calculado(self, cerrar=False):
        self.regla()
        self.base("a")
        self.base("b", persona=self.beto)
        self.correr("comisiones.calcular", self.jefa, ENERO_TXT)
        if cerrar:
            self.correr("comisiones.cerrar_periodo", self.jefa, ENERO_TXT)

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)


class EscrituraTests(AccionesBase):
    def test_ciclo_entero_por_agente(self):
        regla = self.correr("comisiones.regla_crear", self.jefa, {
            "nombre": "General", "porcentaje": "10", "vigente_desde": "2020-01-01",
        })  # fmt: skip
        self.bitacora(regla, "comisiones.regla_creada")
        self.base("a")
        hecho = self.correr("comisiones.calcular", self.jefa, ENERO_TXT)
        self.assertEqual(hecho.valor["creadas"], 1)
        self.bitacora(hecho, "comisiones.calculadas")
        ajuste = self.correr("comisiones.ajustar", self.jefa, {
            **ENERO_TXT, "comisionista": self.ana.pk, "monto": "-5", "motivo": "Se le descontó",
        })  # fmt: skip
        self.bitacora(ajuste, "comisiones.ajustada")
        revertido = self.correr("comisiones.revertir_ajuste", self.jefa, {"id": ajuste.valor["id"], "motivo": "Error"})
        self.bitacora(revertido, "comisiones.ajuste_revertido")
        cierre = self.correr("comisiones.cerrar_periodo", self.jefa, ENERO_TXT)
        self.assertEqual(cierre.valor["estado"], "cerrado")
        self.bitacora(cierre, "comisiones.periodo_cerrado")
        c = Comision.objects.get(clave="a")
        pagada = self.correr("comisiones.marcar_pagadas", self.jefa, {"ids": [c.pk], "referencia": "PAG-1"})
        self.assertEqual(pagada.valor["marcadas"], 1)
        self.bitacora(pagada, "comisiones.pagadas")
        revertida = self.correr("comisiones.revertir_pago", self.jefa, {"id": c.pk, "motivo": "Se pagó mal"})
        self.assertEqual(revertida.valor["revertidas"], 1)
        self.bitacora(revertida, "comisiones.pago_revertido")
        Comision.objects.filter(pk=c.pk).update(pagada_el=ENERO, referencia_pago="Nómina")
        quitada = self.correr("comisiones.desmarcar_pagadas", self.jefa, {"ids": [c.pk], "motivo": "Se marcó mal"})
        self.bitacora(quitada, "comisiones.pago_desmarcado")
        reabierto = self.correr("comisiones.reabrir_periodo", self.jefa, {**ENERO_TXT, "motivo": "Revisión"})
        self.assertEqual(reabierto.valor["estado"], "abierto")
        self.bitacora(reabierto, "comisiones.periodo_reabierto")

    def test_regla_editar_parcial_y_eliminar(self):
        regla = self.regla("10")
        hecho = self.correr("comisiones.regla_editar", self.jefa, {"id": regla.pk, "porcentaje": "15"})
        self.assertEqual(hecho.valor["porcentaje"], D("15"))
        self.assertEqual(hecho.valor["nombre"], "General")
        self.bitacora(hecho, "comisiones.regla_editada")
        eliminada = self.correr("comisiones.regla_eliminar", self.jefa, {"id": regla.pk})
        self.bitacora(eliminada, "comisiones.regla_eliminada")
        self.assertFalse(ReglaComision.objects.exists())

    def test_regla_con_persona_inexistente_se_rechaza(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("comisiones.regla_crear", self.jefa, {
                "nombre": "X", "porcentaje": "1", "vigente_desde": "2020-01-01", "comisionista": 999999,
            })  # fmt: skip

    def test_regla_de_negocio_sale_como_rechazo(self):
        self.correr("comisiones.cerrar_periodo", self.jefa, ENERO_TXT)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("comisiones.calcular", self.jefa, ENERO_TXT)

    def test_mes_invalido(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("comisiones.calcular", self.jefa, {"mes": "2025-13"})

    def test_quien_solo_ve_no_escribe(self):
        self.dejar_calculado()
        escrituras = [
            ("comisiones.calcular", ENERO_TXT),
            ("comisiones.cerrar_periodo", ENERO_TXT),
            ("comisiones.reabrir_periodo", {**ENERO_TXT, "motivo": "x"}),
            ("comisiones.ajustar", {**ENERO_TXT, "comisionista": self.ana.pk, "monto": "5", "motivo": "x"}),
            ("comisiones.regla_crear", {"nombre": "X", "porcentaje": "1", "vigente_desde": "2020-01-01"}),
            ("comisiones.marcar_pagadas", {"ids": [Comision.objects.get(clave="a").pk], "referencia": "P"}),
            ("comisiones.desmarcar_pagadas", {"ids": [Comision.objects.get(clave="a").pk], "motivo": "x"}),
            ("comisiones.reglas", {}),
            ("comisiones.personas", {}),
            ("comisiones.fuentes", {}),
        ]
        for nombre, datos in escrituras:
            with self.subTest(nombre), self.assertRaises(acciones.SinPermiso):
                self.correr(nombre, self.ana, datos)

    def test_sin_rol_no_lee(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("comisiones.listado", self.sin_rol, ENERO_TXT)


class LecturaTests(AccionesBase):
    def test_listado_y_reporte_de_quien_administra(self):
        self.dejar_calculado()
        hecho = self.correr("comisiones.listado", self.jefa, ENERO_TXT)
        self.assertEqual((hecho.valor["total"], hecho.valor["totales"]["neto"]), (2, D("200.00")))
        reporte = self.correr("comisiones.reporte", self.jefa, ENERO_TXT).valor
        self.assertEqual({g["texto"]: g["neto"] for g in reporte["grupos"]}, {"Ana Dos": D("100.00"), "Beto Tres": D("100.00")})
        por_mes = self.correr("comisiones.reporte", self.jefa, {**ENERO_TXT, "agrupar": "mes"}).valor
        self.assertEqual([(g["clave"], g["texto"]) for g in por_mes["grupos"]], [(ENERO, "enero 2025")])

    def test_por_rango_y_filtros(self):
        self.dejar_calculado()
        self.base("marzo", fecha=date(2025, 3, 1))
        self.correr("comisiones.calcular", self.jefa, {"mes": "2025-03"})
        rango = {"desde": "2025-01-10", "hasta": "2025-03-31"}
        self.assertEqual(self.correr("comisiones.listado", self.jefa, rango).valor["total"], 3)
        solo_feb = {"desde": "2025-02-01", "hasta": "2025-02-28"}
        self.assertEqual(self.correr("comisiones.listado", self.jefa, solo_feb).valor["total"], 0)
        por_persona = {**rango, "comisionista": self.beto.pk}
        self.assertEqual(self.correr("comisiones.listado", self.jefa, por_persona).valor["total"], 1)
        self.assertEqual(self.correr("comisiones.listado", self.jefa, {**rango, "q": "marzo"}).valor["total"], 1)
        self.assertEqual(self.correr("comisiones.listado", self.jefa, {**rango, "pagada": "si"}).valor["total"], 0)
        self.assertEqual(self.correr("comisiones.listado", self.jefa, {**rango, "tipo": "ajuste"}).valor["total"], 0)
        self.assertEqual(self.correr("comisiones.listado", self.jefa, {**rango, "fuente": "prueba"}).valor["total"], 3)

    def test_el_comisionista_ve_solo_las_suyas(self):
        self.dejar_calculado()
        filas = self.correr("comisiones.listado", self.ana, ENERO_TXT).valor
        self.assertEqual(filas["total"], 1)
        self.assertEqual(filas["comisiones"][0]["comisionista"]["id"], self.ana.pk)
        self.assertEqual(filas["totales"]["neto"], D("100.00"))
        reporte = self.correr("comisiones.reporte", self.ana, ENERO_TXT).valor
        self.assertEqual([g["clave"] for g in reporte["grupos"]], [self.ana.pk])
        # Pedir a otra persona no abre nada.
        ajena = self.correr("comisiones.listado", self.ana, {**ENERO_TXT, "comisionista": self.beto.pk}).valor
        self.assertEqual(ajena["total"], 0)

    def test_lo_ajeno_da_no_encontrado(self):
        self.dejar_calculado()
        ajena = Comision.objects.get(clave="b")
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("comisiones.detalle", self.ana, {"id": ajena.pk})
        propia = self.correr("comisiones.detalle", self.ana, {"id": Comision.objects.get(clave="a").pk}).valor
        self.assertEqual(propia["monto"], D("100.00"))
        self.assertTrue(propia["bitacora"])

    def test_marcar_con_un_id_que_no_existe_no_marca_ninguno(self):
        self.dejar_calculado(cerrar=True)
        c = Comision.objects.get(clave="a")
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("comisiones.marcar_pagadas", self.jefa, {"ids": [c.pk, 999999], "referencia": "P"})
        c.refresh_from_db()
        self.assertIsNone(c.pagada_el)

    def test_exportar_lo_que_le_toca(self):
        self.dejar_calculado()
        hecho = self.correr("comisiones.exportar", self.ana, ENERO_TXT).valor
        libro = load_workbook(io.BytesIO(base64.b64decode(hecho["contenido"])))
        texto = " ".join(str(c.value) for fila in libro.active.iter_rows() for c in fila if c.value is not None)
        self.assertIn("Ana Dos", texto)
        self.assertNotIn("Beto Tres", texto)

    def test_periodos_reglas_fuentes_y_personas(self):
        self.dejar_calculado(cerrar=True)
        periodos = self.correr("comisiones.periodos", self.ana).valor
        self.assertEqual([(p["mes"], p["estado"], p["total"]) for p in periodos["periodos"]],
                         [("2025-01", "cerrado", D("200.00"))])  # fmt: skip
        reglas = self.correr("comisiones.reglas", self.jefa).valor["reglas"]
        self.assertEqual(self.correr("comisiones.regla_detalle", self.jefa, {"id": reglas[0]["id"]}).valor["nombre"], "General")
        nombres = [f["nombre"] for f in self.correr("comisiones.fuentes", self.jefa).valor["fuentes"]]
        self.assertIn("prueba", nombres)
        personas = {p["id"] for p in self.correr("comisiones.personas", self.jefa).valor["personas"]}
        self.assertLessEqual({self.ana.pk, self.beto.pk, self.jefa.pk}, personas)
        self.assertNotIn(self.sin_rol.pk, personas)
