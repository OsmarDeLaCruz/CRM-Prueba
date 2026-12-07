"""djangom.bandeja: entrada y salida contra un canal doble (nuevo, sin proyecto de origen; docs/plataforma.md).

Lo que cuidan: un reenvío del webhook o del id externo no duplica; los acuses no retroceden; el envío reintenta con
espera y acaba en fallido; una falla de proceso no pierde el crudo; lo que un canal no tiene se rechaza sin escribir; un
mensaje sin teléfono entra igual y el contacto no se adivina.
"""

import base64
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.bandeja import canales, colas, entrada, mantenimiento, salida, servicios, tareas
from djangom.bandeja.models import (
    AcuseAdelantado,
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    Direccion,
    EstadoAdjunto,
    EstadoConversacion,
    EstadoEntrega,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
)
from djangom.contactos.models import Contacto
from tests.bandeja_base import AJUSTES, Base, CanalDoble, entrante

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


class WebhookTests(Base):
    def test_verifica_guarda_crudo_responde_y_procesa(self):
        r = self.postear(entrante(nombre="Ana"), id_evento="e1")
        self.assertEqual(r.status_code, 200)
        evento = EventoEntrante.objects.get(id_evento="e1")
        self.assertIn(b'"id_externo": "m1"', bytes(evento.crudo))
        self.assertIsNotNone(evento.procesado_en)
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.direccion, mensaje.cuerpo, mensaje.evento), (Direccion.ENTRANTE, "Hola", evento))
        self.assertTrue(mensaje.contaminado)
        c = mensaje.conversacion
        self.assertEqual((c.estado, c.sin_leer, c.identidad.nombre_visible), (EstadoConversacion.ABIERTA, 1, "Ana"))
        self.assertIsNotNone(c.ultimo_entrante_en)

    def test_firma_mala_no_guarda_nada(self):
        r = self.postear(entrante(), id_evento="e1", firma="mala")
        self.assertEqual(r.status_code, 401)
        self.assertFalse(EventoEntrante.objects.exists())

    def test_un_canal_sin_verificacion_no_deja_entrar(self):
        self.assertFalse(canales.Canal().verificar_webhook(None, None))

    def test_bandeja_inactiva_o_canal_desinstalado_404(self):
        Bandeja.objects.filter(pk=self.bandeja.pk).update(activa=False)
        self.bandeja.refresh_from_db()
        self.assertEqual(self.postear(entrante(), id_evento="e1").status_code, 404)
        sin_canal = Bandeja.objects.create(nombre="Vieja", canal="ya_no_existe")
        self.assertEqual(self.postear(entrante(), id_evento="e2", bandeja=sin_canal).status_code, 404)

    def test_get_no_se_permite(self):
        self.assertEqual(self.client.get(f"/bandeja/webhook/{self.bandeja.clave}/").status_code, 405)

    def test_cuerpo_de_mas_413(self):
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_WEBHOOK_MAX_KB": 1}):
            r = self.postear(entrante(cuerpo="x" * 3000), id_evento="e1")
        self.assertEqual(r.status_code, 413)
        self.assertFalse(EventoEntrante.objects.exists())

    def test_el_mismo_evento_dos_veces_no_duplica(self):
        for _ in range(2):
            self.assertEqual(self.postear(entrante(), id_evento="e1").status_code, 200)
        self.assertEqual(EventoEntrante.objects.count(), 1)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Conversacion.objects.get().sin_leer, 1)

    def test_el_mismo_mensaje_en_otro_evento_no_duplica(self):
        self.postear(entrante(), id_evento="e1")
        self.postear(entrante(), id_evento="e2")
        self.assertEqual(EventoEntrante.objects.filter(procesado_en__isnull=False).count(), 2)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Evento.objects.filter(nombre=entrada.EVENTO_MENSAJE).count(), 1)

    def test_mismo_id_en_otra_bandeja_es_otro_mensaje(self):
        self.postear(entrante(), id_evento="e1")
        self.postear(entrante(), id_evento="e1", bandeja=self.otra)
        self.assertEqual(Mensaje.objects.count(), 2)
        self.assertEqual(IdentidadDeCanal.objects.count(), 2)

    def test_sin_id_de_evento_lo_da_el_contenido(self):
        self.postear(entrante())
        self.postear(entrante())
        self.assertEqual(EventoEntrante.objects.count(), 1)

    def test_una_falla_de_proceso_conserva_el_crudo_y_se_reintenta(self):
        with self.assertLogs("djangom.bandeja.entrada", "ERROR"):
            r = self.postear(id_evento="e1", explota=True)
        self.assertEqual(r.status_code, 200)
        evento = EventoEntrante.objects.get()
        self.assertIsNone(evento.procesado_en)
        self.assertIn("payload inesperado", evento.error)
        self.assertEqual(evento.intentos, 1)
        self.assertGreater(evento.proximo_intento, timezone.now())

    def test_una_falla_a_media_lista_no_deja_la_mitad(self):
        malo = {"id_externo": "m2"}  # sin id_identidad: TypeError al normalizar
        with self.assertLogs("djangom.bandeja.entrada", "ERROR"):
            self.postear(entrante(), malo, id_evento="e1")
        self.assertEqual(Mensaje.objects.count(), 0)
        self.assertEqual(EventoEntrante.objects.get().intentos, 1)

    def test_recibir_es_la_entrada_para_un_webhook_propio(self):
        with self.captureOnCommitCallbacks(execute=True):
            evento, nuevo = entrada.recibir(self.bandeja, "propio", b'{"entradas": []}')
        self.assertTrue(nuevo)
        self.assertEqual(entrada.recibir(self.bandeja, "propio", b"{}"), (evento, False))


