"""Fichas de comercial: las etapas de cada tipo (funciones puras) y que la ficha pinte un solo primario."""

from datetime import datetime
from types import SimpleNamespace as N

from django.test import SimpleTestCase
from django.urls import reverse

from comercial import fichas
from comercial import servicios as s
from comercial.models import EstadoCotizacion
from comercial.tests.test_vistas_crm import Escenario
from nucleo.tests import fabrica
from nucleo.tests.base import Base

E = EstadoCotizacion
FECHA = datetime(2026, 10, 1, 10, 0)


def estados(etapas):
    return [(e.nombre, e.estado) for e in etapas]


def cotizacion(estado, *, enviada=None, seguimiento=None, convertida=None):
    venta = N(enviada_el=enviada, aceptada_el=None, cancelada_el=None)
    return N(estado=estado, venta=venta, seguimiento_desde=seguimiento, convertida_en=convertida,
             get_estado_display=lambda: E(estado).label)  # fmt: skip


class EtapasCotizacion(SimpleTestCase):
    def test_abiertas_marcan_hecho_actual_y_pendiente(self):
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cotizacion(E.BORRADOR))), [
            ("Borrador", "actual"), ("Enviada", "pendiente"), ("En seguimiento", "pendiente"), ("Aceptada", "pendiente"),
        ])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cotizacion(E.EN_SEGUIMIENTO, enviada=FECHA))), [
            ("Borrador", "hecho"), ("Enviada", "hecho"), ("En seguimiento", "actual"), ("Aceptada", "pendiente"),
        ])  # fmt: skip

    def test_vencida_es_alerta(self):
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cotizacion(E.VENCIDA, enviada=FECHA))), [
            ("Borrador", "hecho"), ("Enviada", "hecho"), ("Vencida", "alerta"), ("Aceptada", "pendiente"),
        ])  # fmt: skip

    def test_aceptada_sin_seguimiento_no_inventa_el_paso(self):
        cot = cotizacion(E.ACEPTADA, enviada=FECHA, convertida=FECHA)
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cot)),
                         [("Borrador", "hecho"), ("Enviada", "hecho"), ("Aceptada", "actual")])  # fmt: skip

    def test_perdida_y_cancelada_cierran_con_lo_que_ocurrio(self):
        cot = cotizacion(E.PERDIDA, enviada=FECHA, seguimiento=FECHA)
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cot)), [
            ("Borrador", "hecho"), ("Enviada", "hecho"), ("En seguimiento", "hecho"), ("Perdida", "perdida"),
        ])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cotizacion(E.CANCELADA))),
                         [("Borrador", "hecho"), ("Cancelada", "perdida")])  # fmt: skip

    def test_reemplazada_no_es_perdida(self):
        cot = cotizacion(E.REEMPLAZADA, enviada=FECHA)
        self.assertEqual(estados(fichas.etapas_de_cotizacion(cot))[-1], ("Reemplazada", "actual"))


class EtapasLevantamiento(SimpleTestCase):
    def test_en_revision_y_cotizado(self):
        self.assertEqual(estados(fichas.etapas_de_levantamiento(N(estado="en_revision_tecnica"))), [
            ("Pendiente de información", "hecho"), ("En revisión técnica", "actual"),
            ("Listo para cotizar", "pendiente"), ("Cotizado", "pendiente"),
        ])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_levantamiento(N(estado="cotizado")))[-1], ("Cotizado", "actual"))

    def test_no_viable_cierra_despues_del_estado_anterior(self):
        lev = N(estado="no_viable")
        self.assertEqual(estados(fichas.etapas_de_levantamiento(lev, "en_revision_tecnica")), [
            ("Pendiente de información", "hecho"), ("En revisión técnica", "hecho"), ("No viable", "perdida"),
        ])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_levantamiento(lev)),
                         [("Pendiente de información", "hecho"), ("No viable", "perdida")])  # fmt: skip


def etapa(pk, nombre, tipo="abierta"):
    return N(pk=pk, nombre=nombre, orden=pk, abierta=tipo == "abierta", ganada=tipo == "ganada",
             perdida=tipo == "perdida")  # fmt: skip


EMBUDO = [etapa(1, "Nueva"), etapa(2, "Propuesta"), etapa(3, "Negociación"), etapa(4, "Ganada", "ganada"),
          etapa(5, "Perdida", "perdida")]  # fmt: skip


