"""djangom.hoja por acciones: paridad fase 1, 2026-10-31.

Cada hoja declarada con `modulo` gana hoja.<clave>.filas, .opciones, .editar_celda, .previa_varios y .editar_varios
(HojaCuentas → «cuentas»), con el permiso del módulo, el alcance por fila, la regla por fila y por campo, el mismo
conflicto que la pantalla y el masivo todo o nada. La vista de la hoja escribe por el ejecutor.
"""

from decimal import Decimal

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Resultado
from djangom.hoja import Hoja, operaciones
from djangom.hoja import acciones as acciones_hoja
from djangom.hoja.hoja import DECLARADAS
from tests.app_prueba.models import Cuenta, Estado
from tests.hoja_urls import HojaCuentas, HojaLibre
from tests.test_hoja import AJAX, Base, ajustes

CONTRATO = {
    "hoja.cuentas.editar_celda": ("escribe", "cuentas.editar"),
    "hoja.cuentas.editar_varios": ("escribe", "cuentas.editar"),
    "hoja.cuentas.filas": ("lee", "cuentas.ver"),
    "hoja.cuentas.opciones": ("lee", "cuentas.ver"),
    "hoja.cuentas.previa_varios": ("lee", "cuentas.editar"),
}
CERRADO = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["contactos.*"]}}


class ParidadTests(SimpleTestCase):
    def test_operaciones_cubiertas(self):
        self.assertEqual(paridad.huecos(operaciones, acciones_hoja.SIN_ACCION), [])

    def test_contrato(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("hoja.")}
        self.assertEqual(propias, CONTRATO)

    def test_sin_modulo_no_hay_acciones_y_lo_local_no_se_anota(self):
        self.assertIsNone(DECLARADAS.nombre(HojaLibre, "filas"))

        class Local(HojaCuentas):
            pass

        self.assertIsNone(DECLARADAS.nombre(Local, "filas"))
        self.assertEqual(DECLARADAS.nombre(HojaCuentas, "filas"), "hoja.cuentas.filas")
        self.assertTrue(issubclass(HojaCuentas, Hoja))


@ajustes
class AccionesTests(Base):
    def correr(self, verbo, usuario, datos, **kw):
        return acciones.ejecutar(f"hoja.cuentas.{verbo}", usuario, datos, via="mcp", **kw)

    def test_filas_con_filtros_y_periodo(self):
        salida = self.correr("filas", self.ana, {"filtros": {"estado": "abierta"}, "mes": "2026-10"}).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Cedro"])
        self.assertEqual(salida["periodo"]["desde"], "2026-10-01")
        todas = self.correr("filas", self.ana, {}).salida
        self.assertEqual(todas["total"], 3)  # la del sur no se ve
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("filas", self.ana, {"filtros": {"nada": "x"}})

    def test_editar_celda_y_conflicto(self):
        hecho = self.correr("editar_celda", self.ana, {"id": str(self.c1.pk), "campo": "saldo", "valor": "150"})
        self.assertEqual(hecho.salida["valor"], "150.00")
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).resultado, Resultado.OK)
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.correr("editar_celda", self.ana,
                        {"id": str(self.c1.pk), "campo": "saldo", "valor": "9", "original": "100.00"})  # fmt: skip
        self.assertIsInstance(error.exception.__cause__, operaciones.Conflicto)
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("150.00"))

    def test_ajeno_sin_permiso_alcance_y_simular(self):
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("editar_celda", self.ana, {"id": str(self.ajena.pk), "campo": "nombre", "valor": "x"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("editar_celda", self.lector, {"id": str(self.c1.pk), "campo": "nombre", "valor": "x"})
        with self.assertRaises(acciones.SinPermiso):  # regla por fila: saldo de una cancelada
            self.correr("editar_celda", self.ana, {"id": str(self.c2.pk), "campo": "saldo", "valor": "1"})
        with override_settings(DJANGOM=CERRADO), self.assertRaises(acciones.FueraDeAlcance):
            self.correr("editar_celda", self.ana, {"id": str(self.c1.pk), "campo": "nombre", "valor": "x"})
        hecho = self.correr("editar_celda", self.ana, {"id": str(self.c1.pk), "campo": "nombre", "valor": "Zeta"},
                            simular=True)  # fmt: skip
        self.assertTrue(hecho.simulada)
        self.assertEqual(Cuenta.objects.get(pk=self.c1.pk).nombre, "Ánfora")

    def test_masivo_previa_y_todo_o_nada(self):
        ids = [str(self.c1.pk), str(self.c3.pk), str(self.ajena.pk)]
        previa = self.correr("previa_varios", self.ana, {"campo": "estado", "valor": "en_proceso", "ids": ids}).salida
        self.assertEqual((previa["cambiarian"], previa["no_encontradas"]), (2, 1))
        self.assertEqual(Cuenta.objects.filter(estado=Estado.EN_PROCESO).count(), 0)
        hecho = self.correr("editar_varios", self.ana, {"campo": "estado", "valor": "en_proceso", "ids": ids})
        self.assertEqual(len(hecho.salida["cambiadas"]), 2)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("editar_varios", self.ana, {"campo": "cantidad", "valor": "-1", "ids": ids})

    def test_la_vista_escribe_por_el_ejecutor(self):
        r = self.client.post(reverse("hoja_cuenta:celda", args=[self.c1.pk, "nombre"]), {"valor": "Ancla"}, **AJAX)
        self.assertEqual(r.status_code, 200)
        ejecucion = Ejecucion.objects.get(accion="hoja.cuentas.editar_celda")
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("web", Resultado.OK))