class IdentidadTests(Base):
    def test_mensaje_sin_telefono_entra(self):
        self.postear(entrante(identidad="BSUID.abc", nombre="Sin número"), id_evento="e1")
        identidad = IdentidadDeCanal.objects.get()
        self.assertEqual((identidad.id_externo, identidad.telefono, identidad.contacto), ("BSUID.abc", "", None))
        self.assertEqual(Mensaje.objects.get().conversacion.identidad, identidad)

    def test_empata_por_telefono_normalizado(self):
        contacto = Contacto.objects.create(nombre="Juana", telefono="523312345678")
        self.postear(entrante(telefono="5213312345678"), id_evento="e1")
        self.assertEqual(IdentidadDeCanal.objects.get().contacto, contacto)

    def test_empata_por_correo_sin_mayusculas(self):
        contacto = Contacto.objects.create(nombre="Juana", correo="juana@ejemplo.test")
        self.postear(entrante(correo="JUANA@ejemplo.test"), id_evento="e1")
        self.assertEqual(IdentidadDeCanal.objects.get().contacto, contacto)

    def test_dos_contactos_con_el_mismo_telefono_no_se_adivina(self):
        Contacto.objects.create(nombre="Uno", telefono="523312345678")
        Contacto.objects.create(nombre="Dos", telefono="523312345678")
        self.postear(entrante(telefono="3312345678"), id_evento="e1")
        self.assertIsNone(IdentidadDeCanal.objects.get().contacto)

    def test_el_mismo_telefono_con_otra_identidad_son_dos_identidades(self):
        self.postear(entrante("m1", "persona-1", telefono="3312345678"), id_evento="e1")
        self.postear(entrante("m2", "persona-2", telefono="3312345678"), id_evento="e2")
        self.assertEqual(IdentidadDeCanal.objects.count(), 2)
        self.assertEqual(Conversacion.objects.count(), 2)

    def test_el_telefono_que_llega_despues_empata(self):
        contacto = Contacto.objects.create(nombre="Juana", telefono="523312345678")
        self.postear(entrante("m1"), id_evento="e1")
        self.assertIsNone(IdentidadDeCanal.objects.get().contacto)
        self.postear(entrante("m2", telefono="3312345678"), id_evento="e2")
        self.assertEqual(IdentidadDeCanal.objects.get().contacto, contacto)

    def test_el_proyecto_pone_su_empate(self):
        contacto = Contacto.objects.create(nombre="Fijo")
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_EMPATAR": lambda identidad: contacto}):
            self.postear(entrante(), id_evento="e1")
        self.assertEqual(IdentidadDeCanal.objects.get().contacto, contacto)

    def test_dos_mensajes_son_una_conversacion_y_con_hilo_otra(self):
        self.postear(entrante("m1"), entrante("m2"), id_evento="e1")
        self.assertEqual(Conversacion.objects.get().sin_leer, 2)
        self.postear(entrante("m3", hilo="raiz@correo"), id_evento="e2")
        self.assertEqual(Conversacion.objects.count(), 2)

    def test_un_entrante_reabre_lo_resuelto(self):
        self.postear(entrante("m1"), id_evento="e1")
        Conversacion.objects.update(estado=EstadoConversacion.RESUELTA)
        self.postear(entrante("m2"), id_evento="e2")
        self.assertEqual(Conversacion.objects.get().estado, EstadoConversacion.ABIERTA)

    def test_los_desordenados_quedan_en_orden_del_canal(self):
        ahora = timezone.now()
        self.postear(entrante("tarde", momento=None, cuerpo="dos"), id_evento="e1")
        Mensaje.objects.filter(id_externo="tarde").update(momento=ahora)
        c = Conversacion.objects.get()
        entrada.aplicar_entrante(self.bandeja, canales.EntranteNormalizado(
            id_externo="antes", id_identidad="persona-1", cuerpo="uno", momento=ahora - timedelta(hours=1)
        ))  # fmt: skip
        self.assertEqual([m.cuerpo for m in c.mensajes.all()], ["uno", "dos"])
        c.refresh_from_db()
        self.assertGreater(c.ultimo_entrante_en, ahora - timedelta(minutes=30))


