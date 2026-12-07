"""djangom.acciones, fase 2, 2026-10-31: confirmación de una persona y topes del alcance (compuertas del ejecutor).

Lo que cuidan las pruebas: una confirmación aprobada ampara una sola ejecución con los mismos datos (también con dos
llamadas a la vez), ningún agente ni cuenta de servicio aprueba, y lo negado por un tope queda en la bitácora con su
motivo. Sin las llaves `confirmar` y `topes` no hay límites (decisión del usuario, docs/plataforma.md).
"""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import skipUnless

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones import compuertas, registro, tokens
from djangom.acciones.models import Confirmacion, EstadoConfirmacion, Resultado
from djangom.permisos import registro as registro_permisos
from tests import test_inventario_hilos
from tests.app_prueba.models import Ficha, Linea
from tests.test_acciones import NOMBRES, _registrar_acciones
from tests.test_acciones_tokens import Base
from tests.test_folios import _admite_hilos

CONFIRMAR = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear", "fichas.mandar"]}}


def _topes(**tope):
    return {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "topes": {"fichas.cobrar*": tope}}}


@override_settings(DJANGOM=CONFIRMAR)
class ConfirmacionTests(Base):
    def pedir(self, titulo="Nueva", **opciones):
        opciones.setdefault("via", "mcp")
        with self.assertRaises(acciones.RequiereConfirmacion) as caso:
            self.crear_ficha(titulo=titulo, **opciones)
        return caso.exception.confirmacion

    def aprobar(self, pk, persona=None, **opciones):
        return acciones.ejecutar("acciones.aprobar_confirmacion", persona or self.ana, {"id": pk}, **opciones)

    def test_no_corre_y_deja_la_confirmacion_con_su_resumen(self):
        pk = self.pedir()
        confirmacion = Confirmacion.objects.get(pk=pk)
        self.assertEqual((confirmacion.estado, confirmacion.usuario, confirmacion.via), ("pendiente", self.ana, "mcp"))
        self.assertTrue(confirmacion.simulada)
        self.assertEqual(confirmacion.resumen["texto"], "Nueva")
        self.assertFalse(Ficha.objects.filter(titulo="Nueva").exists())
        self.assertEqual(self.ultima().resultado, Resultado.CONFIRMACION)

    def test_pendiente_sigue_pidiendo(self):
        pk = self.pedir()
        self.assertEqual(self.pedir(confirmacion=pk), pk)

    def test_aprobada_corre_una_sola_vez(self):
        pk = self.pedir()
        self.aprobar(pk)
        hecho = self.crear_ficha(via="mcp", confirmacion=pk)
        confirmacion = Confirmacion.objects.get(pk=pk)
        self.assertEqual((confirmacion.estado, confirmacion.ejecucion_id), (EstadoConfirmacion.USADA, hecho.ejecucion))
        with self.assertRaisesMessage(acciones.ConfirmacionInvalida, "ya se usó"):
            self.crear_ficha(via="mcp", confirmacion=pk)
        self.assertEqual(Ficha.objects.filter(titulo="Nueva").count(), 1)

    def test_otros_datos_se_niegan(self):
        pk = self.pedir()
        self.aprobar(pk)
        with self.assertRaises(acciones.ConfirmacionInvalida):
            self.crear_ficha(titulo="Otra", via="mcp", confirmacion=pk)
        self.assertEqual(Confirmacion.objects.get(pk=pk).estado, EstadoConfirmacion.APROBADA)

    def test_de_otro_usuario_o_token_no_se_encuentra(self):
        pk = self.pedir()
        self.aprobar(pk)
        with self.assertRaises(acciones.NoEncontrado):
            self.crear_ficha(usuario=self.beto, via="mcp", confirmacion=pk)
        with self.assertRaises(acciones.NoEncontrado):
            self.crear_ficha(via="mcp", token_id="99", confirmacion=pk)

    def test_un_agente_no_aprueba_su_propia_confirmacion(self):
        token, _ = self.token(via="mcp")
        with tokens.usar_token(token):
            with self.assertRaises(acciones.RequiereConfirmacion) as caso:
                self.crear_ficha()
            for via in ("mcp", "rest"):
                with self.assertRaises(acciones.FueraDeAlcance):
                    self.aprobar(caso.exception.confirmacion, via=via)
        self.assertEqual(Confirmacion.objects.get().estado, EstadoConfirmacion.PENDIENTE)

    def test_una_cuenta_de_servicio_no_aprueba(self):
        pk = self.pedir(usuario=self.servicio)
        with self.assertRaises(acciones.FueraDeAlcance):
            self.aprobar(pk, self.servicio)
        with self.assertRaises(acciones.NoEncontrado):  # ajena para otra persona
            self.aprobar(pk, self.beto)
        self.aprobar(pk, self.admin)  # por la cuenta de servicio decide quien administra todo

    def test_rechazada(self):
        pk = self.pedir()
        acciones.ejecutar("acciones.rechazar_confirmacion", self.ana, {"id": pk, "motivo": "no ese monto"})
        with self.assertRaisesMessage(acciones.ConfirmacionInvalida, "no ese monto"):
            self.crear_ficha(via="mcp", confirmacion=pk)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.aprobar(pk)

    def test_caducada(self):
        pk = self.pedir()
        self.aprobar(pk)
        Confirmacion.objects.filter(pk=pk).update(caduca_en=timezone.now() - timedelta(seconds=1))
        with self.assertRaisesMessage(acciones.ConfirmacionInvalida, "caducó"):
            self.crear_ficha(via="mcp", confirmacion=pk)

    def test_externa_sin_resumen(self):
        with self.assertRaises(acciones.RequiereConfirmacion) as caso:
            acciones.ejecutar("fichas.mandar", self.ana, via="cli")
        self.assertFalse(Confirmacion.objects.get(pk=caso.exception.confirmacion).simulada)

    def test_la_pantalla_y_la_simulacion_no_piden(self):
        self.crear_ficha(titulo="Por la UI")
        self.crear_ficha(titulo="Simulada", via="mcp", simular=True)
        self.assertFalse(Confirmacion.objects.exists())

    def test_en_un_lote_no_se_confirma(self):
        with self.assertRaises(acciones.RequiereConfirmacion) as caso:
            acciones.lote([("fichas.crear", {"titulo": "L", "linea_id": self.linea.pk})], self.ana, via="mcp")
        self.assertIsNone(caso.exception.confirmacion)
        self.assertFalse(Confirmacion.objects.exists())

    def test_listar_las_pendientes(self):
        self.pedir()
        self.pedir(usuario=self.beto)
        propias = acciones.ejecutar("acciones.confirmaciones", self.ana).salida["confirmaciones"]
        self.assertEqual([c["usuario"]["nombre"] for c in propias], ["ana"])
        self.assertEqual(acciones.ejecutar("acciones.confirmaciones", self.admin).salida["total"], 2)

    def test_por_token(self):
        token, _ = self.token(alcance={"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.*"]})
        with override_settings(DJANGOM={}), tokens.usar_token(token):
            with self.assertRaises(acciones.RequiereConfirmacion) as caso:
                self.crear_ficha()
        self.assertEqual(Confirmacion.objects.get(pk=caso.exception.confirmacion).token, token)


