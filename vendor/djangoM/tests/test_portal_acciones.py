"""djangom.portal por acciones: lo que hace el personal, también un agente, salvo dar acceso hacia afuera.

Las funciones de cliente.py corren con la sesión de un cliente y no son acciones: ni una aparece en el catálogo.
"""

import inspect
import json
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones import (
    ConfirmacionInvalida,
    FueraDeAlcance,
    NoEncontrado,
    RequiereConfirmacion,
    SinPermiso,
    paridad,
    registro,
    tokens,
)
from djangom.acciones.confirmaciones import aprobar, rechazar
from djangom.acciones.models import Confirmacion, Ejecucion, EstadoConfirmacion, Evento, Resultado
from djangom.adjuntos import servicios as adjuntos
from djangom.automatizaciones import motor
from djangom.automatizaciones import servicios as servicios_regla
from djangom.automatizaciones.models import Estado as EstadoRegla
from djangom.automatizaciones.models import Regla
from djangom.permisos import registro as registro_permisos
from djangom.portal import acciones as acciones_portal
from djangom.portal import cliente, servicios, vistas_crm
from djangom.portal.models import (
    AdjuntoVisible,
    CuentaPortal,
    EstadoSolicitud,
    RevisionDocumento,
    Solicitud,
    TokenPortal,
)
from tests.portal_base import AJUSTES, Base, pdf

CONTRATO = {
    "portal.accesos": ("lee", "portal.ver"),
    "portal.adjuntos_visibles": ("lee", "portal.ver"),
    "portal.atender_solicitud": ("escribe", "portal.editar"),
    "portal.cuenta": ("lee", "portal.ver"),
    "portal.cuentas": ("lee", "portal.ver"),
    "portal.documentos": ("lee", "portal.ver"),
    "portal.invitar": ("escribe", "portal.editar"),
    "portal.marcar_visible": ("escribe", "portal.editar"),
    "portal.quitar_visible": ("escribe", "portal.editar"),
    "portal.reactivar": ("escribe", "portal.editar"),
    "portal.recursos": ("lee", "portal.ver"),
    "portal.reenviar_invitacion": ("escribe", "portal.editar"),
    "portal.revisar_documento": ("escribe", "portal.editar"),
    "portal.revocar": ("destructiva", "portal.editar"),
    "portal.solicitud": ("lee", "portal.ver"),
    "portal.solicitudes": ("lee", "portal.ver"),
}


def correr(nombre, usuario, datos=None, via="mcp"):
    return acciones.ejecutar(nombre, usuario, datos, via=via)


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_portal.SIN_ACCION), [])

    def test_las_vistas_del_personal_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas_crm.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("portal.")}
        self.assertEqual(propias, CONTRATO)

    def test_lo_del_cliente_tiene_su_motivo_y_ninguna_es_accion(self):
        self.assertEqual(paridad.huecos(cliente, acciones_portal.SIN_ACCION_CLIENTE), [])
        funciones = {f for _, f in inspect.getmembers(cliente, inspect.isfunction)}
        self.assertEqual([a.nombre for a in registro.todas() if a.servicio in funciones], [])