class AcusesTests(Base):
    def enviado(self, conversacion=None):
        c = conversacion or self.conversacion()
        with self.captureOnCommitCallbacks(execute=True):
            mensaje = servicios.responder(self.ana, c, "Hola")
        mensaje.refresh_from_db()
        return mensaje

    def acuse(self, mensaje, estado, evento, error=""):
        self.postear(estados=[{"id_externo": mensaje.id_externo, "estado": estado, "error": error}], id_evento=evento)
        mensaje.refresh_from_db()

    def test_el_estado_solo_avanza(self):
        m = self.enviado()
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)
        self.acuse(m, "leido", "a1")
        self.assertEqual(m.estado, EstadoEntrega.LEIDO)
        self.acuse(m, "entregado", "a2")
        self.assertEqual(m.estado, EstadoEntrega.LEIDO)
        self.acuse(m, "enviado", "a3")
        self.assertEqual(m.estado, EstadoEntrega.LEIDO)

    def test_fallido_no_gana_a_entregado_pero_gana_a_enviado(self):
        m = self.enviado()
        self.acuse(m, "entregado", "a1")
        self.acuse(m, "fallido", "a2", "tarde")
        self.assertEqual((m.estado, m.error), (EstadoEntrega.ENTREGADO, ""))
        otro = self.enviado(self.conversacion("persona-2"))
        self.acuse(otro, "fallido", "a3", "número inválido")
        self.assertEqual((otro.estado, otro.error), (EstadoEntrega.FALLIDO, "número inválido"))
        self.assertEqual(Evento.objects.filter(nombre=salida.EVENTO_FALLIDO).count(), 1)

    def test_entregado_despues_de_fallido_es_prueba_de_que_llego(self):
        m = self.enviado()
        self.acuse(m, "fallido", "a1", "no se pudo")
        self.acuse(m, "entregado", "a2")
        self.assertEqual((m.estado, m.error), (EstadoEntrega.ENTREGADO, ""))

    def test_un_acuse_que_llega_antes_que_su_mensaje_espera(self):
        c = self.conversacion()
        with self.captureOnCommitCallbacks(execute=False) as hechos:
            m = servicios.responder(self.ana, c, "Hola")
        ext = f"ext-{m.pk}"
        self.postear(estados=[{"id_externo": ext, "estado": "entregado"}], id_evento="a1")
        self.assertTrue(AcuseAdelantado.objects.filter(id_externo=ext).exists())
        for hecho in hechos:
            hecho()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.ENTREGADO)
        self.assertFalse(AcuseAdelantado.objects.exists())

    def test_un_estado_desconocido_no_rompe(self):
        m = self.enviado()
        self.acuse(m, "inventado", "a1")
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)
        self.assertIsNotNone(EventoEntrante.objects.get(id_evento="a1").procesado_en)


