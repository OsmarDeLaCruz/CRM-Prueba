"""djangom.canal_web por acciones: paridad, contrato, alcance entre bandejas y correo marcado como contaminado."""

from django.test import SimpleTestCase, override_settings

from djangom import acciones, contexto
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.bandeja import canales
from djangom.bandeja.models import Bandeja, IdentidadDeCanal
from djangom.canal_web import acciones as acciones_canal
from djangom.canal_web import servicios
from djangom.canal_web.canal import CanalWeb
from djangom.canal_web.models import VisitanteWeb
from tests.bandeja_base import AJUSTES, Base

CONTRATO = {
    "canal_web.configuracion": ("lee", "bandeja.ver"),
    "canal_web.configurar": ("configuracion", "bandeja.administrar"),
    "canal_web.revocar": ("escribe", "bandeja.editar"),
    "canal_web.visitante": ("lee", "bandeja.ver"),
    "canal_web.visitantes": ("lee", "bandeja.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_canal.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_web.")}
        self.assertEqual(propias, CONTRATO)


@override_settings(ROOT_URLCONF="tests.canal_web_urls", DJANGOM={**AJUSTES, "CANAL_WEB_URL_BASE": "https://crm.example/"})
class AccionesTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        canales.registrar(CanalWeb)
        cls.sitio = Bandeja.objects.create(nombre="Sitio", canal="web")
        cls.sitio.agentes.add(cls.ana, cls.lector)
        cls.ajeno = Bandeja.objects.create(nombre="Ajeno", canal="web")
        cls.ajeno.agentes.add(cls.beto)
        cls.visitante = cls.nuevo_visitante(cls.sitio, "v1")
        cls.visitante_ajeno = cls.nuevo_visitante(cls.ajeno, "v2")

    @staticmethod
    def nuevo_visitante(bandeja, id_externo):
        identidad = IdentidadDeCanal.objects.create(bandeja=bandeja, id_externo=id_externo)
        return VisitanteWeb.objects.create(identidad=identidad, correo_declarado="yo@ejemplo.com", origen="https://a.example")

    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertTrue(Evento.objects.filter(nombre=evento).exists())

    def test_alta_de_la_bandeja_y_configurar(self):
        pk = self.correr("bandeja.crear_bandeja", self.jefe, {"nombre": "Nueva", "canal": "web"}).salida["id"]
        hecho = self.correr("canal_web.configurar", self.jefe, {"id": pk, "origenes": ["https://Www.Ejemplo.com:443"]})
        self.bitacora(hecho, "canal_web.configurado")
        self.assertEqual(hecho.salida["origenes"], ["https://www.ejemplo.com"])
        self.assertFalse(hecho.salida["opciones"]["adjuntos"])
        clave = Bandeja.objects.get(pk=pk).clave
        self.assertIn(f'data-api="https://crm.example/canal-web/{clave}/"', hecho.salida["fragmento"])
        self.assertIn('src="https://crm.example/static/djangom/canal_web/widget.js"', hecho.salida["fragmento"])

    def test_configurar_solo_cambia_lo_que_viene(self):
        self.correr("canal_web.configurar", self.jefe, {"id": self.sitio.pk, "origenes": ["https://a.example"]})
        salida = self.correr("canal_web.configurar", self.jefe, {"id": self.sitio.pk, "adjuntos": True}).salida
        self.assertEqual(salida["origenes"], ["https://a.example"])
        self.assertTrue(salida["opciones"]["adjuntos"])

    def test_comodin_es_regla_de_negocio(self):
        for malo in ("*", "https://*.ejemplo.com", "http://ejemplo.com"):
            with self.subTest(malo=malo), self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("canal_web.configurar", self.jefe, {"id": self.sitio.pk, "origenes": [malo]})

    def test_bandeja_de_otro_canal(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_web.configurar", self.jefe, {"id": self.bandeja.pk, "origenes": ["https://a.example"]})
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_web.configuracion", self.jefe, {"id": self.bandeja.pk})

    def test_permisos(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_web.configurar", self.ana, {"id": self.sitio.pk, "origenes": []})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_web.revocar", self.lector, {"id": self.visitante.pk})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_web.visitantes", self.sin_rol, {"bandeja_id": self.sitio.pk})

    def test_alcance_entre_bandejas(self):
        for nombre, datos in (("canal_web.configuracion", {"id": self.ajeno.pk}), ("canal_web.visitante", {"id": self.visitante_ajeno.pk}),
                              ("canal_web.revocar", {"id": self.visitante_ajeno.pk})):  # fmt: skip
            with self.subTest(nombre=nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.ana, datos)
        salida = self.correr("canal_web.visitantes", self.ana, {"bandeja_id": self.ajeno.pk}).salida
        self.assertEqual(salida["visitantes"], [])

    def test_correo_viaja_contaminado_y_sin_verificar(self):
        with contexto.usar(via="mcp"):
            salida = acciones.ejecutar("canal_web.visitante", self.ana, {"id": self.visitante.pk}, via="mcp").salida
        self.assertEqual((salida["correo_declarado"], salida["correo_verificado"], salida["contaminado"]),
                         ("yo@ejemplo.com", False, True))  # fmt: skip
        ejecucion = Ejecucion.objects.filter(accion="canal_web.visitante").latest("pk")
        self.assertTrue(ejecucion.contaminado)
        filas = self.correr("canal_web.visitantes", self.ana, {"bandeja_id": self.sitio.pk}).salida["visitantes"]
        self.assertEqual([f["id"] for f in filas], [self.visitante.pk])

    def test_revocar(self):
        hecho = self.correr("canal_web.revocar", self.ana, {"id": self.visitante.pk})
        self.bitacora(hecho, "canal_web.visitante_revocado")
        self.visitante.refresh_from_db()
        self.assertIsNotNone(self.visitante.revocado_en)
