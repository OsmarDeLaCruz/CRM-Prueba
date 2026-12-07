"""djangom.acciones: el catálogo, el ejecutor y el alcance de agentes (docs/plataforma.md, fase 1).

Nuevo, sin proyecto de origen (incubación). Lo que cuidan las pruebas viene de la investigación de mercado del
2026-10-29: un agente con permisos amplios convierte un error en pérdida de datos (PocketOS) y un texto de terceros en
fuga (ForcedLeak). Por eso: lo negado también queda en la bitácora, lo ajeno responde «no encontrado», la entrada es
estricta, un agente nunca vuelve a ser «web» y el alcance configurado gana sobre todo lo demás.
"""

import io
import json
import tempfile
import types
from datetime import timedelta
from pathlib import Path

from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones import Efecto, Entrada, accion, paridad, registro
from djangom.acciones.models import CuentaDeServicio, Ejecucion, Evento, Resultado
from djangom.auditoria.bitacora import Evento as EventoDeBitacora
from djangom.auditoria.bitacora import registrar
from djangom.auditoria.models import Registro
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Ficha, Linea

NOMBRES = ("fichas.crear", "fichas.renombrar", "fichas.ver", "fichas.borrar", "fichas.romper", "fichas.mandar")


class CrearIn(Entrada):
    titulo: str
    linea_id: int


class RenombrarIn(Entrada):
    id: int
    titulo: str


class VerIn(Entrada):
    id: int


class Rota(Exception):
    """Una regla de negocio propia del servicio, que no es ValidationError."""


def _registrar_acciones():
    @accion("fichas.crear", permiso="fichas.editar", efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="fichas.creada")
    def crear(usuario, datos):
        """Crea una ficha."""
        if datos.titulo == "prohibido":
            raise ValidationError("Ese título no se puede usar.")
        if datos.titulo == "por-campo":
            raise ValidationError({"titulo": ["Repetido."], "__all__": ["Revisa la ficha."]})
        ficha = Ficha.objects.create(titulo=datos.titulo, linea_id=datos.linea_id, responsable=usuario)
        registrar(ficha, usuario, EventoDeBitacora.CREADO)
        return ficha

    @accion("fichas.renombrar", permiso="fichas.editar", efecto=Efecto.ESCRIBE, entrada=RenombrarIn, modelo=Ficha,
            errores=(Rota,))  # fmt: skip
    def renombrar(usuario, ficha, datos):
        if datos.titulo == "rota":
            raise Rota("No se renombra a «rota».")
        ficha.titulo = datos.titulo
        ficha.save(update_fields=["titulo"])
        return ficha

    @accion("fichas.ver", permiso="fichas.ver", efecto=Efecto.LEE, entrada=VerIn, modelo=Ficha)
    def ver(usuario, ficha, datos):
        return {"titulo": ficha.titulo}

    @accion("fichas.borrar", permiso="fichas.administrar", efecto=Efecto.DESTRUCTIVA, entrada=VerIn, modelo=Ficha)
    def borrar(usuario, ficha, datos):
        ficha.delete()
        return None

    @accion("fichas.romper", permiso="fichas.editar", efecto=Efecto.ESCRIBE)
    def romper(usuario, datos):
        raise RuntimeError("falla inesperada")

    @accion("fichas.mandar", permiso="fichas.editar", efecto=Efecto.ESCRIBE, externa=True)
    def mandar(usuario, datos):
        return "enviado"