class SalidaTests(Base):
    def en_cola(self, texto="Hola"):
        with self.captureOnCommitCallbacks(execute=False):
            return servicios.responder(self.ana, self.conversacion(), texto)

    def test_camino_feliz(self):
        m = self.en_cola()
        self.assertEqual(m.estado, EstadoEntrega.EN_COLA)
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.id_externo, m.intentos), (EstadoEntrega.ENVIADO, f"ext-{m.pk}", 1))
        self.assertEqual(CanalDoble.enviados, [m])

    def test_un_mensaje_no_se_manda_dos_veces(self):
        m = self.en_cola()
        salida.enviar(m.pk)
        self.assertIsNone(salida.enviar(m.pk))
        self.assertEqual(len(CanalDoble.enviados), 1)

    def test_a_media_llamada_otro_trabajo_no_entra(self):
        m = self.en_cola()
        Mensaje.objects.filter(pk=m.pk).update(enviando_desde=timezone.now())
        self.assertIsNone(salida.enviar(m.pk))
        self.assertEqual(CanalDoble.enviados, [])

    def test_un_proceso_muerto_a_media_llamada_se_recupera(self):
        m = self.en_cola()
        Mensaje.objects.filter(pk=m.pk).update(enviando_desde=timezone.now() - timedelta(minutes=30))
        salida.enviar(m.pk)
        self.assertEqual(len(CanalDoble.enviados), 1)

    def test_falla_reintentable_espera_y_luego_sale(self):
        m = self.en_cola()
        CanalDoble.guion = [canales.ResultadoEnvio.reintentar("429", espera_segundos=120)]
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos, m.error), (EstadoEntrega.EN_COLA, 1, "429"))
        self.assertGreater(m.proximo_intento, timezone.now() + timedelta(seconds=100))
        self.assertIsNone(salida.enviar(m.pk), "aún no vence su espera")
        self.assertEqual(mantenimiento.barrer()["mensajes"], 0)
        Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now() - timedelta(seconds=1))
        self.assertEqual(mantenimiento.barrer()["mensajes"], 1)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos, m.error), (EstadoEntrega.ENVIADO, 2, ""))

    def test_una_excepcion_del_canal_cuenta_como_reintentable(self):
        m = self.en_cola()
        CanalDoble.guion = [ConnectionError("sin red")]
        with self.assertLogs("djangom.bandeja.salida", "ERROR"):
            salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.error), (EstadoEntrega.EN_COLA, "sin red"))

    def test_las_esperas_crecen_y_al_final_falla(self):
        m = self.en_cola()
        esperas = []
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SALIDA_INTENTOS": 3}):
            for _ in range(3):
                CanalDoble.guion = [canales.ResultadoEnvio.reintentar("caído")]
                Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now())
                salida.enviar(m.pk)
                m.refresh_from_db()
                if m.proximo_intento:
                    esperas.append((m.proximo_intento - timezone.now()).total_seconds())
        self.assertEqual((m.estado, m.error, m.intentos), (EstadoEntrega.FALLIDO, "caído", 3))
        self.assertGreater(esperas[1], esperas[0])
        self.assertIsNone(m.proximo_intento)

    def test_falla_definitiva_no_reintenta(self):
        m = self.en_cola()
        CanalDoble.guion = [canales.ResultadoEnvio.definitivo("bloqueado")]
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.error, m.intentos), (EstadoEntrega.FALLIDO, "bloqueado", 1))
        self.assertEqual(mantenimiento.barrer()["mensajes"], 0)

    def test_reintentar_a_mano_olvida_el_id_viejo(self):
        m = self.en_cola()
        CanalDoble.guion = [canales.ResultadoEnvio.definitivo("bloqueado")]
        salida.enviar(m.pk)
        m.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            servicios.reintentar(self.ana, m)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos), (EstadoEntrega.ENVIADO, 1))

    def test_doble_clic_en_reintentar_no_suelta_el_envio_en_vuelo(self):
        """Consejo 0.14.0, 2026-11-25 (último tramo): el UPDATE de `reintentar` no estaba condicionado a FALLIDO; el
        segundo clic, con el mensaje leído «fallido» antes del primero, le quitaba el reclamo al envío en vuelo y lo
        echaba a andar otra vez: salía dos veces."""
        m = self.en_cola()
        CanalDoble.guion = [canales.ResultadoEnvio.definitivo("bloqueado")]
        salida.enviar(m.pk)
        primero, segundo = Mensaje.objects.get(pk=m.pk), Mensaje.objects.get(pk=m.pk)
        servicios.reintentar(self.ana, primero)
        en_vuelo = timezone.now()
        Mensaje.objects.filter(pk=m.pk).update(enviando_desde=en_vuelo)  # el envío del primer clic ya reclamó
        clave = Mensaje.objects.get(pk=m.pk).clave_envio
        with self.captureOnCommitCallbacks(execute=False) as despachos:
            servicios.reintentar(self.ana, segundo)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.enviando_desde, m.clave_envio), (EstadoEntrega.EN_COLA, en_vuelo, clave))
        self.assertEqual(despachos, [], "el segundo clic no programa otro envío")

    def test_no_se_reintenta_lo_que_no_fallo(self):
        m = self.en_cola()
        with self.assertRaises(ValidationError):
            servicios.reintentar(self.ana, m)

    def test_un_canal_desinstalado_falla_sin_reintentos(self):
        m = self.en_cola()
        Bandeja.objects.filter(pk=self.bandeja.pk).update(canal="ya_no_existe")
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("ya_no_existe", m.error)

    def test_un_id_repetido_del_canal_no_truena(self):
        m = self.en_cola()
        salida.enviar(m.pk)
        m2 = servicios.responder(self.ana, m.conversacion, "Otro")
        CanalDoble.guion = [canales.ResultadoEnvio.enviado(f"ext-{m.pk}")]
        salida.enviar(m2.pk)
        m2.refresh_from_db()
        self.assertEqual(m2.estado, EstadoEntrega.FALLIDO)
        self.assertIn("repetido", m2.error)


