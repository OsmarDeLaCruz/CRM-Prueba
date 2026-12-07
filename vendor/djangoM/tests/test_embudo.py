"""djangom.embudo: servicios (alta, mover, ganar, perder, reabrir, documento) e indicadores con casos dorados.

Portadas: de cimejal, que la etapa del alta queda en la bitácora como paso (CambioEtapa con etapa anterior vacía),
que el embudo por etapa es foto de hoy (hallazgo 1) y que perder pide el motivo («No interesado»); de Creativo, que
un cierre cuenta por la fecha del último (reabrir y volver a cerrar). Nuevas: probabilidad heredada o escrita,
pronóstico ponderado redondeado por oportunidad, conversión por cohorte y tiempos por etapa desde la bitácora.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import override_settings
from django.utils import timezone

from djangom.auditoria import Evento, historial, registros_de
from djangom.contactos import servicios as contactos
from djangom.embudo import indicadores, servicios
from djangom.embudo.models import Etapa, Oportunidad, ponderado
from djangom.embudo.senales import oportunidad_ganada
from djangom.periodo import periodo_anio, periodo_mes
from tests.app_prueba.models import Encargo
from tests.embudo_base import AJUSTES, Base, momento


def crear_encargo(oportunidad, usuario):
    """La función de EMBUDO_CREAR_DOCUMENTO de las pruebas: un registro cualquiera hace de cotización."""
    return Encargo.objects.create(titulo=f"Cotización de {oportunidad}")


class AltaTest(Base):
    def test_etapa_de_entrada_y_probabilidad_heredada(self):
        o = self.crear()
        self.assertEqual(o.etapa, self.e["Nueva"])
        self.assertIsNone(o.probabilidad)
        self.assertEqual((o.probabilidad_efectiva, o.monto_ponderado), (10, Decimal("1000.00")))
        alta = historial(o).get()
        self.assertEqual((alta.evento, alta.estado_campo, alta.estado_valor), (Evento.CREADO, "etapa", str(o.etapa_id)))

    def test_probabilidad_escrita_se_conserva_al_mover_y_el_cierre_la_fija(self):
        o = self.crear(etapa=self.e["Calificada"], probabilidad=60)
        self.assertTrue(o.probabilidad_propia)
        o = servicios.mover(o, self.e["Negociación"], self.vendedor)
        self.assertEqual(o.probabilidad_efectiva, 60)
        o = servicios.editar(o, self.vendedor, {"probabilidad": None})
        self.assertEqual(o.probabilidad_efectiva, 75)  # vuelve a la de la etapa
        o = servicios.editar(o, self.vendedor, {"probabilidad": 40})
        self.assertEqual(servicios.ganar(o, self.vendedor).probabilidad_efectiva, 100)
        o = servicios.reabrir(Oportunidad.objects.get(pk=o.pk), self.vendedor)
        self.assertEqual(servicios.perder(o, self.vendedor, self.precio).probabilidad_efectiva, 0)

    def test_persona_de_otro_contacto(self):
        persona = contactos.agregar_persona(self.otro_cliente, self.jefe, {"nombre": "Laura"})
        with self.assertRaises(ValidationError) as error:
            self.crear(persona=persona)
        self.assertIn("persona", error.exception.message_dict)

    def test_nace_perdida_pide_motivo_y_nace_ganada_con_su_fecha(self):
        with self.assertRaises(ValidationError):
            self.crear(etapa=self.e["Perdida"])
        o = self.crear(etapa=self.e["Ganada"], fecha_cierre=date(2025, 3, 1), creado=momento(2025, 2, 1))
        self.assertEqual(
            (o.fecha_cierre, o.etapa_desde, historial(o).get().fecha), (date(2025, 3, 1),) + (o.creado,) * 2
        )


class MoverTest(Base):
    def setUp(self):
        self.o = self.crear()

    def test_perdida_exige_motivo_y_no_cambia_nada(self):
        with self.assertRaises(ValidationError) as error:
            servicios.mover(self.o, self.e["Perdida"], self.vendedor)
        self.assertIn("motivo_perdida", error.exception.message_dict)
        self.o.refresh_from_db()
        self.assertEqual(self.o.etapa, self.e["Nueva"])
        self.assertEqual(historial(self.o).count(), 1)

    def test_perder_fija_cierre_motivo_y_bitacora(self):
        o = servicios.perder(self.o, self.vendedor, self.precio, nota="Otro proveedor más barato")
        self.assertEqual((o.fecha_cierre, o.motivo_perdida, o.nota_perdida), (timezone.localdate(), self.precio,
                         "Otro proveedor más barato"))  # fmt: skip
        paso = historial(o).first()
        self.assertEqual((paso.evento, paso.estado_valor), (Evento.ESTADO, str(self.e["Perdida"].pk)))
        self.assertEqual(paso.cambios["motivo_perdida"][1]["texto"], "Precio")

    def test_ganar_con_fecha_y_reabrir_a_la_ultima_abierta(self):
        o = servicios.mover(self.o, self.e["Negociación"], self.vendedor)
        o = servicios.ganar(o, self.vendedor, fecha=date(2026, 10, 1))
        self.assertEqual(o.fecha_cierre, date(2026, 10, 1))
        o = servicios.reabrir(o, self.vendedor)
        self.assertEqual((o.etapa, o.fecha_cierre, o.motivo_perdida), (self.e["Negociación"], None, None))
        with self.assertRaises(ValidationError):
            servicios.reabrir(o, self.vendedor)  # ya está abierta
        o = servicios.perder(o, self.vendedor, self.precio)
        o = servicios.reabrir(o, self.vendedor, self.e["Calificada"], nota="Volvió a pedir precio")
        self.assertEqual((o.etapa, o.motivo_perdida, o.nota_perdida), (self.e["Calificada"], None, ""))
        self.assertEqual(historial(o).first().nota, "Volvió a pedir precio")

    def test_misma_etapa_no_hace_nada_y_desactivada_es_error(self):
        servicios.mover(self.o, self.e["Nueva"], self.vendedor)
        self.assertEqual(historial(self.o).count(), 1)
        Etapa.objects.filter(pk=self.e["Calificada"].pk).update(activa=False)
        with self.assertRaises(ValidationError):
            servicios.mover(self.o, Etapa.objects.get(pk=self.e["Calificada"].pk), self.vendedor)

    def test_senal_oportunidad_ganada_por_cualquier_ruta_tras_el_commit(self):
        """T1-12, hatch-crm 704251a: el evento embudo.ganada solo salía por la acción; un CRM se colgaba de post_save."""
        recibidas = []

        def al_ganar(sender, oportunidad, usuario, nueva, **kwargs):
            recibidas.append((oportunidad.pk, oportunidad.etapa.ganada, usuario, nueva))

        oportunidad_ganada.connect(al_ganar)
        self.addCleanup(oportunidad_ganada.disconnect, al_ganar)
        with self.captureOnCommitCallbacks(execute=True) as pendientes:
            o = servicios.mover(self.o, self.e["Negociación"], self.vendedor)
            self.assertEqual(pendientes, [])
            o = servicios.mover(o, self.e["Ganada"], self.vendedor)
            self.assertEqual(recibidas, [])  # todavía no hay commit
        self.assertEqual(recibidas, [(self.o.pk, True, self.vendedor, False)])
        with self.captureOnCommitCallbacks(execute=True):
            servicios.ganar(o, self.vendedor)  # ya ganada: misma etapa, no se repite
            o = servicios.reabrir(o, self.vendedor)
            servicios.ganar(o, self.vendedor)
            nacida = self.crear(etapa=self.e["Ganada"])
        self.assertEqual(recibidas[1:], [(self.o.pk, True, self.vendedor, False), (nacida.pk, True, self.jefe, True)])

    def test_reabrir_sin_paso_abierto_va_a_la_de_entrada(self):
        o = self.crear(etapa=self.e["Ganada"])
        self.assertEqual(servicios.reabrir(o, self.vendedor).etapa, self.e["Nueva"])

    def test_documento_configurado_se_crea_y_se_enlaza(self):
        with self.assertRaises(ImproperlyConfigured):
            servicios.crear_documento(self.o, self.vendedor)
        ruta = "tests.test_embudo.crear_encargo"
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": ruta}):
            doc = servicios.crear_documento(self.o, self.vendedor)
        o = Oportunidad.objects.get(pk=self.o.pk)
        self.assertEqual((o.documento, o.documento_id), (doc, str(doc.pk)))
        self.assertEqual(historial(o).first().cambios["Documento"], [None, str(doc)])
        o = servicios.enlazar_documento(o, self.vendedor, None)
        self.assertEqual((o.documento_tipo, o.documento_id), (None, ""))


class PonderadoTest(Base):
    def test_casos_dorados_de_ponderado(self):
        casos = [
            ("10000", 25, "2500.00"), ("1234.56", 33, "407.40"), ("0.01", 50, "0.01"), ("999.99", 75, "749.99"),
            ("0.05", 10, "0.01"), ("0.04", 10, "0.00"), ("85000", 0, "0.00"), ("85000", 100, "85000.00"),
        ]  # fmt: skip
        for monto, prob, esperado in casos:
            with self.subTest(monto=monto, prob=prob):
                self.assertEqual(ponderado(Decimal(monto), prob), Decimal(esperado))

    def test_pronostico_por_mes(self):
        marzo, abril = date(2026, 3, 15), date(2026, 4, 2)
        self.crear("A", etapa=self.e["Calificada"], cierre_estimado=marzo)
        self.crear("B", etapa=self.e["Negociación"], monto=Decimal("1234.56"), probabilidad=33,
                   cierre_estimado=date(2026, 3, 31))  # fmt: skip
        self.crear("C", etapa=self.e["Propuesta enviada"], monto=Decimal("0.01"), cierre_estimado=date(2026, 3, 1))
        self.crear("D", etapa=self.e["Ganada"], monto=Decimal("5000"), fecha_cierre=date(2026, 3, 10))
        self.crear("E", etapa=self.e["Calificada"], moneda="USD", cierre_estimado=marzo)  # otra moneda
        self.crear("F", etapa=self.e["Perdida"], motivo_perdida=self.precio, fecha_cierre=marzo)
        self.crear("G", etapa=self.e["Calificada"], monto=Decimal("800"), cierre_estimado=abril)
        self.crear("H", etapa=self.e["Calificada"])  # sin cierre estimado
        p = indicadores.pronostico(Oportunidad.objects.all(), periodo_anio(2026), "MXN", hoy=date(2026, 3, 20))
        m3, m4 = p.meses[2], p.meses[3]
        self.assertEqual((m3.ganado, m3.ponderado, m3.bruto, m3.total),
                         (Decimal("5000"), Decimal("2907.41"), Decimal("11234.57"), Decimal("7907.41")))  # fmt: skip
        self.assertEqual((m3.abiertas, m3.ganadas, m3.etiqueta), (3, 1, "mar 2026"))
        self.assertEqual((m4.ponderado, m4.bruto), (Decimal("200.00"), Decimal("800")))
        self.assertEqual((p.total, p.sin_cierre, p.atrasadas), (Decimal("8107.41"), 1, 2))  # A y C ya pasaron
        self.assertEqual(len(p.meses), 12)
        usd = indicadores.pronostico(Oportunidad.objects.all(), periodo_mes(2026, 3), "USD")
        self.assertEqual(usd.ponderado, Decimal("2500.00"))

    def test_embudo_hoy_y_cierres(self):
        self.crear("A", etapa=self.e["Calificada"])
        self.crear("B", etapa=self.e["Calificada"], probabilidad=50, monto=Decimal("300"))
        self.crear("C", etapa=self.e["Calificada"], moneda="USD")
        self.crear("D", etapa=self.e["Ganada"], fecha_cierre=date(2026, 5, 1))
        self.crear("E", etapa=self.e["Perdida"], motivo_perdida=self.precio, fecha_cierre=date(2026, 5, 2))
        self.crear("F", etapa=self.e["Perdida"], motivo_perdida=self.precio, fecha_cierre=date(2025, 5, 2))
        hoy = indicadores.embudo_hoy(Oportunidad.objects.all())
        calificada = next(f for f in hoy.filas if f.etapa == self.e["Calificada"])
        self.assertEqual((calificada.cantidad, calificada.monto, calificada.ponderado),
                         (3, Decimal("10300"), Decimal("2650.00")))  # fmt: skip
        self.assertEqual((hoy.cantidad, hoy.otras_monedas), (3, 1))
        c = indicadores.cierres(Oportunidad.objects.all(), periodo_anio(2026))
        self.assertEqual((c.ganadas, c.perdidas, c.monto_ganado, c.tasa_exito), (1, 1, Decimal("10000"), 0.5))
        motivos = indicadores.motivos_perdida(Oportunidad.objects.all(), periodo_anio(2026))
        self.assertEqual([(m.motivo, m.cantidad) for m in motivos], [("Precio", 1)])


class ConversionYTiemposTest(Base):
    """Cohorte de octubre 2026 con fechas controladas (`cuando`):

    - o1: Nueva 1 oct → Calificada 3 oct → Propuesta 8 oct → Ganada 10 oct
    - o2: Nueva 1 oct → Calificada 5 oct → Perdida 6 oct
    - o3: Nueva 2 oct (sigue ahí)
    - o4: nace en Propuesta 4 oct → Negociación 9 oct
    - o5: nace en septiembre: fuera de la cohorte, pero su paso de octubre cuenta en los tiempos
    """

    def setUp(self):
        e = self.e
        o1 = self.crear("o1", creado=momento(2026, 10, 1))
        o1 = servicios.mover(o1, e["Calificada"], self.vendedor, cuando=momento(2026, 10, 3))
        o1 = servicios.mover(o1, e["Propuesta enviada"], self.vendedor, cuando=momento(2026, 10, 8))
        servicios.ganar(o1, self.vendedor, cuando=momento(2026, 10, 10))
        o2 = self.crear("o2", creado=momento(2026, 10, 1))
        o2 = servicios.mover(o2, e["Calificada"], self.vendedor, cuando=momento(2026, 10, 5))
        servicios.perder(o2, self.vendedor, self.precio, cuando=momento(2026, 10, 6))
        self.crear("o3", creado=momento(2026, 10, 2))
        o4 = self.crear("o4", etapa=e["Propuesta enviada"], creado=momento(2026, 10, 4))
        servicios.mover(o4, e["Negociación"], self.vendedor, cuando=momento(2026, 10, 9))
        o5 = self.crear("o5", creado=momento(2026, 9, 20))
        servicios.mover(o5, e["Calificada"], self.vendedor, cuando=momento(2026, 10, 2))

    def test_conversion_de_la_cohorte(self):
        c = indicadores.conversion(Oportunidad.objects.all(), periodo_mes(2026, 10))
        self.assertEqual((c.creadas, c.ganadas, c.perdidas, c.abiertas, c.tasa_ganada), (4, 1, 1, 2, 0.25))
        self.assertEqual(
            [(p.titulo, p.cantidad, p.tasa) for p in c.pasos],
            [("Nueva", 4, None), ("Calificada", 3, 0.75), ("Propuesta enviada", 2, 2 / 3), ("Negociación", 2, 1.0),
             ("Ganadas", 1, 0.5)],
        )  # fmt: skip
        self.assertEqual(indicadores.conversion(Oportunidad.objects.all(), periodo_mes(2026, 11)).creadas, 0)

    def test_tiempos_por_etapa(self):
        tiempos = {
            t.etapa.nombre: (t.dias, t.estancias) for t in indicadores.tiempos_por_etapa(Oportunidad.objects.all())
        }
        # Nueva: o1 2 días, o2 4, o5 12 · Calificada: o1 5, o2 1 · Propuesta: o1 2, o4 5 · Negociación: sin salidas
        self.assertEqual(tiempos["Nueva"], (6.0, 3))
        self.assertEqual(tiempos["Calificada"], (3.0, 2))
        self.assertEqual(tiempos["Propuesta enviada"], (3.5, 2))
        self.assertEqual(tiempos["Negociación"], (None, 0))
        septiembre = indicadores.tiempos_por_etapa(Oportunidad.objects.all(), periodo_mes(2026, 9))
        self.assertTrue(all(t.dias is None for t in septiembre))

    def test_la_linea_del_paso_la_da_cuando(self):
        o1 = Oportunidad.objects.get(titulo="o1")
        pasos = registros_de(Oportunidad).filter(object_id=str(o1.pk), estado_campo="etapa").order_by("fecha")
        self.assertEqual([timezone.localdate(r.fecha).day for r in pasos], [1, 3, 8, 10])
        self.assertEqual(o1.fecha_cierre, date(2026, 10, 10))


@override_settings(DJANGOM={**AJUSTES, "EMBUDO_ORIGENES": [("feria", "Feria")], "EMBUDO_MONEDAS": ["MXN"]})
class AjustesTest(Base):
    def test_origenes_y_monedas_del_proyecto(self):
        o = self.crear(origen="feria")
        self.assertEqual(o.get_origen_display(), "Feria")
        with self.assertRaises(ValidationError):
            self.crear(origen="sitio")
        with self.assertRaises(ValidationError):
            self.crear(moneda="USD")
