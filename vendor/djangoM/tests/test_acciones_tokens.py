"""djangom.acciones, fase 2, 2026-10-31: tokens de agente y alcance propio que se intersecta con el global.

Lo que cuidan las pruebas (docs/plataforma.md, «Seguridad del ejecutor»): el valor de un token no queda en la base
(solo su sha256), un token caducado, revocado o de otra vía no entra, lo ajeno responde «no encontrado», ningún agente
crea tokens y un alcance propio solo angosta lo que permite el CRM.
"""

import hashlib
import io
import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones import Efecto, Entrada, accion, registro, tokens
from djangom.acciones.models import Ejecucion, Resultado, Token
from djangom.permisos import registro as registro_permisos
from tests import test_acciones
from tests.app_prueba.models import Ficha

CERRADO = {"ACCIONES_AGENTES": {"ver": ["fichas.*", "acciones.*"], "mover": ["fichas.crear", "fichas.cobrar*"]}}


class CobrarIn(Entrada):
    monto: Decimal


def _registrar_dinero():
    @accion("fichas.cobrar", permiso="fichas.editar", efecto=Efecto.DINERO, entrada=CobrarIn,
            monto=lambda d: d.monto)  # fmt: skip
    def cobrar(usuario, datos):
        return {"monto": str(datos.monto)}

    @accion("fichas.cobrar_sin_monto", permiso="fichas.editar", efecto=Efecto.DINERO, entrada=CobrarIn)
    def cobrar_sin_monto(usuario, datos):
        return {"monto": str(datos.monto)}