class TopesTests(Base):
    def cobrar(self, monto, nombre="fichas.cobrar", **opciones):
        opciones.setdefault("via", "mcp")
        return acciones.ejecutar(nombre, self.ana, {"monto": str(monto)}, **opciones)

    @override_settings(DJANGOM=_topes(monto_operacion="1000"))
    def test_monto_por_operacion(self):
        self.cobrar(1000)
        with self.assertRaisesMessage(acciones.TopeExcedido, "tope por operación"):
            self.cobrar("1000.01")
        ultima = self.ultima()
        self.assertEqual(ultima.resultado, Resultado.NEGADA)
        self.assertIn("tope por operación", ultima.motivo)
        self.cobrar(5000, via=None)  # la pantalla de una persona no pasa por los topes

    @override_settings(DJANGOM=_topes(monto_dia="1000"))
    def test_monto_por_dia(self):
        self.cobrar(600)
        with self.assertRaisesMessage(acciones.TopeExcedido, "por día"):
            self.cobrar(500)
        self.cobrar(400)
        with self.assertRaises(acciones.TopeExcedido):
            self.cobrar("0.01", via="cli")  # el tope global cuenta al usuario en todas las vías de agente

    @override_settings(DJANGOM=_topes(operaciones_dia=2))
    def test_operaciones_por_dia(self):
        self.cobrar(1)
        self.cobrar(1, simular=True)  # simular no cuenta
        self.cobrar(1)
        with self.assertRaisesMessage(acciones.TopeExcedido, "operaciones hoy"):
            self.cobrar(1)

    @override_settings(DJANGOM=_topes(por_minuto=2))
    def test_tasa_por_minuto(self):
        self.cobrar(1)
        self.cobrar(1)
        with self.assertRaises(acciones.LimiteDeTasa):
            self.cobrar(1)
        self.assertEqual(self.ultima().resultado, Resultado.NEGADA)

    @override_settings(DJANGOM=_topes(monto_operacion="10"))
    def test_dinero_sin_monto_declarado_se_niega(self):
        with self.assertRaisesMessage(acciones.TopeExcedido, "no declara su monto"):
            self.cobrar(1, nombre="fichas.cobrar_sin_monto")

    def test_tope_del_token_cuenta_por_token(self):
        alcance = {"ver": ["*"], "mover": ["*"], "topes": {"fichas.*": {"monto_dia": "100"}}}
        uno, _ = self.token(alcance=alcance)
        otro, _ = self.token(alcance=alcance)
        with tokens.usar_token(uno):
            self.cobrar(100, via=None)
            with self.assertRaises(acciones.TopeExcedido):
                self.cobrar(1, via=None)
        with tokens.usar_token(otro):
            self.cobrar(100, via=None)

    def test_sin_topes_no_hay_limites(self):
        for _ in range(3):
            self.cobrar(10**9)
        self.assertEqual(self.ultima().monto, 10**9)

    def test_configuracion_invalida(self):
        for tope in ({"monto_dia": "-1"}, {"por_minuto": 0}, {"por_minuto": True}, {"semanal": 1}, {}):
            with self.subTest(tope), override_settings(DJANGOM=_topes(**tope)):
                with self.assertRaises(Exception) as caso:
                    self.cobrar(1)
                self.assertEqual(type(caso.exception).__name__, "ImproperlyConfigured")