class EtapasOportunidad(SimpleTestCase):
    def test_abierta_y_alerta_por_accion_vencida(self):
        o = N(etapa=EMBUDO[1])
        self.assertEqual(estados(fichas.etapas_de_oportunidad(o, EMBUDO)), [
            ("Nueva", "hecho"), ("Propuesta", "actual"), ("Negociación", "pendiente"), ("Ganada", "pendiente"),
        ])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_oportunidad(o, EMBUDO, alerta=True))[1], ("Propuesta", "alerta"))

    def test_ganada_completa_el_camino(self):
        self.assertEqual(estados(fichas.etapas_de_oportunidad(N(etapa=EMBUDO[3]), EMBUDO))[-2:],
                         [("Negociación", "hecho"), ("Ganada", "actual")])  # fmt: skip

    def test_perdida_cierra_despues_de_donde_estaba(self):
        o = N(etapa=EMBUDO[4])
        self.assertEqual(estados(fichas.etapas_de_oportunidad(o, EMBUDO, desde=EMBUDO[1])),
                         [("Nueva", "hecho"), ("Propuesta", "hecho"), ("Perdida", "perdida")])  # fmt: skip
        self.assertEqual(estados(fichas.etapas_de_oportunidad(o, EMBUDO)), [("Perdida", "perdida")])


class EstadoAnterior(SimpleTestCase):
    def test_toma_el_cambio_mas_reciente_al_valor(self):
        registros = [N(cambios={"estado": ["en_revision_tecnica", "no_viable"]}),
                     N(cambios={"estado": ["pendiente_informacion", "no_viable"]}), N(cambios={})]  # fmt: skip
        self.assertEqual(fichas.estado_anterior(registros, "estado", "no_viable"), "en_revision_tecnica")
        self.assertIsNone(fichas.estado_anterior(registros, "estado", "cotizado"))

    def test_una_fk_se_compara_por_su_pk(self):
        registros = [N(cambios={"etapa": [{"pk": 2, "texto": "Propuesta"}, {"pk": 5, "texto": "Perdida"}]})]
        self.assertEqual(fichas.estado_anterior(registros, "etapa", 5), 2)


def primarios_fuera_de_dialogos(html: str) -> int:
    """Los botones primarios de la pantalla: los de los <dialog> son de otra pantalla (se abren encima)."""
    return html.split("<dialog", 1)[0].count("dm-btn-primario")


class FichaCotizacion(Base):
    def setUp(self):
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.cliente = fabrica.cliente()
        bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.cot = s.guardar_cotizacion(None, self.vendedor, razon_social=fabrica.razon("COE"),
                                        datos={"cliente": self.cliente},
                                        partidas=[{"producto": bomba, "cantidad": 2}])  # fmt: skip
        self.client.force_login(self.vendedor)

    def ficha(self):
        return self.client.get(reverse("comercial:cotizacion_detalle", args=[self.cot.pk])).content.decode()

    def test_borrador_tiene_enviar_como_unico_primario(self):
        html = self.ficha()
        self.assertIn("dm-cabecera-registro", html)
        self.assertIn(f'data-dm-paleta-contexto="En {self.cot.folio}"', html)
        self.assertEqual(primarios_fuera_de_dialogos(html), 1)
        self.assertIn(f'data-dm-comando="Marcar como enviada {self.cot.folio}"', html)

    def test_enviada_tiene_convertir_como_unico_primario(self):
        s.cambiar_estado(self.cot, self.vendedor, E.ENVIADA)
        html = self.ficha()
        self.assertEqual(primarios_fuera_de_dialogos(html), 1)
        self.assertIn(f'data-dm-comando="Aceptar y convertir {self.cot.folio}"', html)
        self.assertIn("Pasó a «Enviada»", html)


class FichaOportunidad(Escenario):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def ficha(self):
        return self.client.get(reverse("comercial:oportunidad_detalle", args=[self.mia.pk])).content.decode()

    def test_la_etapa_siguiente_es_el_unico_primario(self):
        html = self.ficha()
        self.assertEqual(primarios_fuera_de_dialogos(html), 1)
        self.assertIn('data-dm-comando="Pasar a «Cotización enviada» Bomba para planta 1"', html)
        self.assertIn('data-dm-paleta-contexto="En Bomba para planta 1"', html)

    def test_perdida_marca_la_etapa_perdida(self):
        self.client.post(reverse("comercial:oportunidad_perder", args=[self.mia.pk]), {"perder-motivo": self.motivo.pk})
        html = self.ficha()
        self.assertIn('data-estado="perdida"', html)
        self.assertEqual(primarios_fuera_de_dialogos(html), 0)