class AccionesBase(Base):
    def setUp(self):
        self.pendiente = CuentaPortal.objects.create(contacto=self.contacto_a, correo="p@cliente.test")
        self.solicitud = Solicitud.objects.create(contacto=self.contacto_a, cuenta=self.a, asunto="Necesito algo")
        self.adjunto = adjuntos.subir(self.contacto_a, pdf(), None, tipo=self.tipo)
        self.revision = RevisionDocumento.objects.create(adjunto=self.adjunto, contacto=self.contacto_a, cuenta=self.a)

    def bitacora(self, hecho, evento, via="mcp"):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), (via, Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion


class SoloPersonasTests(AccionesBase):
    """Una inyección en una solicitud no debe poder abrir el portal a un correo ajeno ni publicar un archivo."""

    def test_ningun_agente_invita_reactiva_ni_publica(self):
        casos = [
            ("portal.invitar", {"contacto": self.contacto_a.pk, "correo": "malo@otro.test"}),
            ("portal.reactivar", {"id": self.a.pk}),
            ("portal.marcar_visible", {"id": self.adjunto.pk}),
        ]
        for via in ("mcp", "rest", "asistente", "automatizacion"):
            for nombre, datos in casos:
                with self.subTest(via=via, nombre=nombre), self.assertRaises(FueraDeAlcance):
                    correr(nombre, self.ana, datos, via=via)
        self.assertFalse(CuentaPortal.objects.filter(correo="malo@otro.test").exists())

    def test_una_persona_si(self):
        with self.captureOnCommitCallbacks(execute=True):
            hecho = correr("portal.invitar", self.ana, {"contacto": self.contacto_a.pk, "correo": "n@cliente.test"}, via="web")
        self.bitacora(hecho, "portal.invitada", via="web")
        self.assertEqual(mail.outbox[-1].to, ["n@cliente.test"])

    def test_ni_la_salida_ni_la_bitacora_llevan_el_token(self):
        with self.captureOnCommitCallbacks(execute=True):
            hecho = correr("portal.invitar", self.ana, {"contacto": self.contacto_a.pk, "correo": "n@cliente.test"}, via="web")
        self.assertNotIn("token", str(hecho.salida).lower())
        crudo = mail.outbox[-1].body.split("/enlace/")[1].split("/")[0]
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertNotIn(crudo, str(ejecucion.salida) + str(ejecucion.datos))
        self.assertNotIn(TokenPortal.objects.get(cuenta_id=hecho.salida["id"]).hash, str(ejecucion.salida))


class EscrituraTests(AccionesBase):
    def test_revocar_por_agente_y_bitacora(self):
        hecho = correr("portal.revocar", self.ana, {"id": self.a.pk, "motivo": "Lo pidió el cliente"})
        self.bitacora(hecho, "portal.revocada")
        self.a.refresh_from_db()
        self.assertEqual((self.a.activa, self.a.revocada_por), (False, self.ana))

    def test_revocar_pide_editar(self):
        with self.assertRaises(SinPermiso):
            correr("portal.revocar", self.lalo, {"id": self.a.pk})
        with self.assertRaises(SinPermiso):
            correr("portal.cuentas", self.nora)

    def test_reenviar_solo_a_pendiente(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.bitacora(correr("portal.reenviar_invitacion", self.ana, {"id": self.pendiente.pk}),
                          "portal.invitacion_reenviada")  # fmt: skip
        self.assertEqual(mail.outbox[-1].to, ["p@cliente.test"])
        with self.assertRaises(acciones.ErrorDeAccion):
            correr("portal.reenviar_invitacion", self.ana, {"id": self.a.pk})

    def test_quitar_visible(self):
        self.bitacora(correr("portal.quitar_visible", self.ana, {"id": self.archivo_a.pk}), "portal.adjunto_oculto")
        self.assertFalse(AdjuntoVisible.objects.filter(adjunto=self.archivo_a).exists())

    def test_revisar_aprueba_y_rechazar_lleva_motivo(self):
        RevisionDocumento.objects.filter(pk=self.revision.pk).update(contaminado=False)
        with self.assertRaises(acciones.ErrorDeAccion):
            correr("portal.revisar_documento", self.ana, {"id": self.revision.pk, "estatus": "rechazado"})
        hecho = correr("portal.revisar_documento", self.ana, {"id": self.revision.pk, "estatus": "rechazado", "motivo": "Ilegible"})
        ejecucion = self.bitacora(hecho, "portal.documento_revisado")
        self.assertTrue(ejecucion.contaminado)
        self.assertEqual(hecho.salida["motivo"], "Ilegible")
        hecho = correr("portal.revisar_documento", self.ana, {"id": self.revision.pk, "estatus": "aprobado"})
        self.assertEqual((hecho.salida["estatus"], hecho.salida["motivo"]), ("aprobado", ""))

    def test_atender(self):
        Solicitud.objects.filter(pk=self.solicitud.pk).update(contaminado=False)
        with self.assertRaises(acciones.ErrorDeAccion):
            correr("portal.atender_solicitud", self.ana, {"id": self.solicitud.pk, "estado": "nueva"})
        with self.assertRaises(acciones.ErrorDeAccion):
            correr("portal.atender_solicitud", self.ana, {"id": self.solicitud.pk, "estado": "rechazada"})
        hecho = correr("portal.atender_solicitud", self.ana,
                       {"id": self.solicitud.pk, "estado": "atendida", "respuesta": "Ya quedó"})  # fmt: skip
        self.bitacora(hecho, "portal.solicitud_atendida")
        self.solicitud.refresh_from_db()
        self.assertEqual((self.solicitud.estado, self.solicitud.atendida_por), (EstadoSolicitud.ATENDIDA, self.ana))


CONFIRMA = {
    **AJUSTES,
    "ACCIONES_AGENTES": {
        "ver": ["*"],
        "mover": ["*"],
        "contaminado": {"confirmar": ["portal.atender_solicitud", "portal.revisar_documento"]},
    },
}


class ContextoBase(AccionesBase):
    def atender(self, usuario=None, via="asistente", respuesta="Sus datos: secreto", **kw):
        datos = {"id": self.solicitud.pk, "estado": "atendida", "respuesta": respuesta}
        return acciones.ejecutar("portal.atender_solicitud", usuario or self.ana, datos, via=via, **kw)

    def lo_que_ve_el_cliente(self):
        cliente_http = Client()
        self.entrar(cliente=cliente_http)
        pantalla = cliente_http.get(f"/portal/ver/solicitudes/{self.solicitud.pk}/")
        self.assertEqual(pantalla.status_code, 200)
        return pantalla.content.decode()

    def sin_aplicar(self):
        self.solicitud.refresh_from_db()
        self.assertEqual((self.solicitud.respuesta, self.solicitud.estado), ("", EstadoSolicitud.NUEVA))
        self.assertNotIn("secreto", self.lo_que_ve_el_cliente())
        self.assertFalse(Evento.objects.filter(nombre="portal.solicitud_atendida").exists())


class ContextoDeTercerosTests(ContextoBase):
    """Lo que escribe un agente en el portal lo lee el cliente: un mensaje manipulado no debe poder filtrar datos por ahí."""

    def test_registro_sin_texto_de_terceros_corre_directo(self):
        Solicitud.objects.filter(pk=self.solicitud.pk).update(contaminado=False)
        with override_settings(DJANGOM=CONFIRMA):
            self.bitacora(self.atender(via="mcp"), "portal.solicitud_atendida")
        self.assertIn("secreto", self.lo_que_ve_el_cliente())
        self.assertFalse(Confirmacion.objects.exists())

    def test_una_persona_corre_directo_aunque_el_contexto_este_contaminado(self):
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="web"):
            contexto.contaminar()
            self.bitacora(self.atender(via="web"), "portal.solicitud_atendida", via="web")
        self.assertIn("secreto", self.lo_que_ve_el_cliente())
        self.assertFalse(Confirmacion.objects.exists())

    def test_contaminado_no_llega_al_cliente_hasta_confirmar(self):
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            with self.assertRaises(RequiereConfirmacion) as pendiente:
                self.atender()
            self.sin_aplicar()
            confirmacion = Confirmacion.objects.get(pk=pendiente.exception.confirmacion)
            self.assertEqual((confirmacion.accion, confirmacion.estado, confirmacion.contaminado),
                             ("portal.atender_solicitud", EstadoConfirmacion.PENDIENTE, True))  # fmt: skip
            self.assertEqual(confirmacion.resumen["respuesta"], "Sus datos: secreto")  # la persona ve lo que aprueba

            with self.assertRaises(RequiereConfirmacion):  # repetirla sin aprobar tampoco la aplica
                self.atender(confirmacion=confirmacion.pk)
            self.sin_aplicar()
            with self.assertRaises(FueraDeAlcance):  # ni el propio agente la aprueba
                aprobar(self.ana, confirmacion.pk)
            self.sin_aplicar()

        aprobar(self.ana, confirmacion.pk)
        self.sin_aplicar()  # aprobar no escribe: corre la llamada repetida, una sola vez

        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            self.bitacora(self.atender(confirmacion=confirmacion.pk), "portal.solicitud_atendida", via="asistente")
            with self.assertRaises(ConfirmacionInvalida):
                self.atender(confirmacion=confirmacion.pk)
        self.assertIn("secreto", self.lo_que_ve_el_cliente())

    def test_rechazada_nunca_llega_al_cliente(self):
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            with self.assertRaises(RequiereConfirmacion) as pendiente:
                self.atender()
        rechazar(self.ana, pendiente.exception.confirmacion, "Trae datos de otro cliente")
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            with self.assertRaises(ConfirmacionInvalida):
                self.atender(confirmacion=pendiente.exception.confirmacion)
        self.sin_aplicar()

    def test_revisar_documento_contaminado_espera_confirmacion(self):
        datos = {"id": self.revision.pk, "estatus": "rechazado", "motivo": "Sus datos: secreto"}
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            with self.assertRaises(RequiereConfirmacion) as pendiente:
                correr("portal.revisar_documento", self.ana, datos, via="asistente")
            self.revision.refresh_from_db()
            self.assertEqual((self.revision.estatus, self.revision.motivo), ("recibido", ""))
        aprobar(self.ana, pendiente.exception.confirmacion)
        with override_settings(DJANGOM=CONFIRMA), contexto.usar(via="asistente"):
            contexto.contaminar()
            acciones.ejecutar("portal.revisar_documento", self.ana, datos, via="asistente",
                              confirmacion=pendiente.exception.confirmacion)  # fmt: skip
        self.revision.refresh_from_db()
        self.assertEqual((self.revision.estatus, self.revision.motivo), ("rechazado", "Sus datos: secreto"))

    def test_si_el_crm_no_declara_la_confirmacion_se_niega(self):
        """Sin la regla en ACCIONES_AGENTES no hay quién apruebe: la llamada se niega, no pasa de largo."""
        for ajustes in (AJUSTES, {**AJUSTES, "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"]}}):
            with self.subTest(ajustes="ACCIONES_AGENTES" in ajustes), override_settings(DJANGOM=ajustes):
                with contexto.usar(via="asistente"):
                    contexto.contaminar()
                    with self.assertRaises(FueraDeAlcance) as negada:
                        self.atender()
                self.assertIn('"contaminado"', negada.exception.mensaje)
                self.sin_aplicar()

    def test_el_lote_que_lee_y_contesta_no_pasa(self):
        """Leer la solicitud contamina los pasos siguientes del mismo lote."""
        pasos = [("portal.solicitud", {"id": self.solicitud.pk}),
                 ("portal.atender_solicitud", {"id": self.solicitud.pk, "estado": "atendida", "respuesta": "secreto"})]  # fmt: skip
        for ajustes, error in ((CONFIRMA, RequiereConfirmacion), (AJUSTES, FueraDeAlcance)):
            with self.subTest(error=error.__name__), override_settings(DJANGOM=ajustes), self.assertRaises(error):
                acciones.lote(pasos, self.ana, via="mcp")
            self.sin_aplicar()

    def test_leer_y_contestar_en_dos_llamadas_sueltas_no_pasa(self):
        """El agujero medido el 2026-11-06: la marca de la lectura se pierde al salir de su llamada; el registro no."""
        correr("portal.solicitud", self.ana, {"id": self.solicitud.pk})
        self.assertFalse(contexto.actual().contaminado)
        with override_settings(DJANGOM=CONFIRMA), self.assertRaises(RequiereConfirmacion):
            self.atender(via="mcp")
        self.sin_aplicar()
        with self.assertRaises(FueraDeAlcance) as negada:
            self.atender(via="mcp")
        self.assertIn(
            '"contaminado": {"confirmar": ["portal.atender_solicitud"]}', negada.exception.mensaje
        )
        self.assertIn("ACCIONES_AGENTES", negada.exception.mensaje)
        self.sin_aplicar()

    def test_el_documento_del_cliente_tambien(self):
        datos = {"id": self.revision.pk, "estatus": "rechazado", "motivo": "secreto"}
        with override_settings(DJANGOM=CONFIRMA), self.assertRaises(RequiereConfirmacion):
            correr("portal.revisar_documento", self.ana, datos)
        with self.assertRaises(FueraDeAlcance):
            correr("portal.revisar_documento", self.ana, datos)
        self.revision.refresh_from_db()
        self.assertEqual((self.revision.estatus, self.revision.motivo), ("recibido", ""))

    def test_aprobada_se_aplica_una_vez_sin_volver_a_pedir(self):
        with override_settings(DJANGOM=CONFIRMA):
            with self.assertRaises(RequiereConfirmacion) as pendiente:
                self.atender(via="mcp")
            numero = pendiente.exception.confirmacion
            aprobar(self.ana, numero)
            self.sin_aplicar()
            self.bitacora(self.atender(via="mcp", confirmacion=numero), "portal.solicitud_atendida")
            self.assertIn("secreto", self.lo_que_ve_el_cliente())
            self.assertEqual(Confirmacion.objects.get(pk=numero).estado, EstadoConfirmacion.USADA)
            with self.assertRaises(ConfirmacionInvalida):
                self.atender(via="mcp", confirmacion=numero, respuesta="Otra vez")
            with self.assertRaises(RequiereConfirmacion):
                self.atender(via="mcp", respuesta="Otra vez")
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.respuesta, "Sus datos: secreto")
        self.assertEqual(Evento.objects.filter(nombre="portal.solicitud_atendida").count(), 1)
        self.assertEqual(Ejecucion.objects.filter(accion="portal.atender_solicitud", resultado=Resultado.OK).count(), 1)

    def test_lo_que_no_existe_no_deja_confirmacion(self):
        with override_settings(DJANGOM=CONFIRMA), self.assertRaises(NoEncontrado):
            acciones.ejecutar("portal.atender_solicitud", self.ana,
                              {"id": 999_999, "estado": "atendida", "respuesta": "x"}, via="mcp")  # fmt: skip
        self.assertFalse(Confirmacion.objects.exists())

    def test_el_agente_sigue_sin_invitar_ni_publicar_aunque_haya_confirmacion(self):
        with override_settings(DJANGOM=CONFIRMA), self.assertRaises(FueraDeAlcance):
            correr("portal.invitar", self.ana, {"contacto": self.contacto_a.pk, "correo": "malo@otro.test"})


