"""djangom.documentos y djangom.folios por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Ninguno de los dos tiene pantallas que escriban. folios deja ver sus series y fijar el último número (configuración,
solo quien administra); documentos no tiene acciones: sus piezas son internas de ventas y compras, cada una con su
motivo en SIN_ACCION.
"""

from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

from djangom import acciones, permisos
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.documentos import acciones as acciones_documentos
from djangom.documentos import servicios as servicios_documentos
from djangom.documentos import vistas as vistas_documentos
from djangom.folios import acciones as acciones_folios
from djangom.folios import servicios as servicios_folios
from djangom.folios.models import Consecutivo, Serie
from tests.paginas import recorrer

User = get_user_model()

CONTRATO = {
    "folios.fijar_ultimo": ("configuracion", "folios.administrar"),
    "folios.series": ("lee", "folios.ver"),
}
SERIES = {"pedidos": {"prefijo": "P", "formato": "{prefijo}{anio}-{numero}", "relleno": 3, "reinicio": "anual"}}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios_folios, acciones_folios.SIN_ACCION), [])
        self.assertEqual(paridad.huecos(servicios_documentos, acciones_documentos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas_documentos.__file__), servicios_documentos), [])

    def test_documentos_no_tiene_acciones(self):
        self.assertEqual([a.nombre for a in registro.todas() if a.nombre.startswith("documentos.")], [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("folios.")}
        self.assertEqual(propias, CONTRATO)


@override_settings(DJANGOM={"FOLIOS_SERIES": SERIES})
class FoliosTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(permisos.registro.restaurar, permisos.registro.copia())
        permisos.registrar_rol("lector", "Lector", {"folios": "ver"})
        permisos.registrar_rol("jefe", "Jefe", {"folios": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefe = User.objects.create_user("jefe", "jefe@ejemplo.test")
        permisos.asignar_rol(cls.jefe, "jefe")
        cls.lector = User.objects.create_user("lector", "lector@ejemplo.test")
        permisos.asignar_rol(cls.lector, "lector")

    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def test_fijar_ultimo_sube_y_nunca_baja(self):
        datos = {"serie": "pedidos", "numero": 120, "fecha": "2026-03-01"}
        hecho = self.correr("folios.fijar_ultimo", self.jefe, datos)
        self.assertEqual(hecho.salida, {"serie": "pedidos", "ultimo": 120, "solicitado": 120})
        self.assertEqual(Consecutivo.objects.get(serie__clave="pedidos", periodo="2026").ultimo, 120)
        hecho = self.correr("folios.fijar_ultimo", self.jefe, {**datos, "numero": 50})
        self.assertEqual(hecho.salida["ultimo"], 120)
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, "folios.ultimo_fijado")

    def test_reglas_y_permiso(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("folios.fijar_ultimo", self.lector, {"serie": "pedidos", "numero": 5})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("folios.fijar_ultimo", self.jefe, {"serie": "pedidos", "numero": -1})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no existe"):
            self.correr("folios.fijar_ultimo", self.jefe, {"serie": "fantasma", "numero": 5})
        self.assertFalse(Consecutivo.objects.exists())

    def test_series_con_su_ultimo_consecutivo(self):
        Serie.objects.create(clave="clientes", prefijo="C")
        servicios_folios.fijar_ultimo("clientes", 7)
        salida = self.correr("folios.series", self.lector, {}).salida
        self.assertEqual([s["clave"] for s in salida["series"]], ["clientes", "pedidos"])
        clientes, pedidos = salida["series"]
        self.assertEqual((clientes["creada"], clientes["consecutivos"]), (True, [{"periodo": "", "ultimo": 7}]))
        self.assertEqual((pedidos["creada"], pedidos["consecutivos"]), (False, []))
        self.assertEqual((salida["total"], salida["ocultas"]), (2, 0))
        recorrer(self, "folios.series", self.lector, {}, "series")
        una = self.correr("folios.series", self.lector, {"clave": "pedidos"}).salida
        self.assertEqual([s["clave"] for s in una["series"]], ["pedidos"])
        tope = self.correr("folios.series", self.lector, {"limite": 1}).salida
        self.assertEqual((len(tope["series"]), tope["total"], tope["ocultas"]), (1, 2, 1))
        with self.assertRaises(acciones.SinPermiso):
            self.correr("folios.series", User.objects.create_user("nadie", "n@ejemplo.test"), {})
