"""djangom.acciones, fase 2, pulido, 2026-10-31: la marca `solo_personas` de `@accion`.

Antes cada acción que decide una persona (crear tokens, aprobar confirmaciones, escribirle al asistente) revisaba a
mano la vía, MCP las escondía con una lista propia y el asistente con otra. Ahora la marca vive en la acción: el alcance
la niega a toda vía de agente antes del esquema, con el alcance abierto o cerrado, y el catálogo de una vía de agente
no la lista.
"""

import io
import json

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import override_settings

from djangom import acciones, contexto
from djangom.acciones import Efecto, Entrada, FueraDeAlcance, accion, registro
from djangom.acciones.models import Ejecucion
from djangom.agente import herramientas as herramientas_agente
from djangom.mcp import concesiones
from djangom.mcp import herramientas as herramientas_mcp
from tests.test_acciones_tokens import Base

MARCADAS = {
    "canal_correo.ligar_conversacion", "canal_instagram.responder_en_privado",
    "acciones.aprobar_confirmacion",
    "firmas.firmar",
    "acciones.crear_token",
    "acciones.rechazar_confirmacion",
    "acciones.revocar_token",
    "asistente.enviar",
    "asistente.reanudar",
    "automatizaciones.aprobar",
    "automatizaciones.borrar_conocimiento",
    "automatizaciones.crear_bot",
    "automatizaciones.crear_conocimiento",
    "automatizaciones.editar_bot",
    "web.cambiar_contrasena",
    "web.guardar_mis_datos",
    "automatizaciones.editar_conocimiento",
    "automatizaciones.enviar_a_bot",
    "automatizaciones.rechazar",
    "mcp.conexiones",
    "mcp.revocar_conexion",
    "permisos.activar",
    "permisos.asignar_rol",
    "permisos.crear_usuario",
    "permisos.desactivar",
    "permisos.guardar_ajustes",
    "portal.invitar",
    "portal.marcar_visible",
    "portal.reactivar",
    "meta.descartar_alta", "meta.reanudar_alta", "meta.recibir_alta",
}
ABIERTO = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"]}}


class FirmarIn(Entrada):
    id: int


class SoloPersonasTests(Base):
    @classmethod
    def setUpClass(cls):
        @accion("fichas.firmar", permiso="fichas.editar", efecto=Efecto.ESCRIBE, entrada=FirmarIn, solo_personas=True)
        def firmar(usuario, datos):
            return {"firmada": datos.id}

        cls.addClassCleanup(registro.quitar, "fichas.firmar")
        super().setUpClass()

    def test_las_marcadas_del_paquete(self):
        marcadas = {a.nombre for a in registro.todas() if a.solo_personas and a.nombre != "fichas.firmar"}
        self.assertEqual(marcadas, MARCADAS)

    def test_vias_de_agente_responden_fuera_de_alcance_antes_del_esquema(self):
        """Sin `id`, en web sería EntradaInvalida; en una vía de agente no aprende ni los campos."""
        for via in ("rest", "cli", "mcp", "asistente", "automatizacion"):
            for agentes in ({}, ABIERTO):
                with self.subTest(via=via, alcance=agentes), override_settings(DJANGOM=agentes):
                    with contexto.usar(via=via), self.assertRaisesMessage(FueraDeAlcance, "una persona en el CRM"):
                        acciones.ejecutar("fichas.firmar", self.ana, {})
        self.assertTrue(Ejecucion.objects.filter(accion="fichas.firmar", via="mcp").exists())

    def test_la_pantalla_si_la_ejecuta(self):
        self.assertEqual(acciones.ejecutar("fichas.firmar", self.ana, {"id": 3}).salida, {"firmada": 3})

    def test_mensajes_de_siempre(self):
        with override_settings(DJANGOM=ABIERTO), contexto.usar(via="rest"):
            with self.assertRaisesMessage(FueraDeAlcance, "Ningún agente crea tokens"):
                acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x", "caduca_dias": 1})
            with self.assertRaisesMessage(FueraDeAlcance, "Las conexiones de agentes las maneja una persona"):
                acciones.ejecutar("mcp.conexiones", self.ana, {})
            with self.assertRaisesMessage(FueraDeAlcance, "Al asistente le escribe una persona"):
                acciones.ejecutar("asistente.enviar", self.admin, {"texto": "hola"})

    @override_settings(DJANGOM=ABIERTO)
    def test_el_catalogo_de_agente_no_las_lista(self):
        en_web = {a.nombre for a in acciones.catalogo(self.admin)}
        self.assertLessEqual(MARCADAS | {"fichas.firmar"}, en_web)
        for via in ("mcp", "rest", "asistente"):
            with self.subTest(via=via), contexto.usar(via=via):
                self.assertFalse({a.nombre for a in acciones.catalogo(self.admin) if a.solo_personas})
        with contexto.usar(via="mcp"):
            self.assertFalse({a.nombre for a in herramientas_mcp.visibles(self.admin).values()} & MARCADAS)
        with contexto.usar(via="asistente"):
            self.assertFalse({a.nombre for a in herramientas_agente.disponibles(self.admin)} & MARCADAS)

    @override_settings(DJANGOM=ABIERTO)
    def test_mcp_no_las_ofrece_al_consentir(self):
        ofrecidas = {x["nombre"] for m in concesiones.opciones(self.admin) for x in m["lee"] + m["mueve"]}
        self.assertTrue(ofrecidas)
        self.assertFalse(ofrecidas & (MARCADAS | {"fichas.firmar"}))
        self.assertNotIn("negar", concesiones.alcance_de(self.admin, ["fichas"], ["fichas"]))

    @override_settings(DJANGOM=ABIERTO)
    def test_la_cli_expone_la_marca(self):
        salida = io.StringIO()
        call_command("accion", "catalogo", "--json", stdout=salida)
        filas = {f["nombre"]: f for f in json.loads(salida.getvalue())}
        self.assertTrue(filas["acciones.crear_token"]["solo_personas"])
        self.assertFalse(filas["acciones.tokens"]["solo_personas"])
        texto = io.StringIO()
        call_command("accion", "catalogo", stdout=texto)
        self.assertIn("v1  solo-personas", next(x for x in texto.getvalue().splitlines() if "fichas.firmar" in x))
        salida = io.StringIO()
        call_command("accion", "catalogo", "--json", "--usuario", "admin", stdout=salida)
        self.assertNotIn("acciones.crear_token", {f["nombre"] for f in json.loads(salida.getvalue())})

    def test_la_marca_es_true_o_texto(self):
        mala = registro.Accion("fichas.mala", lambda u, d: None, "fichas.ver", Efecto.LEE, solo_personas=1)
        self.addCleanup(registro.quitar, "fichas.mala")
        with self.assertRaisesMessage(ImproperlyConfigured, "solo_personas"):
            registro.registrar(mala)
