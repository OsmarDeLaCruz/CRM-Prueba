"""Cotizaciones, versiones, conversión, costo de venta único, forecast y levantamientos."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from djangom.embudo.models import Oportunidad
from djangom.ventas.models import Estado as EstadoVenta

from abasto.models import SolicitudCompra
from almacen.models import Apartado, EstadoApartado
from comercial import forecast
from comercial import servicios as s
from comercial.models import CategoriaForecast, EstadoCotizacion, EstadoLevantamiento
from finanzas.models import CostoVenta
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion.models import MaterialOT

E = EstadoCotizacion


class Escenario(Base):
    def setUp(self):
        self.u = self.usuario("ventas")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.sello = fabrica.producto("00-2040-11", precio="200", costo="120", existencia=1)

    def cotizacion(self, **extra):
        return s.guardar_cotizacion(
            None, self.u, razon_social=self.coe, datos={"cliente": self.cliente, **extra},
            partidas=[
                {"producto": self.bomba, "cantidad": 2},
                {"producto": self.sello, "cantidad": 3, "precio_unitario": "250"},
                {"descripcion": "Acoplamiento bomba-motor", "cantidad": 1, "precio_unitario": "5000", "tipo": "equipo",
                 "componentes": [{"producto": self.sello, "descripcion": "Sello", "cantidad": 1,
                                  "costo_unitario": "120"},
                                 {"descripcion": "Base de acero", "cantidad": 1, "costo_unitario": "800"}]},
            ],
        )  # fmt: skip

    def enviada(self):
        cot = self.cotizacion()
        return s.cambiar_estado(cot, self.u, E.ENVIADA)


class Cotizaciones(Escenario):
    def test_alta_con_folio_coebsa_y_totales_de_ventas(self):
        cot = self.cotizacion(vigencia_dias=10)
        self.assertEqual(cot.folio, "00001")
        self.assertTrue(cot.venta.folio.startswith("VTA-"))
        self.assertEqual(cot.venta.subtotal, D("7750.00"))
        self.assertEqual(cot.venta.total, D("8990.00"))
        self.assertEqual((cot.venta.vigencia - cot.venta.fecha).days, 10)
        self.assertEqual(cot.venta.partidas.get(orden=3).componentes.count(), 2)

    def test_descuento_global_por_partida(self):
        cot = self.cotizacion(descuento_porcentaje=D("10"))
        self.assertEqual(cot.venta.descuento, D("775.00"))

    def test_transiciones_invalidas(self):
        cot = self.cotizacion()
        with self.assertRaises(ValidationError):
            s.cambiar_estado(cot, self.u, E.PERDIDA, motivo="Precio")
        with self.assertRaises(ValidationError):
            s.cambiar_estado(cot, self.u, E.ACEPTADA)
        cot = s.cambiar_estado(cot, self.u, E.ENVIADA)
        self.assertEqual(cot.venta.estado, EstadoVenta.ENVIADA)
        with self.assertRaises(ValidationError):
            s.cambiar_estado(cot, self.u, E.PERDIDA)
        cot = s.cambiar_estado(cot, self.u, E.PERDIDA, motivo="Precio", competidor="Otro distribuidor")
        self.assertEqual(cot.venta.estado, EstadoVenta.CANCELADA)
        with self.assertRaises(ValidationError):
            s.cambiar_estado(cot, self.u, E.ENVIADA)

    def test_nueva_version(self):
        cot = self.enviada()
        self.assertEqual(s.nueva_version(cot, self.u)["remisiones"], [])
        v2 = s.nueva_version(cot, self.u, confirmar=True)
        cot.refresh_from_db()
        self.assertEqual(v2.folio, "00001-V2")
        self.assertEqual((v2.version, v2.padre, v2.estado), (2, cot, E.BORRADOR))
        self.assertEqual(cot.estado, E.REEMPLAZADA)
        self.assertEqual(cot.venta.estado, EstadoVenta.CANCELADA)
        self.assertEqual(v2.venta.partidas.count(), 3)
        with self.assertRaises(ValidationError):
            s.nueva_version(cot, self.u, confirmar=True)
        v2 = s.cambiar_estado(v2, self.u, E.ENVIADA)
        v3 = s.nueva_version(v2, self.u, confirmar=True)
        self.assertEqual(v3.folio, "00001-V3")
        self.assertEqual(v3.raiz, cot)


class Conversion(Escenario):
    def acciones(self, cot):
        partidas = list(cot.venta.partidas.order_by("orden"))
        return [{"partida": partidas[0], "accion": "remision", "cantidad": 2},
                {"partida": partidas[1], "accion": "compra", "cantidad": 3},
                {"partida": partidas[2], "accion": "ot", "cantidad": 1}]  # fmt: skip

    def test_convierte_por_partida(self):
        cot = self.enviada()
        self.assertEqual(s.accion_sugerida(cot.venta.partidas.get(orden=3)), "ot")
        r = s.convertir(cot, self.u, oc_cliente="OC-4471", acciones=self.acciones(cot))
        cot.refresh_from_db()
        self.assertEqual((cot.estado, cot.oc_cliente), (E.ACEPTADA, "OC-4471"))
        self.assertEqual(cot.venta.estado, EstadoVenta.ACEPTADA)
        self.assertEqual(r["remision"].partidas.count(), 1)
        self.assertTrue(r["remision"].folio.startswith("COE-REM-"))
        self.assertEqual(Apartado.objects.filter(remision=r["remision"]).get().cantidad, 2)
        # Del sello hay 1: se aparta 1 y se piden 2.
        self.assertEqual([a.cantidad for a in r["apartados"]], [D("1")])
        solicitud = r["solicitudes_compra"][0]
        self.assertEqual(solicitud.partidas.get().cantidad, D("2"))
        ot = r["ordenes_trabajo"][0]
        self.assertEqual(MaterialOT.objects.filter(orden_trabajo=ot).count(), 2)
        self.assertEqual(CostoVenta.objects.count(), 1)
        with self.assertRaises(ValidationError):
            s.convertir(cot, self.u, oc_cliente="OC-4471", acciones=[])

    def test_exige_oc_y_enviada(self):
        cot = self.cotizacion()
        with self.assertRaises(ValidationError):
            s.convertir(cot, self.u, oc_cliente="", acciones=[])
        with self.assertRaises(ValidationError):
            s.convertir(cot, self.u, oc_cliente="OC-1", acciones=[])

    def test_costo_de_venta_una_sola_vez(self):
        """Original: V1, V2 y la remisión de la misma venta eran tres filas en «pendientes de costear»."""
        cot = self.enviada()
        s.convertir(cot, self.u, oc_cliente="OC-1", acciones=[])
        costo = CostoVenta.objects.get()
        self.assertEqual(costo.ingreso, D("7750.00"))
        v2 = s.nueva_version(cot, self.u, confirmar=True)
        costo.refresh_from_db()
        self.assertFalse(costo.vigente)
        v2 = s.cambiar_estado(v2, self.u, E.ENVIADA)
        partida = v2.venta.partidas.get(orden=1)
        r = s.convertir(v2, self.u, oc_cliente="OC-1",
                        acciones=[{"partida": partida, "accion": "remision", "cantidad": 2}])  # fmt: skip
        operacion.facturar_remision(r["remision"], self.u, "F-1001")
        self.assertEqual(CostoVenta.objects.count(), 1)
        costo.refresh_from_db()
        self.assertTrue(costo.vigente)
        self.assertEqual((costo.cotizacion, costo.documento_folio), (v2, "00001-V2"))
        self.assertEqual(costo.partidas.count(), 3)

    def test_version_nueva_cancela_derivados(self):
        cot = self.enviada()
        r = s.convertir(cot, self.u, oc_cliente="OC-9", acciones=self.acciones(cot))
        vivos = s.nueva_version(cot, self.u)
        self.assertEqual(len(vivos["remisiones"]), 1)
        s.nueva_version(cot, self.u, confirmar=True)
        r["remision"].refresh_from_db()
        r["ordenes_trabajo"][0].refresh_from_db()
        self.assertEqual(r["remision"].estado, "cancelada")
        self.assertEqual(r["ordenes_trabajo"][0].estado, "cancelada")
        self.assertFalse(Apartado.objects.filter(cotizacion=cot, estado=EstadoApartado.ACTIVO).exists())
        self.assertEqual(SolicitudCompra.objects.get().estado, "cancelada")


class Forecast(Escenario):
    def test_omitido_fuera_y_ponderado_en_pesos(self):
        etapas = fabrica.etapas()
        base = {"contacto": self.cliente, "etapa": etapas["Cotización enviada"]}
        s.crear_oportunidad(self.u, razon_social=self.coe, datos={**base, "titulo": "A", "monto": D("10000")},
                            ficha={"categoria_forecast": CategoriaForecast.COMPROMETIDO})  # fmt: skip
        s.crear_oportunidad(self.u, razon_social=self.coe,
                            datos={**base, "titulo": "B", "monto": D("1000"), "moneda": "USD", "probabilidad": 20},
                            ficha={"categoria_forecast": CategoriaForecast.POTENCIAL})  # fmt: skip
        s.crear_oportunidad(self.u, razon_social=self.coe, datos={**base, "titulo": "C", "monto": D("50000")},
                            ficha={"categoria_forecast": CategoriaForecast.OMITIDO})  # fmt: skip
        s.crear_oportunidad(self.u, razon_social=self.coe, datos={**base, "titulo": "D", "monto": D("100")})
        r = forecast.resumen(Oportunidad.objects.select_related("etapa", "ficha"), umbral=D("5000"))
        # 10,000 MXN al 50 % + 1,000 USD × 18.50 al 20 %; Omitido (50,000) y lo menor al umbral no suman.
        self.assertEqual(r.pipeline, D("28500.00"))
        self.assertEqual(r.ponderado, D("8700.00"))
        self.assertEqual(r.oportunidades, 2)
        omitido = next(c for c in r.categorias if c.clave == CategoriaForecast.OMITIDO)
        self.assertEqual((omitido.total, omitido.etiqueta), (D("50000.00"), "Omitido"))


class Levantamientos(Escenario):
    def test_listo_exige_minimos_y_enlace_publico(self):
        lev = s.crear_levantamiento(self.u, razon_social=self.coe, datos={"cliente": self.cliente})
        self.assertTrue(lev.folio.startswith("COE-LV-"))
        token = s.generar_enlace(lev, self.u)
        lev = s.guardar_publico(token, {"aplicacion": "Trasiego de leche", "observaciones_tecnicas": "no"}, enviar=True)
        lev.refresh_from_db()
        self.assertEqual((lev.aplicacion, lev.observaciones_tecnicas), ("Trasiego de leche", ""))
        self.assertEqual(lev.estado, EstadoLevantamiento.EN_REVISION)
        self.assertIsNone(s.levantamiento_publico(token))
        with self.assertRaises(ValidationError) as error:
            s.cambiar_estado_levantamiento(lev, self.u, EstadoLevantamiento.LISTO)
        self.assertIn("Fluido", str(error.exception))
