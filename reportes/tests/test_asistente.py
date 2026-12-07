"""Asistente de análisis: acciones de lectura con permisos y alcance, la vía «asistente» en solo lectura, la pantalla sin
llave y una conversación de punta a punta con el cliente de Anthropic simulado (sin red)."""

import io
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from djangom import acciones, agente, contexto
from djangom.acciones import registro
from djangom.agente import cliente
from djangom.asistente.models import Conversacion, Rol

from almacen import servicios as almacen
from comercial.models import EstadoCotizacion
from nucleo.models import RazonSocial
from nucleo.tests.base import Base

SIN_LLAVE = {**settings.DJANGOM, "ANTHROPIC_API_KEY": ""}
CON_LLAVE = {**settings.DJANGOM, "ANTHROPIC_API_KEY": "sk-ant-api03-PRUEBA"}
ANIO = {"anio": 2026}


def respuesta(*bloques, stop="end_turn"):
    return SimpleNamespace(content=list(bloques), stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))  # fmt: skip


def texto(t):
    return SimpleNamespace(type="text", text=t)


def uso(ident, nombre, entrada):
    return SimpleNamespace(type="tool_use", id=ident, name=nombre, input=entrada)


class ConDemo(Base):
    @classmethod
    def setUpTestData(cls):
        call_command("sembrar_demo", stdout=io.StringIO())
        modelo = get_user_model()
        cls.direccion = modelo.objects.get(username="direccion@demo.coebsa.mx")
        cls.vendedor = modelo.objects.get(username="vendedor1@demo.coebsa.mx")

    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="asistente").salida