class Base(test_acciones.Base):
    """Las fichas de test_acciones más «persona» (fichas y agentes en editar), una cuenta de servicio y un admin."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("persona", "Persona", {"fichas": "editar", "agentes": "editar"})
        _registrar_dinero()
        for nombre in ("fichas.cobrar", "fichas.cobrar_sin_monto"):
            cls.addClassCleanup(registro.quitar, nombre)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ana = cls.usuario("ana", "persona")
        cls.beto = cls.usuario("beto", "persona")
        cls.admin = User.objects.create_superuser("admin")
        cls.servicio = acciones.crear_cuenta_de_servicio("n8n", "persona")

    def setUp(self):
        cache.clear()

    def token(self, usuario=None, via="rest", **opciones):
        opciones.setdefault("caduca_dias", 30)
        return tokens.crear_token(usuario or self.ana, opciones.pop("nombre", "Prueba"), via=via, **opciones)

    def crear_ficha(self, usuario=None, titulo="Nueva", **opciones):
        return acciones.ejecutar(
            "fichas.crear", usuario or self.ana, {"titulo": titulo, "linea_id": self.linea.pk}, **opciones
        )


class CrearTokenTests(Base):
    def test_el_valor_no_queda_en_la_base(self):
        hecho = acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "n8n", "caduca_dias": 30})
        valor = hecho.valor.valor_en_claro
        token = Token.objects.get()
        self.assertTrue(valor.startswith("dm_") and valor.startswith(token.prefijo))
        self.assertEqual(token.hash, hashlib.sha256(valor.encode()).hexdigest())
        self.assertNotIn(valor, json.dumps([hecho.salida, Ejecucion.objects.get(pk=hecho.ejecucion).datos]))
        campos = [getattr(token, f.attname) for f in Token._meta.fields]
        self.assertNotIn(valor, [str(c) for c in campos])
        self.assertEqual(tokens.autenticar(valor, "rest"), token)

    def test_caducidad_obligatoria_y_con_tope(self):
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x"})
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x", "caduca_dias": 366})

    def test_alcance_invalido(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "llaves desconocidas"):
            acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x", "caduca_dias": 1,
                                                                 "alcance": {"leer": ["*"]}})  # fmt: skip

    def test_alcance_propio_lleva_ver_y_mover(self):
        """Consejo 2026-10-31: un alcance propio sin `ver` o sin `mover` (`{"negar": [...]}`, `{"ver": [...]}`) negaba
        en silencio todo lo de ese lado, porque como en el global lo que no aparece queda negado. Ahora es error de
        configuración al crear el token y al usarlo."""
        for alcance in ({"negar": ["fichas.borrar"]}, {"ver": ["*"]}, {"mover": []}, {}):
            with self.subTest(alcance=alcance):
                with self.assertRaisesMessage(acciones.ReglaDeNegocio, "explícitas"):
                    acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x", "caduca_dias": 1,
                                                                         "alcance": alcance})  # fmt: skip
                with (
                    self.assertRaisesMessage(ImproperlyConfigured, "explícitas"),
                    contexto.usar(via="mcp", alcance=alcance),
                ):
                    pass
        with contexto.usar(via="mcp", alcance={"ver": ["*"], "mover": [], "negar": ["fichas.borrar"]}) as ctx:
            self.assertEqual(len(ctx.alcances), 1)

    def test_ningun_agente_crea_tokens(self):
        for via in ("mcp", "rest", "cli", "asistente", "automatizacion"):
            with self.subTest(via), self.assertRaises(acciones.FueraDeAlcance):
                acciones.ejecutar("acciones.crear_token", self.ana, {"nombre": "x", "caduca_dias": 1}, via=via)
        self.assertFalse(Token.objects.exists())

    def test_para_una_cuenta_de_servicio_solo_quien_administra(self):
        datos = {"nombre": "n8n", "caduca_dias": 7, "usuario_id": self.servicio.pk}
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("acciones.crear_token", self.ana, datos)
        token = acciones.ejecutar("acciones.crear_token", self.admin, datos).valor
        self.assertEqual((token.usuario, token.creado_por), (self.servicio, self.admin))
        with self.assertRaises(acciones.NoEncontrado):  # una persona ajena no es cuenta de servicio
            acciones.ejecutar("acciones.crear_token", self.admin, {**datos, "usuario_id": self.beto.pk})


class AutenticarTests(Base):
    def test_caducado(self):
        token, valor = self.token()
        Token.objects.filter(pk=token.pk).update(caduca_en=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(acciones.TokenInvalido):
            tokens.autenticar(valor, "rest")

    def test_revocado(self):
        token, valor = self.token()
        acciones.ejecutar("acciones.revocar_token", self.ana, {"id": token.pk})
        with self.assertRaises(acciones.TokenInvalido):
            tokens.autenticar(valor, "rest")

    def test_de_otra_via_o_inexistente_o_usuario_inactivo(self):
        token, valor = self.token(via="cli")
        for intento in (lambda: tokens.autenticar(valor, "rest"), lambda: tokens.autenticar(valor + "x", "cli"),
                        lambda: tokens.autenticar("cualquier-cosa", "cli")):  # fmt: skip
            with self.assertRaises(acciones.TokenInvalido):
                intento()
        User.objects.filter(pk=self.ana.pk).update(is_active=False)
        with self.assertRaises(acciones.TokenInvalido):
            tokens.autenticar(valor, "cli")

    def test_anota_el_ultimo_uso(self):
        token, valor = self.token()
        tokens.autenticar(valor, "rest")
        token.refresh_from_db()
        self.assertIsNotNone(token.ultimo_uso)


class AjenoTests(Base):
    def test_revocar_ajeno_es_no_encontrado(self):
        token, _ = self.token(self.beto)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("acciones.revocar_token", self.ana, {"id": token.pk})
        self.assertTrue(Token.objects.get(pk=token.pk).vigente)
        acciones.ejecutar("acciones.revocar_token", self.admin, {"id": token.pk})
        self.assertFalse(Token.objects.get(pk=token.pk).vigente)

    def test_listar_solo_los_propios(self):
        self.token(self.ana, nombre="mío")
        self.token(self.beto, nombre="de beto")
        propios = acciones.ejecutar("acciones.tokens", self.ana).salida["tokens"]
        self.assertEqual([t["nombre"] for t in propios], ["mío"])
        self.assertNotIn("hash", propios[0])
        todos = acciones.ejecutar("acciones.tokens", self.admin).salida["tokens"]
        self.assertEqual(len(todos), 2)


class InterseccionTests(Base):
    def test_el_token_angosta_aunque_el_global_este_abierto(self):
        token, _ = self.token(alcance={"ver": ["fichas.*"], "mover": []})
        with tokens.usar_token(token), self.assertRaisesMessage(acciones.FueraDeAlcance, "este token"):
            self.crear_ficha()
        self.assertEqual(Ejecucion.objects.order_by("-pk").first().token_id, str(token.pk))

    @override_settings(DJANGOM=CERRADO)
    def test_el_token_no_amplia_el_global(self):
        token, _ = self.token(alcance={"ver": ["*"], "mover": ["*"]})
        with tokens.usar_token(token):
            self.crear_ficha()
            with self.assertRaisesMessage(acciones.FueraDeAlcance, "los agentes pueden"):
                acciones.ejecutar("fichas.renombrar", self.ana, {"id": Ficha.objects.last().pk, "titulo": "x"})

    @override_settings(DJANGOM=CERRADO)
    def test_catalogo_del_token(self):
        token, _ = self.token(alcance={"ver": ["fichas.ver"], "mover": ["fichas.crear"]})
        with tokens.usar_token(token):
            nombres = {a.nombre for a in acciones.catalogo(self.ana)}
        self.assertEqual(nombres, {"fichas.ver", "fichas.crear"})

    def test_anidado_se_intersecta(self):
        with contexto.usar(via="mcp", alcance={"ver": ["*"], "mover": ["fichas.*"]}):
            self.crear_ficha()
            with contexto.usar(alcance={"ver": ["*"], "mover": ["fichas.renombrar"]}):
                with self.assertRaises(acciones.FueraDeAlcance):
                    self.crear_ficha()

    def test_sin_token_ni_alcance_en_web(self):
        with self.assertRaises(ValueError), contexto.usar(alcance={"ver": ["*"], "mover": []}):
            pass
        with self.assertRaises(ImproperlyConfigured), contexto.usar(via="mcp", alcance={"ver": "*"}):
            pass


class ContextoInmutableTests(SimpleTestCase):
    def test_el_alcance_es_una_copia(self):
        propio = {"ver": ["*"], "mover": []}
        with contexto.usar(via="mcp", alcance=propio) as ctx:
            propio["mover"].append("*")
            self.assertEqual(ctx.alcances[0]["mover"], [])


class ComandoConTokenTests(Base):
    def correr(self, *argumentos):
        salida = io.StringIO()
        call_command("accion", *argumentos, stdout=salida)
        return salida.getvalue()

    def test_ejecutar_con_token(self):
        token, valor = self.token(via="cli")
        salida = self.correr("ejecutar", "fichas.crear", "--token", valor, "--json",
                             "--datos", json.dumps({"titulo": "CLI", "linea_id": self.linea.pk}))  # fmt: skip
        ejecucion = Ejecucion.objects.get(pk=json.loads(salida)["ejecucion"])
        self.assertEqual((ejecucion.via, ejecucion.token_id, ejecucion.usuario), ("cli", str(token.pk), self.ana))

    def test_token_de_rest_no_sirve_en_la_cli(self):
        _, valor = self.token(via="rest")
        with self.assertRaisesMessage(CommandError, "Token inválido"):
            self.correr("catalogo", "--token", valor)

    def test_alcance_del_token_en_la_cli(self):
        _, valor = self.token(via="cli", alcance={"ver": ["*"], "mover": []})
        with self.assertRaisesMessage(CommandError, "negada"):
            self.correr("ejecutar", "fichas.crear", "--token", valor,
                        "--datos", json.dumps({"titulo": "CLI", "linea_id": self.linea.pk}))  # fmt: skip
        self.assertEqual(Ejecucion.objects.order_by("-pk").first().resultado, Resultado.NEGADA)


class VerificarProduccionTests(Base):
    databases = {"default", "hilos"}  # check --deploy revisa los modelos contra todas las bases

    def verificar(self):
        salida = io.StringIO()
        try:
            call_command("verificar_produccion", "--sin-latencia", stdout=salida, stderr=io.StringIO())
        except CommandError:
            pass
        return salida.getvalue()

    @override_settings(DJANGOM=CERRADO)
    def test_token_sin_caducidad_razonable_falla(self):
        token, _ = self.token()
        Token.objects.filter(pk=token.pk).update(caduca_en=timezone.now() + timedelta(days=4000))
        self.assertIn("[falla] 1 tokens de agente", self.verificar())

    @override_settings(DJANGOM=CERRADO)
    def test_token_mas_amplio_que_el_global_avisa(self):
        self.token(alcance={"ver": ["*"], "mover": ["fichas.crear"]})
        salida = self.verificar()
        self.assertIn("[aviso] El token", salida)
        self.assertIn("ver: *", salida)