class OrdenDeSalidaTests(Base):
    """Límite de PROJECT_STATUS (un reintento con espera desordenaba): si A falla y espera, B, posterior en la misma
    conversación, no sale antes; cuando A sale o falla para siempre, B sigue sin esperar al barrido."""

    def setUp(self):
        super().setUp()
        self.c = self.conversacion()

    def saliente(self, texto, conversacion=None):
        with self.captureOnCommitCallbacks(execute=False):
            return salida.crear_saliente(conversacion or self.c, cuerpo=texto)

    def vencer(self, m):
        Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now() - timedelta(seconds=1))

    def a_en_espera(self):
        a = self.saliente("A")
        CanalDoble.guion = [canales.ResultadoEnvio.reintentar("429", espera_segundos=600)]
        salida.enviar(a.pk)
        return a

    def estados(self, *mensajes):
        return [Mensaje.objects.get(pk=m.pk).estado for m in mensajes]

    def test_b_no_sale_mientras_a_espera_su_reintento(self):
        a = self.a_en_espera()
        b = self.saliente("B")
        self.assertIsNone(salida.enviar(b.pk))
        self.assertEqual(mantenimiento.barrer()["mensajes"], 0, "B no cuenta: no podría reclamarse")
        self.assertEqual(self.estados(a, b), [EstadoEntrega.EN_COLA, EstadoEntrega.EN_COLA])
        self.assertEqual(Mensaje.objects.get(pk=b.pk).intentos, 0)
        self.assertEqual(CanalDoble.enviados, [])

    def test_cuando_a_sale_b_sale_detras(self):
        a = self.a_en_espera()
        b = self.saliente("B")
        salida.enviar(b.pk)
        self.vencer(a)
        with self.captureOnCommitCallbacks(execute=True):
            salida.enviar(a.pk)
        self.assertEqual(self.estados(a, b), [EstadoEntrega.ENVIADO, EstadoEntrega.ENVIADO])
        self.assertEqual([m.pk for m in CanalDoble.enviados], [a.pk, b.pk])

    def test_cuando_a_falla_para_siempre_b_sale(self):
        a = self.a_en_espera()
        b = self.saliente("B")
        self.vencer(a)
        CanalDoble.guion = [canales.ResultadoEnvio.definitivo("bloqueado")]
        with self.captureOnCommitCallbacks(execute=True):
            salida.enviar(a.pk)
        self.assertEqual(self.estados(a, b), [EstadoEntrega.FALLIDO, EstadoEntrega.ENVIADO])

    def test_al_agotar_intentos_b_sale(self):
        a = self.a_en_espera()
        b = self.saliente("B")
        Mensaje.objects.filter(pk=a.pk).update(intentos=salida.intentos_max() - 1)
        self.vencer(a)
        CanalDoble.guion = [canales.ResultadoEnvio.reintentar("429")]
        with self.captureOnCommitCallbacks(execute=True):
            salida.enviar(a.pk)
        self.assertEqual(self.estados(a, b), [EstadoEntrega.FALLIDO, EstadoEntrega.ENVIADO])

    def test_si_se_pierde_el_relevo_el_barrido_manda_a_b(self):
        a = self.a_en_espera()
        b = self.saliente("B")
        self.vencer(a)
        salida.enviar(a.pk)  # sin correr lo de al confirmar: como un proceso que murió tras enviar
        self.assertEqual(self.estados(b), [EstadoEntrega.EN_COLA])
        self.assertEqual(mantenimiento.barrer()["mensajes"], 1)
        self.assertEqual(self.estados(b), [EstadoEntrega.ENVIADO])

    def test_otra_conversacion_no_se_frena(self):
        self.a_en_espera()
        ajena = self.saliente("C", conversacion=self.conversacion("persona-2"))
        salida.enviar(ajena.pk)
        self.assertEqual(self.estados(ajena), [EstadoEntrega.ENVIADO])

    def test_lo_ligado_por_eco_no_se_reenvia_ni_frena(self):
        """Consejo, tercera ronda: «en cola» con `proximo_intento` nulo e `id_externo` es lo ligado por eco (el proveedor ya
        lo tiene, falta el acuse). No se reenvía por el barrido ni por el relevo, y el siguiente de su conversación sale."""
        a = self.saliente("A")
        Mensaje.objects.filter(pk=a.pk).update(proximo_intento=None, id_externo="wamid.eco", intentos=1)
        b = self.saliente("B")
        with mock.patch.object(salida, "_despachar_envio") as despachar:
            salida._siguiente(self.c.pk)
            despachar.assert_called_once_with(b.pk, self.c.pk)
        self.assertEqual(mantenimiento.barrer()["mensajes"], 1)
        self.assertEqual(self.estados(a, b), [EstadoEntrega.EN_COLA, EstadoEntrega.ENVIADO])
        self.assertEqual([m.cuerpo for m in CanalDoble.enviados], ["B"])
        self.assertIsNone(salida.enviar(a.pk))
        Mensaje.objects.filter(pk=a.pk).update(id_externo=None)
        self.assertIsNone(salida.enviar(a.pk), "en cola con nulo tampoco se reclama sin id_externo")

    def test_el_relevo_no_despacha_lo_que_el_reclamo_rechazaria(self):
        """Consejo: `_siguiente` despachaba al siguiente aunque otro trabajo lo estuviera mandando o tuviera delante uno
        en cola; ahora usa el mismo predicado que `_reclamar`."""
        a, b = self.saliente("A"), self.saliente("B")
        with mock.patch.object(salida, "_despachar_envio") as despachar:
            salida._siguiente(self.c.pk)
            despachar.assert_called_once_with(a.pk, self.c.pk)
            despachar.reset_mock()
            Mensaje.objects.filter(pk=a.pk).update(enviando_desde=timezone.now())
            salida._siguiente(self.c.pk)
            despachar.assert_not_called()
        self.assertIsNone(salida.enviar(b.pk))

    def test_el_reclamo_solo_toma_salientes(self):
        raro = Mensaje.objects.create(bandeja=self.bandeja, conversacion=self.c, direccion=Direccion.ENTRANTE,
                                      estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now(), cuerpo="x")  # fmt: skip
        self.assertIsNone(salida.enviar(raro.pk))
        self.assertEqual(CanalDoble.enviados, [])

    def test_notas_entrantes_y_enviados_no_frenan(self):
        servicios.anotar(self.ana, self.c, "nota")
        Mensaje.objects.create(bandeja=self.bandeja, conversacion=self.c, direccion=Direccion.ENTRANTE, cuerpo="hola")
        hecho = self.saliente("A")
        salida.enviar(hecho.pk)
        b = self.saliente("B")
        salida.enviar(b.pk)
        self.assertEqual(self.estados(hecho, b), [EstadoEntrega.ENVIADO, EstadoEntrega.ENVIADO])


