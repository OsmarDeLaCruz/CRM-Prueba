"""djangom.embudo: indicadores agregados en la base.

Banco de carga 2026-10-31: con 10 mil oportunidades y 40 mil pasos de etapa, `tiempos_por_etapa` y `conversion` leían
toda la bitácora de las oportunidades visibles y promediaban en Python (el periodo se descartaba en el bucle), y
`pronostico` y `embudo_hoy` traían una fila por abierta. Ahora agregan en SQL: las consultas no crecen con los datos y
los números son los del cálculo anterior (tests/embudo_indicadores_antes.py), con reabiertas, saltos de etapa, pasos
a la misma etapa, otra moneda y ponderados en el medio centavo.
"""

import random
from datetime import date
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from djangom.embudo import indicadores, servicios
from djangom.embudo.models import Etapa, Oportunidad
from djangom.periodo import periodo_anio, periodo_mes
from tests import embudo_indicadores_antes as antes
from tests.embudo_base import Base, momento

INDICADORES = ("pronostico", "embudo_hoy", "conversion", "tiempos_por_etapa")


class MismosNumerosTest(Base):
    def sembrar(self, n: int, semilla: int = 7):
        azar = random.Random(semilla)
        abiertas = [self.e[x] for x in ("Nueva", "Calificada", "Propuesta enviada", "Negociación")]
        montos = ["0.05", "0.15", "1234.56", "999.99", "10000", "0.01", "85000", "333.33"]
        for i in range(n):
            mes, dia = azar.randint(9, 11), azar.randint(1, 20)
            o = self.crear(
                f"o{i}", creado=momento(2026, mes, dia), monto=Decimal(azar.choice(montos)),
                moneda=azar.choice(["MXN", "MXN", "USD"]), probabilidad=azar.choice([None, None, 10, 33, 50]),
                cierre_estimado=date(2026, azar.randint(9, 12), azar.randint(1, 28)),
                etapa=azar.choice(abiertas[:2]),
            )  # fmt: skip
            hora = 10
            for _ in range(azar.randint(0, 4)):
                dia, hora = dia + azar.randint(0, 3), hora + 1
                cuando = momento(2026, mes, dia, hora)
                accion = azar.random()
                if o.etapa.abierta and accion < 0.6:
                    destino = azar.choice([e for e in abiertas if e != o.etapa])  # salta etapas, hacia atrás también
                    o = servicios.mover(o, destino, self.vendedor, cuando=cuando)
                elif o.etapa.abierta and accion < 0.8:
                    o = servicios.ganar(o, self.vendedor, cuando=cuando)
                elif o.etapa.abierta:
                    o = servicios.perder(o, self.vendedor, self.precio, cuando=cuando)
                else:
                    o = servicios.reabrir(o, self.vendedor, cuando=cuando)

    def calcular(self, modulo):
        qs = Oportunidad.objects.all()
        hoy = date(2026, 10, 15)
        return {
            "pronostico": [modulo.pronostico(qs, periodo_anio(2026), m, hoy) for m in ("MXN", "USD")],
            "embudo_hoy": [modulo.embudo_hoy(qs, m) for m in ("MXN", "USD")],
            "conversion": [modulo.conversion(qs, periodo_mes(2026, m)) for m in (9, 10, 11)],
            "tiempos_por_etapa": [modulo.tiempos_por_etapa(qs)]
            + [modulo.tiempos_por_etapa(qs, periodo_mes(2026, m)) for m in (9, 10, 11)],
        }

    def test_mismos_numeros_que_el_calculo_anterior(self):
        self.sembrar(60)
        Etapa.objects.filter(nombre="Negociación").update(activa=False)  # con abiertas en una etapa desactivada
        nuevo, viejo = self.calcular(indicadores), self.calcular(antes)
        for nombre in INDICADORES:
            with self.subTest(nombre):
                self.assertEqual(repr(nuevo[nombre]), repr(viejo[nombre]))

    def consultas(self, funcion) -> int:
        with CaptureQueriesContext(connection) as capturadas:
            funcion()
        return len(capturadas)

    def test_las_consultas_no_crecen_con_los_datos(self):
        qs = Oportunidad.objects.all()
        llamadas = {
            "pronostico": lambda: indicadores.pronostico(qs, periodo_anio(2026), "MXN", date(2026, 10, 15)),
            "embudo_hoy": lambda: indicadores.embudo_hoy(qs),
            "conversion": lambda: indicadores.conversion(qs, periodo_mes(2026, 10)),
            "tiempos_por_etapa": lambda: indicadores.tiempos_por_etapa(qs, periodo_mes(2026, 10)),
        }
        self.sembrar(5, semilla=1)
        con_n = {nombre: self.consultas(f) for nombre, f in llamadas.items()}
        self.sembrar(10, semilla=2)
        con_3n = {nombre: self.consultas(f) for nombre, f in llamadas.items()}
        self.assertEqual(con_n, con_3n)
        self.assertLessEqual(max(con_3n.values()), 3)


class EstanciaEnElBordeTest(Base):
    def test_la_estancia_que_empezo_antes_del_periodo_cuenta_en_el_de_su_salida(self):
        """Banco de carga (2026-10-31): el tiempo por etapa pasó a una ventana (LEAD) que solo lee las oportunidades
        visibles con un paso en el periodo; la llegada puede caer antes y la estancia cuenta en el mes de su salida.
        Una oportunidad sin pasos en el periodo, o que el usuario no ve, no suma."""
        o = self.crear("borde", creado=momento(2026, 9, 1))
        o = servicios.mover(o, self.e["Calificada"], self.vendedor, cuando=momento(2026, 9, 20))
        servicios.mover(o, self.e["Propuesta enviada"], self.vendedor, cuando=momento(2026, 10, 5))
        otra = self.crear("solo septiembre", creado=momento(2026, 9, 1))
        servicios.mover(otra, self.e["Calificada"], self.vendedor, cuando=momento(2026, 9, 10))
        por_etapa = {
            t.etapa.nombre: t for t in indicadores.tiempos_por_etapa(Oportunidad.objects.all(), periodo_mes(2026, 10))
        }
        self.assertEqual((por_etapa["Calificada"].estancias, por_etapa["Calificada"].dias), (1, 15.0))
        self.assertEqual(por_etapa["Nueva"].estancias, 0)
        ajena = Oportunidad.objects.exclude(pk=o.pk)
        por_etapa = {t.etapa.nombre: t for t in indicadores.tiempos_por_etapa(ajena, periodo_mes(2026, 10))}
        self.assertEqual(por_etapa["Calificada"].estancias, 0)


class LineaDeEtapasTest(Base):
    def test_solo_lee_las_etapas_de_sus_pasos(self):
        """Banco de carga 2026-10-31: el detalle leía todas las etapas para pintar la línea de una oportunidad."""
        from djangom.embudo import consultas

        o = self.crear("x", creado=momento(2026, 10, 1))
        o = servicios.mover(o, self.e["Propuesta enviada"], self.vendedor, cuando=momento(2026, 10, 3))
        with CaptureQueriesContext(connection) as capturadas:
            linea = consultas.linea_de_etapas(o)
        self.assertEqual([p["etapa"] for p in linea], [self.e["Nueva"], self.e["Propuesta enviada"]])
        self.assertEqual(len(capturadas), 2)
        self.assertIn("IN", capturadas[1]["sql"])