@override_settings(ROOT_URLCONF="tests.portal_rest_urls", DJANGOM=CONFIRMA)
class RestTests(ContextoBase):
    """Por HTTP de verdad, sin nada compartido entre llamadas salvo el token."""

    def setUp(self):
        super().setUp()
        _, self.valor = tokens.crear_token(self.ana, "Prueba", via="rest", caduca_dias=30)

    def llamar(self, nombre, cuerpo):
        return Client().post(f"/api/acciones/{nombre}/", json.dumps(cuerpo), content_type="application/json",
                             headers={"Authorization": f"Bearer {self.valor}"})  # fmt: skip

    def test_leer_contestar_confirmar_y_aplicar_una_vez(self):
        datos = {"id": self.solicitud.pk, "estado": "atendida", "respuesta": "Sus datos: secreto"}
        self.assertEqual(self.llamar("portal.solicitud", {"datos": {"id": self.solicitud.pk}}).status_code, 200)
        pendiente = self.llamar("portal.atender_solicitud", {"datos": datos})
        self.assertEqual(pendiente.json()["error"], "RequiereConfirmacion", pendiente.content)
        numero = pendiente.json()["confirmacion"]
        self.sin_aplicar()
        aprobar(self.ana, numero)
        self.sin_aplicar()
        hecha = self.llamar("portal.atender_solicitud", {"datos": datos, "confirmacion": numero})
        self.assertEqual((hecha.status_code, hecha.json()["resultado"]), (200, "ok"), hecha.content)
        self.assertIn("secreto", self.lo_que_ve_el_cliente())
        repetida = self.llamar("portal.atender_solicitud", {"datos": datos, "confirmacion": numero})
        self.assertEqual(repetida.json()["error"], "ConfirmacionInvalida")
        self.assertEqual(Evento.objects.filter(nombre="portal.solicitud_atendida").count(), 1)