@override_settings(ROOT_URLCONF="tests.bandeja_urls", DJANGOM=AJUSTES)
class RelevoEnLineaTests(TransactionTestCase):
    """Consejo sobre el relevo: en línea (sin worker), cada saliente que sale despachaba al siguiente desde su propio
    `on_commit`, que fuera de una transacción corre en el acto. Con cientos en cola tras una caída del canal, la cadena
    avanzar → _siguiente → enviar → avanzar crecía la pila hasta RecursionError."""

    def setUp(self):
        canales.registrar(CanalDoble)
        self.addCleanup(canales.quitar, CanalDoble.slug)
        CanalDoble.enviados, CanalDoble.guion = [], []
        bandeja = Bandeja.objects.create(nombre="Ventas", canal="doble", credencial="doble")
        identidad = IdentidadDeCanal.objects.create(bandeja=bandeja, id_externo="p")
        self.c = Conversacion.objects.create(bandeja=bandeja, identidad=identidad)
        Mensaje.objects.bulk_create(
            Mensaje(bandeja=bandeja, conversacion=self.c, direccion=Direccion.SALIENTE, cuerpo=f"m{i}",
                    estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now())  # fmt: skip
            for i in range(300)
        )

    def test_si_el_relevo_de_una_conversacion_truena_sigue_con_las_demas(self):
        """Consejo, ronda 4: una excepción al despachar en una conversación tiraba, por el `finally`, las demás pendientes."""
        otra = Conversacion.objects.create(bandeja=self.c.bandeja, identidad=IdentidadDeCanal.objects.create(
            bandeja=self.c.bandeja, id_externo="q"))  # fmt: skip
        Mensaje.objects.create(bandeja=self.c.bandeja, conversacion=otra, direccion=Direccion.SALIENTE, cuerpo="otra",
                               estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now())  # fmt: skip
        real = salida._despachar_envio

        def despachar(mensaje_id, conversacion_id):
            if conversacion_id == self.c.pk:
                salida._siguiente(otra.pk)  # anidada: solo la deja pendiente en el bucle de afuera
                raise RuntimeError("cola caída")
            real(mensaje_id, conversacion_id)

        with mock.patch.object(salida, "_despachar_envio", side_effect=despachar), \
                self.assertLogs("djangom.bandeja.salida", "ERROR"):
            salida._siguiente(self.c.pk)
        self.assertEqual([m.cuerpo for m in CanalDoble.enviados], ["otra"])

    def test_trescientos_en_cola_salen_en_orden_sin_recursion(self):
        primero = Mensaje.objects.filter(conversacion=self.c).order_by("pk").first()
        salida.enviar(primero.pk)
        self.assertEqual(Mensaje.objects.filter(conversacion=self.c, estado=EstadoEntrega.EN_COLA).count(), 0)
        self.assertEqual([m.cuerpo for m in CanalDoble.enviados], [f"m{i}" for i in range(300)])