class AccionesTests(ConDemo):
    def test_resumen_de_ventas_cuadra_con_el_reporte(self):
        resumen = self.correr("reportes.resumen_ventas", self.direccion, ANIO)
        reporte = self.correr("reportes.consultar", self.direccion, {"reporte": "ventas", **ANIO})
        self.assertGreater(resumen["total"]["operaciones"], 0)
        self.assertEqual(Decimal(resumen["total"]["subtotal"]), Decimal(reporte["totales"]["subtotal"]))
        por_empresa = sum(Decimal(r["subtotal"]) for r in resumen["por_razon_social"])
        self.assertEqual(por_empresa, Decimal(resumen["total"]["subtotal"]))
        self.assertTrue(resumen["por_marca"])

    def test_razon_social_por_nombre_corto(self):
        ifb = RazonSocial.objects.get(nombre_corto__iexact="ifb")
        resumen = self.correr("reportes.resumen_ventas", self.direccion, {**ANIO, "razon_social": "ifb"})
        self.assertEqual(resumen["razon_social"], ifb.nombre_corto)
        self.assertEqual({r["nombre"] for r in resumen["por_razon_social"]}, {ifb.nombre_corto})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("reportes.resumen_ventas", self.direccion, {"razon_social": "Otra SA"})

    def test_ventas_solo_ve_lo_suyo(self):
        resumen = self.correr("reportes.resumen_ventas", self.vendedor, {**ANIO, "vendedor_id": self.direccion.pk})
        self.assertTrue(resumen["solo_lo_propio"])
        self.assertEqual(resumen["vendedor"], self.vendedor.get_full_name())
        self.assertLessEqual({r["nombre"] for r in resumen["por_vendedor"]}, {self.vendedor.get_full_name()})
        por_vencer = self.correr("reportes.cotizaciones_por_vencer", self.vendedor, ANIO)
        self.assertTrue(all(c["vendedor"] == self.vendedor.get_full_name() for c in por_vencer["cotizaciones"]))
        forecast = self.correr("reportes.forecast", self.vendedor, {"limite": 200})
        self.assertFalse(forecast["completo"])
        self.assertTrue(all(o["vendedor"] == self.vendedor.get_full_name() for o in forecast["oportunidades"]))

    def test_permisos_de_cada_pantalla(self):
        # Ventas no tiene «costos.ver»: no ve existencias con costo ni cuentas por cobrar.
        for clave in ("existencias", "cobranza"):
            with self.subTest(clave), self.assertRaises(acciones.SinPermiso):
                self.correr("reportes.consultar", self.vendedor, {"reporte": clave})
        taller = self.usuario("taller")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("reportes.resumen_ventas", taller)
        almacenista = self.usuario("almacen")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("reportes.forecast", almacenista)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("reportes.cotizaciones_por_vencer", taller)

    def test_forecast_completo(self):
        forecast = self.correr("reportes.forecast", self.direccion)
        self.assertTrue(forecast["completo"])
        self.assertGreater(Decimal(forecast["pipeline"]), 0)
        self.assertEqual(sum(Decimal(v) for v in forecast["por_vendedor"].values()), Decimal(forecast["pipeline"]))

    def test_existencias_bajo_minimo_por_empresa(self):
        salida = self.correr("reportes.existencias", self.direccion, {"solo_bajo_minimo": True, "limite": 200})
        for fila in salida["por_razon_social"]:
            razon = RazonSocial.objects.get(nombre_corto=fila["razon_social"])
            self.assertEqual(fila["bajo_minimo"], almacen.bajo_minimo(razon.almacen).count())
        self.assertTrue(all(Decimal(p["existencia"]) < Decimal(p["minimo"]) for p in salida["productos"]))
        busqueda = self.correr("reportes.existencias", self.direccion, {"q": "bomba", "razon_social": "COEBSA"})
        self.assertEqual([r["razon_social"] for r in busqueda["por_razon_social"]], ["COEBSA"])

    def test_cotizaciones_por_vencer_solo_abiertas_y_en_orden(self):
        salida = self.correr("reportes.cotizaciones_por_vencer", self.direccion, {**ANIO, "limite": 200})
        abiertas = {EstadoCotizacion.ENVIADA.label, EstadoCotizacion.EN_SEGUIMIENTO.label}
        self.assertTrue(salida["cotizaciones"])
        self.assertTrue(all(c["estado"] in abiertas for c in salida["cotizaciones"]))
        vencen = [c["vence"] for c in salida["cotizaciones"]]
        self.assertEqual(vencen, sorted(vencen))

    def test_periodo_sin_ventanas_de_n_dias(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("reportes.resumen_ventas", self.direccion, {"dias": 30})


class ViaAsistenteTests(ConDemo):
    def test_solo_acciones_de_lectura(self):
        with contexto.usar(via="asistente", alcance=settings.DJANGOM["ASISTENTE_ALCANCE"]):
            catalogo = acciones.catalogo(self.direccion)
        self.assertTrue(catalogo)
        self.assertEqual({a.efecto for a in catalogo}, {acciones.Efecto.LEE})
        self.assertIn("reportes.resumen_ventas", {a.nombre for a in catalogo})
        # Las lecturas nativas de djangoM no conocen el «solo lo propio» de coebsa: fuera (consejo 2026-11-03).
        self.assertEqual({a.nombre.split(".")[0] for a in catalogo}, {"reportes"})

    def test_una_lectura_nativa_queda_fuera_de_alcance(self):
        with self.assertRaises(acciones.FueraDeAlcance):
            acciones.ejecutar("ventas.listado", self.direccion, {}, via="asistente")

    def test_una_escritura_queda_fuera_de_alcance(self):
        with self.assertRaises(acciones.FueraDeAlcance):
            acciones.ejecutar("contactos.crear", self.direccion, {"nombre": "No debe existir"}, via="asistente")


class PantallaTests(ConDemo):
    def setUp(self):
        super().setUp()
        self.api = mock.Mock()
        parche = mock.patch.object(cliente, "crear_cliente", return_value=SimpleNamespace(messages=self.api))
        parche.start()
        self.addCleanup(parche.stop)

    @override_settings(DJANGOM=SIN_LLAVE)
    def test_sin_llave_avisa_y_no_llama(self):
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("djangom_asistente:inicio"))
        self.assertContains(r, "El asistente no está configurado: falta la llave de la API", status_code=503)
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": "¿Cuánto vendimos?"})
        self.assertEqual(r.status_code, 503)
        self.assertFalse(Conversacion.objects.exists())
        self.api.create.assert_not_called()

    def test_quien_entra(self):
        url = reverse("djangom_asistente:inicio")
        for rol, puede in (("ventas", True), ("compras", True), ("almacen", True), ("taller", False)):
            with self.subTest(rol):
                cuenta = self.entrar(rol)
                r = self.client.get(url)
                self.assertEqual(r.status_code != 403 and r.status_code != 302, puede, r.status_code)
                inicio = self.client.get(reverse("inicio"))
                self.assertEqual(url in inicio.content.decode(), puede)
                self.client.logout()
                cuenta.delete()

    @override_settings(DJANGOM=CON_LLAVE)
    def test_conversacion_de_punta_a_punta(self):
        self.client.force_login(self.direccion)
        self.assertContains(self.client.get(reverse("reportes:inicio")), reverse("djangom_asistente:inicio"))
        self.api.create.side_effect = [
            respuesta(uso("t1", "reportes__resumen_ventas", {"anio": 2026, "razon_social": "IFB"}), stop="tool_use"),
            respuesta(texto("IFB vendió lo que dice «reportes.resumen_ventas».")),
        ]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": "¿Cuánto vendió IFB en 2026?"})
        self.assertEqual(r.status_code, 302)
        conversacion = Conversacion.objects.get(usuario=self.direccion)
        final = conversacion.mensajes.filter(rol=Rol.ASISTENTE).last()
        self.assertEqual([(p["accion"], p["estado"]) for p in final.pasos], [("reportes.resumen_ventas", "ok")])
        self.assertIn("IFB", final.texto)
        llamada = self.api.create.call_args_list[0].kwargs
        self.assertIn("COEBSA", llamada["system"][0]["text"])
        nombres = {agente.accion_de(t["name"]) for t in llamada["tools"]}
        self.assertTrue(nombres)
        self.assertNotIn(None, nombres)
        self.assertTrue(all(registro.obtener(n).lee for n in nombres))
        self.assertIn("reportes.forecast", nombres)
        self.assertNotIn("contactos.crear", nombres)