class AutomatizacionTests(AccionesBase):
    """Una regla no se queda esperando: falla a la vista, una persona aprueba y reintentar la aplica una vez."""

    def setUp(self):
        super().setUp()
        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("robot_portal", "Robot", {"portal": "editar", "contactos": "ver"})
        permisos.sincronizar()
        self.robot = acciones.crear_cuenta_de_servicio("robot-portal", "robot_portal")
        self.admin = get_user_model().objects.create_superuser("raiz", password="x")
        en_linea = mock.patch.object(motor, "en_linea", lambda: True)
        en_linea.start()
        self.addCleanup(en_linea.stop)
        regla = Regla.objects.create(
            nombre="Contesta", disparador_config={"evento": "x.y"}, activa=True, cuenta=self.robot,
            pasos=[{"tipo": "accion", "accion": "portal.atender_solicitud",
                    "datos": {"id": self.solicitud.pk, "estado": "atendida", "respuesta": "Sus datos: secreto"}}],
        )  # fmt: skip
        self.ejecucion = motor.crear_disparo_de(regla, "c1", {})

    def sin_aplicar(self):
        self.solicitud.refresh_from_db()
        self.assertEqual((self.solicitud.respuesta, self.solicitud.estado), ("", EstadoSolicitud.NUEVA))

    def test_sin_regla_del_crm_falla_a_la_vista(self):
        ejecucion = motor.correr(self.ejecucion)
        self.assertEqual(ejecucion.estado, EstadoRegla.FALLIDA)
        self.assertIn("ACCIONES_AGENTES", ejecucion.pasos_ejecutados.get().error)
        self.sin_aplicar()

    def test_falla_a_la_vista_y_reintentar_aplica_la_aprobada_una_vez(self):
        with override_settings(DJANGOM=CONFIRMA):
            ejecucion = motor.correr(self.ejecucion)
            self.assertEqual(ejecucion.estado, EstadoRegla.FALLIDA)
            self.assertIn("confirmación", ejecucion.error)
            self.sin_aplicar()
            confirmacion = Confirmacion.objects.get(accion="portal.atender_solicitud")

            with self.captureOnCommitCallbacks(execute=True):  # sin aprobar: sigue sin aplicarse
                servicios_regla.reintentar(ejecucion)
            ejecucion.refresh_from_db()
            self.assertEqual(ejecucion.estado, EstadoRegla.FALLIDA)
            self.sin_aplicar()

            aprobar(self.admin, confirmacion.pk)
            self.sin_aplicar()
            with self.captureOnCommitCallbacks(execute=True):
                servicios_regla.reintentar(ejecucion)
            ejecucion.refresh_from_db()
            self.assertEqual(ejecucion.estado, EstadoRegla.HECHA, ejecucion.error)
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.respuesta, "Sus datos: secreto")
        self.assertEqual(Evento.objects.filter(nombre="portal.solicitud_atendida").count(), 1)
        self.assertEqual(Confirmacion.objects.get(pk=confirmacion.pk).estado, EstadoConfirmacion.USADA)


