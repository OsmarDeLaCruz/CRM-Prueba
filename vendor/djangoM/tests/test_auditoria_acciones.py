"""djangom.auditoria por acciones: paridad fase 1, 2026-10-31.

auditoria.historial lee la bitácora de un registro que el usuario ve, con el filtro de periodo de las pantallas (mes
específico y rango, nunca una ventana fija) y por evento. Lo ajeno responde «no encontrado».
"""

from datetime import UTC, datetime

from django.test import SimpleTestCase, override_settings

from djangom import acciones, permisos
from djangom.acciones import paridad, registro
from djangom.auditoria import Registro, bitacora
from djangom.auditoria import acciones as acciones_auditoria
from tests.contactos_base import AJUSTES, Base, empresa

OBJETO = "djangom_contactos.contacto"
SOLO_MIOS = {**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True}


class ParidadTests(SimpleTestCase):
    def test_bitacora_cubierta_y_contrato(self):
        self.assertEqual(paridad.huecos(bitacora, acciones_auditoria.SIN_ACCION), [])
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("auditoria.")}
        self.assertEqual(propias, {"auditoria.historial": ("lee", "auditoria.ver")})


class HistorialTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        permisos.registrar_rol("vendedor", "Vendedor", {"contactos": "editar", "auditoria": "ver"})

    def setUp(self):
        permisos.sincronizar()
        self.contacto = self.crear(empresa(), usuario=self.vendedor, responsable=self.vendedor)
        Registro.objects.filter(object_id=str(self.contacto.pk)).update(fecha=datetime(2026, 9, 10, 18, tzinfo=UTC))
        self.contacto.nombre = "Otro nombre"
        bitacora.registrar(self.contacto, self.vendedor, "nota", {}, nota="Llamó")

    def correr(self, usuario, **datos):
        datos = {"objeto": OBJETO, "id": str(self.contacto.pk), **datos}
        return acciones.ejecutar("auditoria.historial", usuario, datos, via="mcp").salida

    def test_historial_con_periodo_y_evento(self):
        todo = self.correr(self.vendedor)
        self.assertEqual(todo["total"], 2)
        self.assertEqual(self.correr(self.vendedor, mes="2026-09")["total"], 1)
        rango = self.correr(self.vendedor, desde="2026-09-01", hasta="2026-09-30")
        self.assertEqual(rango["registros"][0]["evento"], "creado")
        self.assertEqual(self.correr(self.vendedor, evento="nota")["registros"][0]["nota"], "Llamó")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr(self.vendedor, mes="2026-09", desde="2026-09-01")

    def test_ajeno_sin_permiso_y_modelos_acotados(self):
        with override_settings(DJANGOM=SOLO_MIOS), self.assertRaises(acciones.NoEncontrado):
            self.correr(self.otro_vendedor)  # ve auditoría, pero el contacto no es suyo
        with self.assertRaises(acciones.SinPermiso):
            self.correr(self.consulta)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr(self.vendedor, objeto="no.existe")
        with override_settings(DJANGOM={**AJUSTES, "AUDITORIA_MODELOS": {"otra.cosa": "contactos"}}):
            with self.assertRaises(acciones.NoEncontrado):
                self.correr(self.vendedor)
        with override_settings(DJANGOM={**AJUSTES, "AUDITORIA_MODELOS": {OBJETO: "contactos"}}):
            self.assertEqual(self.correr(self.vendedor)["total"], 2)

    def test_alcance_de_agente(self):
        cerrado = {**AJUSTES, "ACCIONES_AGENTES": {"ver": ["contactos.*"], "mover": []}}
        with override_settings(DJANGOM=cerrado), self.assertRaises(acciones.FueraDeAlcance):
            self.correr(self.vendedor)