class Base(TestCase):
    """Roles: consulta (ver fichas), captura (editar) y jefe (administrar). Cada quien ve solo sus fichas."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("fichas", "Fichas")
        permisos.registrar_rol("consulta", "Consulta", {"fichas": "ver"})
        permisos.registrar_rol("captura", "Captura", {"fichas": "editar"})
        permisos.registrar_rol("jefe", "Jefatura", {"fichas": "administrar"})
        permisos.registrar_alcance(Ficha, permisos.solo_lo_mio("responsable"))
        _registrar_acciones()
        for nombre in NOMBRES:
            cls.addClassCleanup(registro.quitar, nombre)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.captura = cls.usuario("captura", "captura")
        cls.otra = cls.usuario("otra", "captura")
        cls.jefe = cls.usuario("jefe", "jefe")
        cls.linea = Linea.objects.create(nombre="Mostrador")
        cls.mia = Ficha.objects.create(titulo="Mía", linea=cls.linea, responsable=cls.captura)
        cls.ajena = Ficha.objects.create(titulo="Ajena", linea=cls.linea, responsable=cls.otra)

    @classmethod
    def usuario(cls, nombre, rol=None):
        u = User.objects.create_user(nombre)
        if rol:
            permisos.asignar_rol(u, rol)
        return u

    def crear(self, titulo="Nueva", usuario=None, **opciones):
        return acciones.ejecutar("fichas.crear", usuario or self.captura, {"titulo": titulo, "linea_id": self.linea.pk},
                                 **opciones)  # fmt: skip

    def ultima(self) -> Ejecucion:
        return Ejecucion.objects.order_by("-pk").first()


class RegistroTests(SimpleTestCase):
    def registrar(self, nombre="pruebas.algo", **campos):
        campos.setdefault("permiso", "pruebas.ver")
        campos.setdefault("efecto", Efecto.LEE)
        self.addCleanup(registro.quitar, nombre)
        accion(nombre, **campos)(lambda usuario, datos: None)

    def test_nombre_invalido(self):
        for nombre in ("Ventas.Enviar", "enviar", "ventas.", "ventas enviar"):
            with self.subTest(nombre), self.assertRaises(ImproperlyConfigured):
                self.registrar(nombre)

    def test_duplicada(self):
        self.registrar()
        with self.assertRaisesMessage(ImproperlyConfigured, "dos veces"):
            accion("pruebas.algo", permiso="pruebas.ver", efecto=Efecto.LEE)(lambda u, d: None)

    def test_permiso_obligatorio(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "`permiso` es obligatorio"):
            self.registrar(permiso="")

    def test_entrada_estricta_obligatoria(self):
        from pydantic import BaseModel

        class Laxa(BaseModel):
            id: int

        with self.assertRaisesMessage(ImproperlyConfigured, "heredar de djangom.acciones.Entrada"):
            self.registrar(entrada=Laxa)

    def test_modelo_pide_su_pk_en_la_entrada(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "necesita el campo 'id'"):
            self.registrar(modelo=Ficha, entrada=CrearIn)

    def test_esquema_json(self):
        self.registrar(entrada=RenombrarIn)
        esquema = registro.obtener("pruebas.algo").esquema()
        self.assertEqual(set(esquema["properties"]), {"id", "titulo"})
        self.assertFalse(esquema["additionalProperties"])

    def test_desconocida(self):
        with self.assertRaises(acciones.AccionDesconocida):
            registro.obtener("pruebas.nada")


class EjecutarTests(Base):
    def test_crea_con_bitacora_y_evento(self):
        hecho = self.crear()
        ficha = hecho.valor
        self.assertEqual(ficha.titulo, "Nueva")
        self.assertEqual(hecho.salida, {"modelo": "app_prueba.ficha", "id": ficha.pk, "texto": "Nueva"})
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.resultado, ejecucion.via, ejecucion.usuario), (Resultado.OK, "web", self.captura))
        self.assertEqual(ejecucion.datos, {"titulo": "Nueva", "linea_id": self.linea.pk})
        self.assertEqual(ejecucion.object_id, str(ficha.pk))
        evento = Evento.objects.get()
        self.assertEqual(
            (evento.nombre, evento.ejecucion_id, evento.object_id), ("fichas.creada", ejecucion.pk, str(ficha.pk))
        )

    def test_entrada_con_campo_de_mas(self):
        """Un campo que el esquema no conoce es error: un agente no cuela `responsable_id` ni `es_admin`."""
        with self.assertRaises(acciones.EntradaInvalida) as caso:
            acciones.ejecutar(
                "fichas.crear", self.captura, {"titulo": "x", "linea_id": self.linea.pk, "responsable_id": 1}
            )
        self.assertEqual(caso.exception.errores[0]["campo"], "responsable_id")
        self.assertFalse(Ficha.objects.filter(titulo="x").exists())
        self.assertEqual(self.ultima().resultado, Resultado.INVALIDA)

    def test_sin_permiso_queda_en_la_bitacora(self):
        with self.assertRaises(acciones.SinPermiso):
            self.crear(usuario=self.consulta)
        ejecucion = self.ultima()
        self.assertEqual((ejecucion.resultado, ejecucion.usuario), (Resultado.NEGADA, self.consulta))
        self.assertEqual(ejecucion.datos["titulo"], "Nueva")

    def test_sin_permiso_no_aprende_el_esquema(self):
        with self.assertRaises(acciones.SinPermiso) as caso:
            acciones.ejecutar("fichas.crear", self.consulta, {"cualquier": "cosa"})
        self.assertEqual(caso.exception.errores, [])

    def test_destructiva_anota_lo_que_borro(self):
        propia = Ficha.objects.create(titulo="Borrable", linea=self.linea, responsable=self.jefe)
        hecho = acciones.ejecutar("fichas.borrar", self.jefe, {"id": propia.pk})
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).object_id, str(propia.pk))
        self.assertFalse(Ficha.objects.filter(pk=propia.pk).exists())

    def test_anonimo_no_ejecuta(self):
        from django.contrib.auth.models import AnonymousUser

        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("fichas.ver", AnonymousUser(), {"id": self.mia.pk})

    def test_lo_ajeno_responde_igual_que_lo_inexistente(self):
        """Como en la UI: un agente no puede confirmar que la ficha de otra persona existe."""
        mensajes = []
        for pk in (self.ajena.pk, 999_999):
            with self.assertRaises(acciones.NoEncontrado) as caso:
                acciones.ejecutar("fichas.renombrar", self.captura, {"id": pk, "titulo": "Robada"})
            mensajes.append(caso.exception.mensaje.replace(str(pk), "N"))
            self.assertEqual(self.ultima().resultado, Resultado.NO_ENCONTRADO)
        self.assertEqual(mensajes[0], mensajes[1])
        self.ajena.refresh_from_db()
        self.assertEqual(self.ajena.titulo, "Ajena")

    def test_regla_de_negocio_revierte(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ese título no se puede usar."):
            self.crear("prohibido")
        self.assertFalse(Ficha.objects.filter(titulo="prohibido").exists())
        self.assertEqual(self.ultima().resultado, Resultado.RECHAZADA)
        self.assertFalse(Evento.objects.exists())

    def test_regla_de_negocio_por_campo(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.crear("por-campo")
        self.assertEqual(
            caso.exception.errores,
            [{"campo": "titulo", "mensaje": "Repetido."}, {"campo": "", "mensaje": "Revisa la ficha."}],
        )

    def test_lectura_no_guarda_su_salida(self):
        hecho = acciones.ejecutar("fichas.ver", self.captura, {"id": self.mia.pk})
        self.assertEqual(hecho.salida, {"titulo": "Mía"})
        self.assertIsNone(Ejecucion.objects.get(pk=hecho.ejecucion).salida)

    def test_error_propio_del_servicio(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No se renombra"):
            acciones.ejecutar("fichas.renombrar", self.captura, {"id": self.mia.pk, "titulo": "rota"})

    def test_falla_inesperada_se_anota_y_sube(self):
        with self.assertRaisesMessage(RuntimeError, "falla inesperada"):
            acciones.ejecutar("fichas.romper", self.captura)
        ejecucion = self.ultima()
        self.assertEqual(ejecucion.resultado, Resultado.ERROR)
        self.assertIn("RuntimeError", ejecucion.motivo)

    def test_accion_desconocida_queda_anotada(self):
        with self.assertRaises(acciones.AccionDesconocida):
            acciones.ejecutar("fichas.inventada", self.captura, {}, via="mcp")
        self.assertEqual((self.ultima().accion, self.ultima().via), ("fichas.inventada", "mcp"))

    def test_la_bitacora_del_objeto_sabe_por_donde_llego(self):
        hecho = self.crear(via="cli", token_id="tok-1")
        registro_ = Registro.objects.get(object_id=str(hecho.valor.pk))
        self.assertEqual((registro_.via, registro_.token_id), ("cli", "tok-1"))

    def test_lectura(self):
        hecho = acciones.ejecutar("fichas.ver", self.captura, {"id": self.mia.pk})
        self.assertEqual(hecho.salida, {"titulo": "Mía"})
        with self.assertRaises(acciones.NoEncontrado):  # la consulta solo ve las fichas de las que es responsable
            acciones.ejecutar("fichas.ver", self.consulta, {"id": self.mia.pk})


class SimularTests(Base):
    def test_no_deja_nada(self):
        hecho = self.crear("Simulada", simular=True)
        self.assertTrue(hecho.simulada)
        self.assertEqual(hecho.salida["texto"], "Simulada")
        self.assertFalse(Ficha.objects.filter(titulo="Simulada").exists())
        self.assertFalse(Evento.objects.exists())
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).resultado, Resultado.SIMULADA)

    def test_externa_no_se_simula(self):
        with self.assertRaises(acciones.NoSimulable):
            acciones.ejecutar("fichas.mandar", self.captura, simular=True)


class IdempotenciaTests(Base):
    def test_repetir_la_clave_no_repite_la_operacion(self):
        primero = self.crear(clave_idempotencia="k1")
        segundo = self.crear(clave_idempotencia="k1")
        self.assertTrue(segundo.repetida)
        self.assertEqual(segundo.salida, primero.salida)
        self.assertEqual(Ficha.objects.filter(titulo="Nueva").count(), 1)

    def test_un_texto_largo_se_guarda_como_huella(self):
        largo = "x" * 5000
        hecho = self.crear(largo[:80], clave_idempotencia="k3")  # 80: Ficha.titulo; Postgres no trunca como SQLite
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual(ejecucion.datos["titulo"], "x" * 80)
        with self.assertRaises(acciones.EntradaInvalida):  # un dict anidado con texto largo también se compacta
            acciones.ejecutar("fichas.crear", self.captura, {"titulo": largo, "linea_id": "no"})
        self.assertTrue(self.ultima().datos["titulo"].startswith("sha256:"))

    def test_clave_demasiado_larga(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.crear(clave_idempotencia="k" * 101)

    def test_la_lectura_ignora_la_clave(self):
        primero = acciones.ejecutar("fichas.ver", self.captura, {"id": self.mia.pk}, clave_idempotencia="l1")
        segundo = acciones.ejecutar("fichas.ver", self.captura, {"id": self.mia.pk}, clave_idempotencia="l1")
        self.assertEqual((segundo.salida, segundo.repetida), (primero.salida, False))

    def test_misma_clave_otros_datos(self):
        self.crear(clave_idempotencia="k1")
        with self.assertRaises(acciones.ClaveEnConflicto):
            self.crear("Otra", clave_idempotencia="k1")

    def test_la_clave_es_por_usuario(self):
        self.crear(clave_idempotencia="k1")
        self.crear(usuario=self.otra, clave_idempotencia="k1")
        self.assertEqual(Ficha.objects.filter(titulo="Nueva").count(), 2)

    def test_un_fallo_no_gasta_la_clave(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.crear("prohibido", clave_idempotencia="k2")
        self.assertFalse(self.crear("prohibido-no", clave_idempotencia="k2").repetida)


class ReservaTests(Base):
    """Dos llamadas simultáneas con la misma clave: la segunda no corre la función (un correo no sale dos veces)."""

    def reservar(self, clave="k9", hace_minutos=0, titulo="Nueva"):
        return Ejecucion.objects.create(
            accion="fichas.crear", usuario=self.captura, via="mcp", resultado=Resultado.EN_CURSO,
            datos={"titulo": titulo, "linea_id": self.linea.pk}, clave_idempotencia=clave,
            fecha=timezone.now() - timedelta(minutes=hace_minutos),
        )  # fmt: skip

    def test_otra_en_curso_no_corre(self):
        self.reservar()
        with self.assertRaises(acciones.EnCurso):
            self.crear(clave_idempotencia="k9")
        self.assertFalse(Ficha.objects.filter(titulo="Nueva").exists())

    def test_misma_clave_en_curso_con_otros_datos(self):
        self.reservar(titulo="Otra")
        with self.assertRaises(acciones.ClaveEnConflicto):
            self.crear(clave_idempotencia="k9")

    def test_reserva_vencida_se_toma(self):
        vieja = self.reservar(hace_minutos=30)
        self.crear(clave_idempotencia="k9")
        vieja.refresh_from_db()
        self.assertEqual(vieja.resultado, Resultado.ERROR)
        self.assertEqual(Ficha.objects.filter(titulo="Nueva").count(), 1)

    def test_una_sola_fila_por_llamada(self):
        hecho = self.crear(clave_idempotencia="k10")
        filas = Ejecucion.objects.filter(clave_idempotencia="k10")
        self.assertEqual([(f.pk, f.resultado) for f in filas], [(hecho.ejecucion, Resultado.OK)])

    def test_el_fallo_cierra_la_reserva(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.crear("prohibido", clave_idempotencia="k11")
        self.assertEqual(Ejecucion.objects.get(clave_idempotencia="k11").resultado, Resultado.RECHAZADA)


class RepetidaTests(Base):
    def test_sin_evento_y_marcada(self):
        nombre = "fichas.reenviar"
        self.addCleanup(registro.quitar, nombre)

        @accion(nombre, permiso="fichas.editar", efecto=Efecto.ESCRIBE, evento="fichas.reenviada")
        def reenviar(usuario, datos):
            return acciones.Repetida({"ya": True}, motivo="El servicio ya lo había registrado.")

        hecho = acciones.ejecutar(nombre, self.captura)
        self.assertTrue(hecho.repetida)
        self.assertEqual(hecho.salida, {"ya": True})
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.resultado, ejecucion.motivo), (Resultado.OK, "El servicio ya lo había registrado."))
        self.assertFalse(Evento.objects.exists())


class LoteTests(Base):
    def test_todo(self):
        hechos = acciones.lote(
            [("fichas.crear", {"titulo": "A", "linea_id": self.linea.pk}),
             ("fichas.renombrar", {"id": self.mia.pk, "titulo": "Mía 2"})],
            self.captura,
        )  # fmt: skip
        self.assertEqual(len(hechos), 2)
        lotes = set(Ejecucion.objects.filter(resultado=Resultado.OK).values_list("lote", flat=True))
        self.assertEqual(len(lotes), 1)
        self.assertNotEqual(lotes, {""})

    def test_nada_si_un_paso_falla(self):
        with self.assertRaises(acciones.NoEncontrado):
            acciones.lote(
                [("fichas.crear", {"titulo": "A", "linea_id": self.linea.pk}),
                 ("fichas.renombrar", {"id": self.ajena.pk, "titulo": "x"})],
                self.captura,
            )  # fmt: skip
        self.assertFalse(Ficha.objects.filter(titulo="A").exists())
        ejecucion = Ejecucion.objects.get()
        self.assertEqual((ejecucion.accion, ejecucion.resultado), ("fichas.renombrar", Resultado.NO_ENCONTRADO))
        self.assertIn("Paso 2 de 2", ejecucion.motivo)

    def test_simulado_con_paso_externo_no_corre(self):
        with self.assertRaises(acciones.NoSimulable):
            acciones.lote(
                [("fichas.crear", {"titulo": "A", "linea_id": self.linea.pk}), ("fichas.mandar", None)],
                self.captura, simular=True,
            )  # fmt: skip
        self.assertFalse(Ficha.objects.filter(titulo="A").exists())

    def test_simulado(self):
        hechos = acciones.lote(
            [("fichas.crear", {"titulo": "A", "linea_id": self.linea.pk})], self.captura, simular=True
        )
        self.assertTrue(hechos[0].simulada)
        self.assertFalse(Ficha.objects.filter(titulo="A").exists())


class AlcanceTests(Base):
    CERRADO = {"ACCIONES_AGENTES": {"ver": ["fichas.*"], "mover": ["fichas.crear"]}}

    def test_abierto_mientras_se_construye(self):
        self.crear(via="mcp")
        acciones.ejecutar("fichas.borrar", self.jefe, {"id": Ficha.objects.create(
            titulo="J", linea=self.linea, responsable=self.jefe).pk}, via="mcp")  # fmt: skip

    @override_settings(DJANGOM=CERRADO)
    def test_configurado_niega_lo_que_no_aparece(self):
        self.crear(via="mcp")
        with self.assertRaises(acciones.FueraDeAlcance):
            acciones.ejecutar("fichas.renombrar", self.captura, {"id": self.mia.pk, "titulo": "x"}, via="mcp")
        self.assertEqual(self.ultima().resultado, Resultado.NEGADA)
        acciones.ejecutar("fichas.ver", self.captura, {"id": self.mia.pk}, via="mcp")

    @override_settings(DJANGOM=CERRADO)
    def test_la_pantalla_no_pasa_por_el_alcance(self):
        acciones.ejecutar("fichas.renombrar", self.captura, {"id": self.mia.pk, "titulo": "Por la UI"})

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "negar": ["fichas.borrar"]}})
    def test_negar_gana(self):
        with self.assertRaisesMessage(acciones.FueraDeAlcance, "negada para agentes"):
            acciones.ejecutar("fichas.borrar", self.jefe, {"id": self.mia.pk}, via="cli")

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "efectos": ["lee", "escribe"]}})
    def test_efectos(self):
        with self.assertRaisesMessage(acciones.FueraDeAlcance, "'destructiva'"):
            acciones.ejecutar("fichas.borrar", self.jefe, {"id": self.mia.pk}, via="asistente")

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"],
                                                     "por_via": {"automatizacion": {"mover": []}}}})  # fmt: skip
    def test_por_via(self):
        self.crear(via="mcp")
        with self.assertRaises(acciones.FueraDeAlcance):
            self.crear(via="automatizacion")

    def test_el_alcance_no_amplia_el_rol(self):
        with override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"]}}):
            with self.assertRaises(acciones.SinPermiso):
                acciones.ejecutar("fichas.borrar", self.captura, {"id": self.mia.pk}, via="mcp")

    def test_configuracion_invalida(self):
        for cfg in ({"ver": "fichas.*"}, {"leer": ["*"]}, {"efectos": ["borrar"]}, {"por_via": {"web": {}}},
                    {"por_via": {"mcp": {"por_via": {}}}}):  # fmt: skip
            with self.subTest(cfg), override_settings(DJANGOM={"ACCIONES_AGENTES": cfg}):
                with self.assertRaises(ImproperlyConfigured):
                    self.crear(via="mcp")

    @override_settings(DJANGOM=CERRADO)
    def test_catalogo_por_usuario_y_via(self):
        with contexto.usar(via="mcp"):
            nombres = {a.nombre for a in acciones.catalogo(self.captura)}
        self.assertEqual(nombres, {"fichas.crear", "fichas.ver"})
        nombres_web = {a.nombre for a in acciones.catalogo(self.consulta)}
        # La cuenta propia (djangom.web) la ve cualquier persona con sesión, sin rol.
        self.assertEqual(nombres_web, {"fichas.ver", "web.cambiar_contrasena", "web.guardar_mis_datos"})


class ContextoTests(SimpleTestCase):
    def test_por_defecto_web(self):
        self.assertEqual(contexto.actual().via, "web")
        self.assertFalse(contexto.actual().es_agente)

    def test_un_agente_no_vuelve_a_ser_persona(self):
        with contexto.usar(via="mcp"), self.assertRaises(PermissionError):
            with contexto.usar(via="web"):
                pass

    def test_via_desconocida(self):
        with self.assertRaises(ValueError), contexto.usar(via="telnet"):
            pass

    def test_contaminado_dura_lo_que_el_bloque(self):
        with contexto.usar(via="asistente"):
            contexto.contaminar()
            self.assertTrue(contexto.actual().contaminado)
        self.assertFalse(contexto.actual().contaminado)


class ContaminadoTests(Base):
    def test_la_accion_que_lee_de_terceros_queda_marcada(self):
        nombre = "fichas.leer_correo"
        self.addCleanup(registro.quitar, nombre)

        @accion(nombre, permiso="fichas.ver", efecto=Efecto.LEE)
        def leer(usuario, datos):
            contexto.contaminar()
            return "texto de un tercero"

        hecho = acciones.ejecutar(nombre, self.captura, via="mcp")
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_queda_en_la_ejecucion(self):
        with contexto.usar(via="asistente"):
            contexto.contaminar()
            hecho = self.crear()
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)


class ComandoTests(Base):
    def correr(self, *argumentos):
        salida = io.StringIO()
        call_command("accion", *argumentos, stdout=salida)
        return salida.getvalue()

    def test_catalogo(self):
        salida = self.correr("catalogo", "--usuario", "consulta")
        self.assertIn("fichas.ver  lee  fichas.ver  v1", salida)
        self.assertNotIn("fichas.crear", salida)

    def test_ejecutar(self):
        salida = self.correr("ejecutar", "fichas.crear", "--usuario", "captura", "--json",
                             "--datos", json.dumps({"titulo": "CLI", "linea_id": self.linea.pk}))  # fmt: skip
        respuesta = json.loads(salida)
        self.assertEqual((respuesta["resultado"], respuesta["salida"]["texto"]), ("ok", "CLI"))
        self.assertEqual(Ejecucion.objects.get(pk=respuesta["ejecucion"]).via, "cli")

    def test_simular(self):
        salida = self.correr("ejecutar", "fichas.crear", "--usuario", "captura", "--simular",
                             "--datos", json.dumps({"titulo": "CLI", "linea_id": self.linea.pk}))  # fmt: skip
        self.assertTrue(salida.startswith("simulada fichas.crear"))
        self.assertFalse(Ficha.objects.filter(titulo="CLI").exists())

    def test_errores(self):
        with self.assertRaisesMessage(CommandError, "negada: Tu rol no permite fichas.crear"):  # antes que el esquema
            self.correr("ejecutar", "fichas.crear", "--usuario", "consulta", "--datos", "{}")
        with self.assertRaisesMessage(CommandError, "invalida: Datos inválidos"):
            self.correr("ejecutar", "fichas.crear", "--usuario", "captura", "--datos", "{}")
        with self.assertRaisesMessage(CommandError, "necesita --usuario"):
            self.correr("ejecutar", "fichas.crear")
        with self.assertRaisesMessage(CommandError, "no es JSON"):
            self.correr("ejecutar", "fichas.crear", "--usuario", "captura", "--datos", "{x")

    def test_esquema(self):
        self.assertEqual(set(json.loads(self.correr("esquema", "fichas.renombrar"))["properties"]), {"id", "titulo"})


class CuentaDeServicioTests(Base):
    def test_sin_contrasena_y_con_rol(self):
        usuario = acciones.crear_cuenta_de_servicio("Recordatorios", "captura", creada_por=self.jefe)
        self.assertEqual(usuario.username, "servicio-recordatorios")
        self.assertFalse(usuario.has_usable_password())
        self.assertEqual(CuentaDeServicio.objects.get(usuario=usuario).creada_por, self.jefe)
        self.assertTrue(permisos.puede(usuario, "fichas.editar"))

    def test_nombre_vacio(self):
        with self.assertRaises(ValueError):
            acciones.crear_cuenta_de_servicio("  ", "captura")


class ParidadTests(Base):
    def modulo_falso(self):
        servicios = types.ModuleType("tests.falso.servicios")

        def crear(): ...
        def recalcular(): ...
        def _interna(): ...

        for funcion in (crear, recalcular, _interna):
            funcion.__module__ = servicios.__name__
            setattr(servicios, funcion.__name__, funcion)
        return servicios

    def test_huecos(self):
        servicios = self.modulo_falso()
        self.assertEqual(paridad.huecos(servicios), ["crear", "recalcular"])
        self.assertEqual(paridad.huecos(servicios, {"recalcular": "interna: la llama crear"}), ["crear"])
        nombre = "falso.crear"
        self.addCleanup(registro.quitar, nombre)
        accion(nombre, permiso="fichas.editar", efecto=Efecto.ESCRIBE, servicio=servicios.crear)(lambda u, d: None)
        self.assertEqual(paridad.huecos(servicios, {"recalcular": "interna"}), [])

    def test_motivo_obligatorio(self):
        with self.assertRaisesMessage(ValueError, "sin motivo"):
            paridad.huecos(self.modulo_falso(), {"recalcular": " "})

    def test_escrituras_directas(self):
        servicios = self.modulo_falso()
        self.addCleanup(registro.quitar, "falso.crear")
        accion("falso.crear", permiso="fichas.editar", efecto=Efecto.ESCRIBE, servicio=servicios.crear)(
            lambda u, d: None
        )
        codigo = (
            "from tests.falso import servicios\n"
            "from tests.falso.servicios import crear as alta\n"
            "def vista(request):\n"
            "    servicios.crear()\n"
            "    servicios.recalcular()\n"
            "    return alta\n"
        )
        with tempfile.TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "vistas.py"
            archivo.write_text(codigo, encoding="utf-8")
            self.assertEqual(
                paridad.escrituras_directas(archivo, servicios), ["vistas.py:4 servicios.crear", "vistas.py:6 alta"]
            )