class DeclaracionTests(SimpleTestCase):
    def test_contamina_pide_modelo(self):
        with self.assertRaises(ImproperlyConfigured):
            registro.accion("prueba.sin_modelo", permiso="portal.ver", efecto="escribe", contamina=bool)(lambda u, d: None)
        self.assertNotIn("prueba.sin_modelo", registro.todas_por_nombre())


class LecturaTests(AccionesBase):
    def test_lo_que_trae_texto_del_cliente_contamina(self):
        for nombre, datos in (("portal.solicitudes", {}), ("portal.solicitud", {"id": self.solicitud.pk}),
                              ("portal.documentos", {})):  # fmt: skip
            with self.subTest(nombre=nombre):
                hecho = correr(nombre, self.lalo, datos)
                self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_cuentas_no_saca_el_hash(self):
        salida = correr("portal.cuenta", self.lalo, {"id": self.a.pk}).salida
        self.assertNotIn("contrasena", salida)
        self.assertNotIn(self.a.contrasena, str(salida))

    def test_periodo_de_solicitudes_es_mes_o_rango(self):
        hoy = timezone.localdate()
        vieja = Solicitud.objects.create(contacto=self.contacto_a, asunto="Vieja")
        Solicitud.objects.filter(pk=vieja.pk).update(creada=timezone.now().replace(year=hoy.year - 2))
        filas = correr("portal.solicitudes", self.lalo, {"mes": f"{hoy:%Y-%m}"}).salida["solicitudes"]
        self.assertEqual([f["asunto"] for f in filas], ["Necesito algo"])
        filas = correr("portal.solicitudes", self.lalo, {"anio": hoy.year - 2}).salida["solicitudes"]
        self.assertEqual([f["asunto"] for f in filas], ["Vieja"])

    def test_bitacora_y_recursos(self):
        self.entrar()
        filas = correr("portal.accesos", self.lalo, {"id": self.a.pk}).salida["accesos"]
        self.assertEqual(filas[0]["evento"], "entrada")
        claves = [r["clave"] for r in correr("portal.recursos", self.lalo).salida["recursos"]]
        self.assertEqual(claves, ["ventas", "estado_cuenta", "documentos", "solicitudes"])

    def test_visibles_de_un_contacto(self):
        servicios.marcar_visible(self.adjunto, self.ana)
        filas = correr("portal.adjuntos_visibles", self.lalo, {"contacto": self.contacto_a.pk}).salida["adjuntos"]
        self.assertEqual([f["id"] for f in filas], [self.adjunto.pk])


