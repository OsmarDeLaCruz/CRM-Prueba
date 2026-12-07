"""djangom.tablero por acciones: paridad fase 1, 2026-10-31.

Cada tablero con permiso gana tablero.<clave>.ver y tablero.<clave>.mover (TableroEncargos → «encargos»), con el
permiso del tablero, el alcance por fila, el bloqueo de la tarjeta, el «ya se movió» (409 en la pantalla),
`puede_mover` y el formulario de una columna que `pide`. La vista de mover pasa por el ejecutor.
"""

from django.test import SimpleTestCase, override_settings

from djangom import acciones
from djangom.acciones import registro
from djangom.acciones.models import Ejecucion, Resultado
from djangom.embudo.tablero import TableroEmbudo
from djangom.tablero import movimiento
from djangom.tablero.nucleo import DECLARADAS
from tests.app_prueba.models import Encargo
from tests.tablero_urls import TableroPorTitulo
from tests.test_tablero import Base

CONTRATO = {
    "tablero.archivo.mover": ("escribe", "encargos.editar"),
    "tablero.archivo.ver": ("lee", "encargos.ver"),
    "tablero.del_grupo.mover": ("escribe", "encargos.editar"),
    "tablero.del_grupo.ver": ("lee", "encargos.ver"),
    "tablero.encargos.mover": ("escribe", "encargos.editar"),
    "tablero.encargos.ver": ("lee", "encargos.ver"),
}
CERRADO = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["contactos.*"]}}


class ContratoTests(SimpleTestCase):
    def test_contrato(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("tablero.")}
        self.assertEqual(propias, CONTRATO)

    def test_sin_permiso_o_con_accion_propia_no_hay_acciones(self):
        self.assertIsNone(DECLARADAS.nombre(TableroPorTitulo, "mover"))
        self.assertIsNone(DECLARADAS.nombre(TableroEmbudo, "mover"))


class AccionesTests(Base):
    def correr(self, nombre, usuario, datos, **kw):
        return acciones.ejecutar(f"tablero.encargos.{nombre}", usuario, datos, via="mcp", **kw)

    def test_ver_y_mover(self):
        uno = self.encargo("Uno")
        self.encargo("Ajeno", responsable=self.beto)
        vista = self.correr("ver", self.ana, {}).salida
        self.assertEqual(vista["columnas"][0]["total"], 1)
        hecho = self.correr("mover", self.ana, {"id": str(uno.pk), "columna": "en_curso", "desde": "nuevo"})
        self.assertEqual((hecho.salida["columna"], hecho.salida["movido"]), ("en_curso", True))
        uno.refresh_from_db()
        self.assertEqual(uno.etapa, "en_curso")

    def test_ya_se_movio_negado_y_ajeno(self):
        uno = self.encargo("Uno", "revision")
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.correr("mover", self.ana, {"id": str(uno.pk), "columna": "listo", "desde": "nuevo"})
        self.assertIsInstance(error.exception.__cause__, movimiento.YaSeMovio)
        fijo = self.encargo("Fijo")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("mover", self.ana, {"id": str(fijo.pk), "columna": "en_curso"})
        ajeno = self.encargo("Ajeno", responsable=self.beto)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("mover", self.ana, {"id": str(ajeno.pk), "columna": "en_curso"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("mover", self.lalo, {"id": str(uno.pk), "columna": "listo"})
        with override_settings(DJANGOM=CERRADO), self.assertRaises(acciones.FueraDeAlcance):
            self.correr("mover", self.ana, {"id": str(uno.pk), "columna": "listo"})

    def test_simular_no_escribe_y_pide_datos(self):
        uno = self.encargo("Uno")
        hecho = self.correr("mover", self.ana, {"id": str(uno.pk), "columna": "en_curso"}, simular=True)
        self.assertTrue(hecho.simulada)
        self.assertEqual(Encargo.objects.get(pk=uno.pk).etapa, "nuevo")
        archivo = "tablero.archivo.mover"
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar(archivo, self.ana, {"id": str(uno.pk), "columna": "archivado"}, via="mcp")
        acciones.ejecutar(archivo, self.ana, {"id": str(uno.pk), "columna": "archivado", "datos": {"motivo": "viejo"}})
        self.assertEqual(Encargo.objects.get(pk=uno.pk).etapa, "archivado")

    def test_la_vista_pasa_por_el_ejecutor(self):
        uno = self.encargo("Uno")
        self.client.force_login(self.ana)
        self.assertEqual(self.mover(uno, "en_curso").status_code, 302)
        ejecucion = Ejecucion.objects.get(accion="tablero.encargos.mover")
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("web", Resultado.OK))