class CapacidadesTests(Base):
    def de_canal(self, slug, **campos):
        bandeja = Bandeja.objects.create(nombre=slug, canal=slug)
        return self.conversacion(bandeja=bandeja, **campos)

    def test_adjunto_de_tipo_que_no_tiene(self):
        c = self.de_canal("corto", ultimo_entrante_en=timezone.now())
        from django.core.files.uploadedfile import SimpleUploadedFile

        with self.assertRaises(canales.CapacidadAusente):
            servicios.responder(self.ana, c, "", archivos=[SimpleUploadedFile("a.png", PNG)])
        self.assertFalse(Mensaje.objects.exists())

    def test_plantilla_en_canal_sin_plantillas(self):
        c = self.de_canal("corto", ultimo_entrante_en=timezone.now())
        with self.assertRaises(canales.CapacidadAusente):
            servicios.responder(self.ana, c, plantilla={"nombre": "x"})

    def test_iniciar_en_canal_que_no_puede(self):
        bandeja = Bandeja.objects.create(nombre="corto", canal="corto")
        with self.assertRaises(canales.CapacidadAusente):
            servicios.iniciar(self.ana, bandeja, "nuevo", texto="Hola")
        self.assertFalse(IdentidadDeCanal.objects.filter(bandeja=bandeja).exists())

    def test_iniciar_en_canal_que_si(self):
        with self.captureOnCommitCallbacks(execute=True):
            m = servicios.iniciar(self.ana, self.bandeja, "nuevo", texto="Hola", nombre="Nueva")
        self.assertEqual(m.conversacion.identidad.nombre_visible, "Nueva")
        self.assertEqual(CanalDoble.enviados, [m])

    def test_responder_a_en_canal_que_no_puede(self):
        c = self.de_canal("corto", ultimo_entrante_en=timezone.now())
        with self.assertRaises(canales.CapacidadAusente):
            servicios.responder(self.ana, c, "Hola", id_respuesta_a="x")

    def test_limite_de_texto_y_de_bytes(self):
        c = self.conversacion()
        with self.assertRaises(ValidationError):
            servicios.responder(self.ana, c, "x" * 101)
        from django.core.files.uploadedfile import SimpleUploadedFile

        grande = SimpleUploadedFile("a.png", PNG + b"\0" * 3000)
        with self.assertRaises(ValidationError):
            servicios.responder(self.ana, c, "", archivos=[grande])

    def test_varios_adjuntos_si_el_canal_admite_uno(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        archivos = [SimpleUploadedFile("a.png", PNG), SimpleUploadedFile("b.png", PNG)]
        with self.assertRaises(canales.CapacidadAusente):
            servicios.responder(self.ana, self.conversacion(), "", archivos=archivos)

    def test_ventana_cerrada_sin_plantilla(self):
        hace_rato = timezone.now() - timedelta(hours=3)
        c = self.de_canal("corto", ultimo_entrante_en=hace_rato)
        opciones = servicios.opciones_de_envio(c)
        self.assertFalse(opciones["ventana"]["abierta"])
        self.assertFalse(opciones["puede_escribir"])
        with self.assertRaises(ValidationError) as hecho:
            servicios.responder(self.ana, c, "Hola")
        self.assertEqual(hecho.exception.code, "ventana")

    def test_ventana_abierta_viene_de_capacidades(self):
        c = self.de_canal("corto", ultimo_entrante_en=timezone.now())
        opciones = servicios.opciones_de_envio(c)
        self.assertTrue(opciones["ventana"]["abierta"])
        self.assertIsNotNone(opciones["ventana"]["cierra_en"])

    def test_ventana_cerrada_con_plantilla_si_sale(self):
        c = self.de_canal("con_plantilla", ultimo_entrante_en=timezone.now() - timedelta(hours=3))
        self.assertTrue(servicios.opciones_de_envio(c)["ventana"]["requiere_plantilla"])
        with self.assertRaises(ValidationError):
            servicios.responder(self.ana, c, "Hola")
        m = servicios.responder(self.ana, c, plantilla={"nombre": "saludo"})
        self.assertEqual((m.tipo, m.plantilla), ("plantilla", {"nombre": "saludo"}))

    def test_canal_sin_plazo_nunca_cierra(self):
        c = self.conversacion(ultimo_entrante_en=timezone.now() - timedelta(days=400))
        self.assertTrue(servicios.opciones_de_envio(c)["ventana"]["abierta"])

    def test_el_nucleo_no_codifica_un_plazo(self):
        from pathlib import Path

        from djangom import bandeja

        raiz = Path(bandeja.__file__).parent
        for nombre in ("entrada.py", "salida.py", "servicios.py", "canales.py", "vistas.py", "acciones.py"):
            self.assertNotIn("24", (raiz / nombre).read_text(), nombre)

    def test_registro(self):
        with self.assertRaises(ImproperlyConfigured):
            canales.registrar(type("SinSlug", (canales.Canal,), {}))
        with self.assertRaises(ImproperlyConfigured):
            canales.registrar(type("Otro", (canales.Canal,), {"slug": "doble"}))
        with self.assertRaises(canales.CanalDesconocido):
            canales.obtener("nadie")

    def test_config_rechaza_secretos(self):
        with self.assertRaises(ValidationError):
            servicios.crear_bandeja(self.jefe, nombre="X", canal="doble", config={"api_key": "abc"})

    def test_credenciales_por_funcion(self):
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_CREDENCIALES": lambda b: {"de": b.nombre}}):
            self.assertEqual(canales.credenciales_de(self.bandeja), {"de": "Ventas"})
        self.assertEqual(canales.credenciales_de(Bandeja(nombre="X", canal="doble")), {})


class AdjuntosTests(Base):
    def test_se_baja_y_queda_en_adjuntos(self):
        CanalDoble.archivos = {"media-1": PNG}
        self.postear(entrante(tipo="imagen", cuerpo="", adjuntos=[{"id_externo": "media-1", "mime": "image/png"}]),
                     id_evento="e1")  # fmt: skip
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.adjunto.mime), (EstadoAdjunto.LISTO, "image/png"))
        self.assertEqual(fila.adjunto.objeto, fila.mensaje)

    def test_contenido_que_no_corresponde_queda_rechazado_con_motivo(self):
        CanalDoble.archivos = {"media-1": b"MZ esto es un ejecutable"}
        self.postear(entrante(adjuntos=[{"id_externo": "media-1", "nombre": "foto.png", "mime": "image/png"}]),
                     id_evento="e1")  # fmt: skip
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.estado, EstadoAdjunto.RECHAZADO)
        self.assertTrue(fila.error)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_falla_de_red_reintenta_y_al_final_falla(self):
        CanalDoble.archivos = {"media-1": ConnectionError("caducó")}
        with self.assertLogs("djangom.bandeja.salida", "ERROR"):
            self.postear(entrante(adjuntos=[{"id_externo": "media-1", "mime": "image/png"}]), id_evento="e1")
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.intentos), (EstadoAdjunto.PENDIENTE, 1))
        Mensaje.objects.update(creado=timezone.now() - timedelta(hours=1))
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_ADJUNTO_INTENTOS": 2}), self.assertLogs(
            "djangom.bandeja.salida", "ERROR"
        ):
            self.assertEqual(mantenimiento.barrer()["adjuntos"], 1)
        fila.refresh_from_db()
        self.assertEqual(fila.estado, EstadoAdjunto.FALLIDO)
        self.assertIn("caducó", fila.error)

    def test_saliente_con_adjunto(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        c = self.conversacion()
        with self.captureOnCommitCallbacks(execute=True):
            m = servicios.responder(self.ana, c, "Mira", archivos=[SimpleUploadedFile("a.png", PNG)])
        self.assertEqual(m.tipo, "imagen")
        from djangom.adjuntos.servicios import adjuntos_de

        self.assertEqual(adjuntos_de(m).count(), 1)


class MantenimientoTests(Base):
    def test_barrer_recoge_el_evento_cuyo_encolado_se_perdio(self):
        evento = EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="perdido",
                                               crudo=b'{"entradas": [{"id_externo": "m1", "id_identidad": "p"}]}',
                                               recibido_en=timezone.now() - timedelta(hours=1))  # fmt: skip
        self.assertEqual(mantenimiento.barrer()["eventos"], 1)
        evento.refresh_from_db()
        self.assertIsNotNone(evento.procesado_en)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_no_toca_lo_recien_recibido(self):
        EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="nuevo", crudo=b"{}")
        self.assertEqual(mantenimiento.barrer()["eventos"], 0)

    def test_deja_de_reintentar_un_evento_envenenado_pero_a_mano_se_puede(self):
        evento = EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="malo", crudo=b'{"explota": true}',
                                               intentos=6, proximo_intento=timezone.now())  # fmt: skip
        self.assertEqual(mantenimiento.barrer()["eventos"], 0)
        with self.assertLogs("djangom.bandeja.entrada", "ERROR"), self.captureOnCommitCallbacks(execute=True):
            servicios.reprocesar_evento(self.jefe, evento)
        evento.refresh_from_db()
        self.assertEqual(evento.intentos, 1)

    def test_retencion_borra_lo_procesado_viejo_y_nunca_lo_pendiente(self):
        viejo = timezone.now() - timedelta(days=60)
        EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="a", crudo=b"{}", procesado_en=viejo)
        pendiente = EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="b", crudo=b"{}",
                                                  recibido_en=viejo, intentos=99)  # fmt: skip
        mantenimiento.purgar()
        self.assertEqual(list(EventoEntrante.objects.all()), [pendiente])

    def test_comando(self):
        import io

        salida_ = io.StringIO()
        call_command("bandeja_barrer", stdout=salida_)
        self.assertIn("purgados", salida_.getvalue())