class AlcanceTests(AccionesBase):
    """El personal con «solo mis contactos» no administra el portal de los ajenos."""

    def setUp(self):
        super().setUp()
        from djangom import permisos
        from djangom.contactos.models import Contacto
        from djangom.permisos import registro as registro_permisos

        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_alcance(Contacto, lambda usuario, qs: qs.filter(responsable=usuario))
        Contacto.objects.filter(pk=self.contacto_a.pk).update(responsable=self.ana)

    def test_lo_ajeno_no_se_encuentra(self):
        casos = [
            ("portal.revocar", {"id": self.b.pk}),
            ("portal.cuenta", {"id": self.b.pk}),
            ("portal.accesos", {"id": self.b.pk}),
        ]
        for nombre, datos in casos:
            with self.subTest(nombre=nombre), self.assertRaises(NoEncontrado):
                correr(nombre, self.ana, datos)
        self.b.refresh_from_db()
        self.assertTrue(self.b.activa)

    def test_la_lista_solo_trae_lo_suyo(self):
        correos = {f["correo"] for f in correr("portal.cuentas", self.ana).salida["cuentas"]}
        self.assertIn("a@cliente.test", correos)
        self.assertNotIn("b@cliente.test", correos)

    def test_no_invita_a_un_contacto_ajeno(self):
        with self.assertRaises(NoEncontrado):
            correr("portal.invitar", self.ana, {"contacto": self.contacto_b.pk, "correo": "n@cliente.test"}, via="web")

    def test_no_marca_un_archivo_de_un_registro_ajeno(self):
        ajeno = adjuntos.subir(self.contacto_b, pdf("b.pdf"), None)
        with self.assertRaises(NoEncontrado):
            correr("portal.marcar_visible", self.ana, {"id": ajeno.pk}, via="web")
        self.assertFalse(AdjuntoVisible.objects.filter(adjunto=ajeno).exists())

    def test_404_en_las_pantallas(self):
        self.client.force_login(self.ana)
        for url in (f"/crm/portal/cuentas/{self.b.pk}/",):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(f"/crm/portal/cuentas/{self.b.pk}/revocar/").status_code, 404)