class MontoNoFinitoTests(SimpleTestCase):
    """Consejo 2026-10-31: un monto declarado NaN o Infinity (un campo float los acepta desde JSON) hacía tronar
    `quantize` con InvalidOperation sin atrapar (un 500), y un NaN guardado en `Ejecucion.monto` envenenaba el Sum del
    día de todo tope `monto_dia`. Ahora es EntradaInvalida antes de tocar la base."""

    def test_nan_e_infinito_son_entrada_invalida(self):
        for valor in (float("nan"), float("inf"), float("-inf"), "NaN", "sNaN", "Infinity"):
            with self.subTest(valor=valor):
                definicion = SimpleNamespace(nombre="fichas.cobrar", monto=lambda _e, v=valor: v)
                with self.assertRaisesMessage(acciones.EntradaInvalida, "no es un número"):
                    compuertas._monto(definicion, object())

    def test_monto_normal_se_redondea(self):
        definicion = SimpleNamespace(nombre="fichas.cobrar", monto=lambda _e: 0.1 + 0.2)
        self.assertEqual(compuertas._monto(definicion, object()), Decimal("0.30"))


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=CONFIRMAR)
class ConcurrenciaTests(TransactionTestCase):
    """Dos reintentos a la vez con la misma confirmación aprobada: corre uno solo."""

    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("fichas", "Fichas")
        _registrar_acciones()
        for nombre in NOMBRES:
            cls.addClassCleanup(registro.quitar, nombre)
        super().setUpClass()

    def test_dos_reintentos_a_la_vez(self):
        cache.clear()
        jefa = User.objects.create_superuser("jefa")
        linea = Linea.objects.create(nombre="Mostrador")
        datos = {"titulo": "Una", "linea_id": linea.pk}
        with self.assertRaises(acciones.RequiereConfirmacion) as caso:
            acciones.ejecutar("fichas.crear", jefa, datos, via="mcp")
        pk = caso.exception.confirmacion
        acciones.ejecutar("acciones.aprobar_confirmacion", jefa, {"id": pk})

        def reintentar():
            with contexto.usar(via="mcp"):
                return acciones.ejecutar("fichas.crear", jefa, datos, confirmacion=pk)

        resultados, errores = self.a_la_vez([reintentar, reintentar])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], acciones.ConfirmacionInvalida)
        self.assertEqual(Ficha.objects.filter(titulo="Una").count(), 1)