class ColaTests(Base):
    def app(self):
        import procrastinate
        from procrastinate.testing import InMemoryConnector

        conector = InMemoryConnector()
        app = procrastinate.App(connector=conector)
        app.add_tasks_from(tareas.crear_blueprint(), namespace=tareas.NAMESPACE)
        return app, conector

    def test_los_trabajos_se_encolan_una_vez(self):
        app, conector = self.app()
        self.assertTrue(app.periodic_registry.periodic_tasks)
        with app.open():
            tareas.encolar_envio(7, 3, app=app)
            tareas.encolar_envio(7, 3, app=app)
            tareas.encolar_evento(5, app=app)
            tareas.encolar_adjuntos(9, app=app)
        nombres = sorted(j["task_name"] for j in conector.jobs.values())
        self.assertEqual(nombres, sorted([tareas.TAREA_ENVIO, tareas.TAREA_EVENTO, tareas.TAREA_ADJUNTOS]))
        envio = next(j for j in conector.jobs.values() if j["task_name"] == tareas.TAREA_ENVIO)
        self.assertEqual(envio["lock"], f"{tareas.NAMESPACE}:conv:3")

    def test_con_cola_el_webhook_solo_encola(self):
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_EN_LINEA": False}), mock.patch.object(
            tareas, "encolar_evento"
        ) as encolar:
            encolar.__name__ = "encolar_evento"
            self.postear(entrante(), id_evento="e1")
        encolar.assert_called_once()
        self.assertIsNone(EventoEntrante.objects.get().procesado_en)
        self.assertFalse(Mensaje.objects.exists())

    def test_con_cola_caida_corre_en_linea(self):
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_EN_LINEA": False}), mock.patch.object(
            tareas, "encolar_evento", side_effect=OSError("sin base"), __name__="encolar_evento"
        ), self.assertLogs("djangom.bandeja.colas", "ERROR"):  # fmt: skip
            self.postear(entrante(), id_evento="e1")
        self.assertEqual(Mensaje.objects.count(), 1)


class EnLineaTests(SimpleTestCase):
    def test_el_defecto_es_en_linea_salvo_postgres(self):
        with override_settings(DJANGOM={}), mock.patch.object(colas, "connection") as conexion:
            conexion.vendor = "sqlite"
            self.assertTrue(colas.en_linea())
            conexion.vendor = "postgresql"
            self.assertFalse(colas.en_linea())
