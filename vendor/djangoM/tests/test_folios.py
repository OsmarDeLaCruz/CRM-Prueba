"""djangom.folios: series y consecutivos sin huecos ni repetidos.

Las pruebas portadas conservan su origen en Creativo: folio de pedido por mes y consecutivo, el siguiente sigue al
importado del Excel, una sola serie para varios prefijos de clave de cliente (test_servicios, test_importador), el folio
de un alta revertida no se gasta ni deja serie abierta (H01, H12) y dos altas simultáneas no comparten folio
(CarrerasEnPostgresTest). Las de la unión (formato configurable y validado, reinicio anual y mensual, ajuste
FOLIOS_SERIES, la regla de la transacción, fijar_ultimo que nunca baja, concurrencia real en SQLite) son nuevas.
"""

import threading
import time
from datetime import UTC, date, datetime
from unittest import skipUnless

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, connections, transaction
from django.db.transaction import TransactionManagementError
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from djangom.folios.formato import Reinicio, formatear, validar_formato
from djangom.folios.models import Consecutivo, Serie
from djangom.folios.servicios import SerieDesconocida, fijar_ultimo, siguiente

MENSUAL = {"prefijo": "P", "formato": "{prefijo}{mes_abr}{anio2}-{numero}", "relleno": 3, "reinicio": "mensual"}


class Revertir(Exception):
    """La transacción del documento falla después de pedir el folio."""


def serie(clave="pedidos", **campos) -> Serie:
    datos = dict(MENSUAL)
    datos.update(campos)
    return Serie.objects.create(clave=clave, **datos)


class FormatoTest(SimpleTestCase):
    def test_placeholders(self):
        texto = formatear(
            "{prefijo}{anio}{anio2}{mes}{mes_abr}-{numero}", prefijo="F", numero=7, relleno=4, dia=date(2026, 3, 9)
        )
        self.assertEqual(texto, "F20262603MAR-0007")

    def test_ancho_explicito_manda_sobre_el_relleno(self):
        self.assertEqual(formatear("{numero:05d}", prefijo="", numero=42, relleno=2, dia=date(2026, 1, 1)), "00042")

    def test_un_numero_mas_ancho_que_el_relleno_no_se_corta(self):
        self.assertEqual(formatear("{numero}", prefijo="", numero=12345, relleno=3, dia=date(2026, 1, 1)), "12345")

    def test_formatos_validos(self):
        validar_formato("{prefijo}{numero}")
        validar_formato("{prefijo}{anio}-{numero:05d}", Reinicio.ANUAL)
        validar_formato("{prefijo}{mes_abr}{anio2}-{numero}", Reinicio.MENSUAL)

    def test_formatos_invalidos(self):
        casos = [
            ("{prefijo}", Reinicio.NUNCA),  # sin número
            ("{numero}{cliente}", Reinicio.NUNCA),  # placeholder ajeno
            ("{numero}{}", Reinicio.NUNCA),  # posicional
            ("{prefijo.upper}{numero}", Reinicio.NUNCA),  # acceso a atributos
            ("{numero!r}", Reinicio.NUNCA),  # conversión
            ("{numero:05x", Reinicio.NUNCA),  # llave sin cerrar
            ("{prefijo:05d}{numero}", Reinicio.NUNCA),  # especificación que no aplica
            ("{numero:{relleno}}", Reinicio.NUNCA),  # especificación anidada
            ("{prefijo}-{numero}", Reinicio.ANUAL),  # reinicia cada año sin año: repetiría folios
            ("{prefijo}{anio}-{numero}", Reinicio.MENSUAL),  # reinicia cada mes sin mes
            ("{prefijo}{mes}-{numero}", Reinicio.MENSUAL),  # ni sin año
            ("{numero}", "semanal"),
        ]
        for formato, reinicio in casos:
            with self.subTest(formato=formato, reinicio=reinicio), self.assertRaises(ValidationError):
                validar_formato(formato, reinicio)


class SerieTest(TestCase):
    def test_guardar_valida_el_formato(self):
        with self.assertRaises(ValidationError):
            Serie.objects.create(clave="mala", formato="{prefijo}")
        with self.assertRaises(ValidationError):
            Serie(clave="mala", formato="{numero}", reinicio=Reinicio.ANUAL).full_clean()

    def test_un_consecutivo_por_serie_y_periodo(self):
        s = serie()
        Consecutivo.objects.create(serie=s, periodo="2026-10")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Consecutivo.objects.create(serie=s, periodo="2026-10")


class SiguienteTest(TestCase):
    def test_folio_por_mes_y_consecutivo(self):
        """Creativo test_servicios: POCT26-001, POCT26-002 y en noviembre vuelve a empezar."""
        serie()
        folios = [siguiente("pedidos", fecha=date(2026, 10, d)) for d in (1, 20)]
        folios.append(siguiente("pedidos", fecha=date(2026, 11, 2)))
        self.assertEqual(folios, ["POCT26-001", "POCT26-002", "PNOV26-001"])
        # Un documento con fecha de octubre capturado ya en noviembre sigue la serie de octubre.
        self.assertEqual(siguiente("pedidos", fecha=date(2026, 10, 31)), "POCT26-003")

    def test_reinicio_anual(self):
        serie("facturas", prefijo="F", formato="{prefijo}{anio}-{numero}", relleno=4, reinicio=Reinicio.ANUAL)
        folios = [siguiente("facturas", fecha=f) for f in (date(2026, 1, 5), date(2026, 12, 31), date(2027, 1, 1))]
        self.assertEqual(folios, ["F2026-0001", "F2026-0002", "F2027-0001"])

    def test_sin_reinicio_sigue_entre_anios(self):
        serie("clientes", prefijo="C-", formato="{prefijo}{numero}", relleno=4, reinicio=Reinicio.NUNCA)
        folios = [siguiente("clientes", fecha=f) for f in (date(2026, 12, 31), date(2027, 1, 1))]
        self.assertEqual(folios, ["C-0001", "C-0002"])
        self.assertEqual(Consecutivo.objects.get().periodo, "")

    def test_una_serie_para_varios_prefijos(self):
        """Creativo test_servicios: claves de cliente ODO-0656, MED-0657 con un solo número."""
        serie("clientes", prefijo="", formato="{prefijo}-{numero}", relleno=4, reinicio=Reinicio.NUNCA)
        fijar_ultimo("clientes", 655)
        claves = (siguiente("clientes", prefijo="ODO"), siguiente("clientes", prefijo="MED"))
        self.assertEqual(claves, ("ODO-0656", "MED-0657"))

    def test_series_independientes(self):
        serie("a", prefijo="A")
        serie("b", prefijo="B")
        dia = date(2026, 10, 8)
        self.assertEqual([siguiente("a", fecha=dia), siguiente("b", fecha=dia)], ["AOCT26-001", "BOCT26-001"])

    def test_fecha_con_hora_usa_el_dia_local(self):
        """Las 03:00 UTC del 1 de noviembre todavía son 31 de octubre en México: el folio es de octubre."""
        serie()
        self.assertEqual(siguiente("pedidos", fecha=datetime(2026, 11, 1, 3, 0, tzinfo=UTC)), "POCT26-001")
        self.assertEqual(siguiente("pedidos", fecha=datetime(2026, 11, 1, 3, 0)), "PNOV26-001")  # ingenua: tal cual

    def test_sin_fecha_es_hoy(self):
        serie("clientes", prefijo="C", formato="{prefijo}{anio}{mes}-{numero}", reinicio=Reinicio.MENSUAL)
        hoy = timezone.localdate()
        self.assertEqual(siguiente("clientes"), f"C{hoy:%Y%m}-001")

    def test_serie_desconocida(self):
        with self.assertRaises(SerieDesconocida):
            siguiente("nadie")
        self.assertFalse(Serie.objects.exists())

    @override_settings(DJANGOM={"FOLIOS_SERIES": {"cotizaciones": {"prefijo": "COT-", "relleno": 4}}})
    def test_serie_del_ajuste_se_crea_al_pedirla(self):
        self.assertEqual(siguiente("cotizaciones"), "COT-0001")
        self.assertEqual(siguiente("cotizaciones"), "COT-0002")
        self.assertEqual(Serie.objects.get().formato, "{prefijo}{numero}")

    @override_settings(DJANGOM={"FOLIOS_SERIES": {"cotizaciones": {"prefijo": "COT-", "relleno": 4}}})
    def test_la_base_manda_sobre_el_ajuste(self):
        serie("cotizaciones", prefijo="Q", formato="{prefijo}{numero}", relleno=2, reinicio=Reinicio.NUNCA)
        self.assertEqual(siguiente("cotizaciones"), "Q01")

    def test_ajuste_mal_configurado(self):
        malos = [
            {"x": {"prefijo": "X", "color": "rojo"}},
            {"x": {"formato": "{prefijo}"}},
            {"x": {"formato": "{numero}", "reinicio": "anual"}},
        ]
        for config in malos:
            with self.subTest(config=config), override_settings(DJANGOM={"FOLIOS_SERIES": config}):
                with self.assertRaises(ImproperlyConfigured):
                    siguiente("x")

    def test_rollback_reutiliza_el_numero(self):
        """Creativo H01: el folio del intento revertido no se gasta; el siguiente documento lo recibe."""
        serie()
        dia = date(2026, 10, 8)
        self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-001")
        with self.assertRaises(Revertir), transaction.atomic():
            self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-002")
            raise Revertir
        self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-002")

    def test_rollback_no_deja_serie_ni_consecutivo(self):
        """Creativo H12: un alta que no llega a guardarse no abre el consecutivo de su serie."""
        with override_settings(DJANGOM={"FOLIOS_SERIES": {"pedidos": MENSUAL}}):
            with self.assertRaises(Revertir), transaction.atomic():
                siguiente("pedidos", fecha=date(2026, 10, 8))
                raise Revertir
        self.assertFalse(Consecutivo.objects.exists())
        self.assertFalse(Serie.objects.exists())


class FijarUltimoTest(TestCase):
    def setUp(self):
        serie()

    def test_el_siguiente_sigue_al_importado(self):
        """Creativo test_importador: tras importar POCT26-018, el CRM sigue con POCT26-019."""
        self.assertEqual(fijar_ultimo("pedidos", 18, fecha=date(2026, 10, 1)), 18)
        self.assertEqual(siguiente("pedidos", fecha=date(2026, 10, 15)), "POCT26-019")
        self.assertEqual(siguiente("pedidos", fecha=date(2026, 9, 15)), "PSEP26-001")  # otro periodo, intacto

    def test_nunca_baja_el_contador(self):
        dia = date(2026, 10, 1)
        fijar_ultimo("pedidos", 30, fecha=dia)
        self.assertEqual(fijar_ultimo("pedidos", 12, fecha=dia), 30)
        self.assertEqual(fijar_ultimo("pedidos", 30, fecha=dia), 30)
        self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-031")
        self.assertEqual(fijar_ultimo("pedidos", 0, fecha=dia), 31)

    def test_numero_invalido(self):
        for malo in (-1, 2.5, "7", True, None):
            with self.subTest(numero=malo), self.assertRaises(ValueError):
                fijar_ultimo("pedidos", malo)

    def test_serie_desconocida(self):
        with self.assertRaises(SerieDesconocida):
            fijar_ultimo("nadie", 3)


class TransaccionRealTest(TransactionTestCase):
    """Sin la transacción envolvente de TestCase: la regla y el rollback contra commits reales."""

    def test_fuera_de_una_transaccion_no_da_folio(self):
        serie()
        with self.assertRaises(TransactionManagementError):
            siguiente("pedidos", fecha=date(2026, 10, 8))
        self.assertFalse(Consecutivo.objects.exists())

    def test_rollback_de_la_transaccion_del_documento(self):
        serie()
        dia = date(2026, 10, 8)
        with transaction.atomic():
            self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-001")
        with self.assertRaises(Revertir), transaction.atomic():
            self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-002")
            raise Revertir
        self.assertEqual(Consecutivo.objects.get().ultimo, 1)
        with transaction.atomic():
            self.assertEqual(siguiente("pedidos", fecha=dia), "POCT26-002")

    def test_fijar_ultimo_no_necesita_transaccion(self):
        serie()
        self.assertEqual(fijar_ultimo("pedidos", 5, fecha=date(2026, 10, 1)), 5)
        self.assertEqual(Consecutivo.objects.get().ultimo, 5)


def _admite_hilos(alias: str) -> bool:
    """Postgres siempre; SQLite solo en archivo (en memoria, los hilos chocan con «table is locked» sin esperar)."""
    conexion = connections[alias]
    if conexion.vendor == "postgresql":
        return True
    return conexion.vendor == "sqlite" and not conexion.is_in_memory_db()


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
class ConcurrenciaTest(TransactionTestCase):
    """N altas a la vez reciben N folios distintos y consecutivos (Creativo CarrerasEnPostgresTest).

    En Postgres serializa el select_for_update; en SQLite (alias «hilos», en archivo y con transaction_mode IMMEDIATE)
    el candado de escritura que toma cada transacción al empezar."""

    databases = {"hilos"}
    HILOS = 8

    def a_la_vez(self, tarea, veces):
        """Corre `tarea` en hilos que arrancan juntos; devuelve (resultados, errores)."""
        barrera = threading.Barrier(veces)
        resultados, errores = [None] * veces, []

        def correr(i):
            try:
                barrera.wait()
                resultados[i] = tarea()
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=correr, args=(i,)) for i in range(veces)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(timeout=60)
        return resultados, errores

    def alta(self, clave="pedidos"):
        dia = date(2026, 10, 8)

        def documento():
            with transaction.atomic(using="hilos"):
                folio = siguiente(clave, fecha=dia, using="hilos")
                time.sleep(0.05)  # ensancha la ventana: los demás hilos piden su folio mientras éste sigue abierto
                return folio

        return documento

    def esperados(self):
        return [f"POCT26-{n:03d}" for n in range(1, self.HILOS + 1)]

    def test_n_hilos_reciben_n_folios_consecutivos(self):
        Serie.objects.using("hilos").create(clave="pedidos", **MENSUAL)
        Consecutivo.objects.using("hilos").create(serie=Serie.objects.using("hilos").get(), periodo="2026-10")
        resultados, errores = self.a_la_vez(self.alta(), self.HILOS)
        self.assertEqual(errores, [])
        self.assertEqual(sorted(resultados), self.esperados())
        self.assertEqual(Consecutivo.objects.using("hilos").get().ultimo, self.HILOS)

    def test_n_hilos_crean_la_serie_y_el_periodo_una_vez(self):
        """Ni la serie del ajuste ni el consecutivo del mes existen: todos los hilos intentan crearlos a la vez."""
        with override_settings(DJANGOM={"FOLIOS_SERIES": {"pedidos": MENSUAL}}):
            resultados, errores = self.a_la_vez(self.alta(), self.HILOS)
        self.assertEqual(errores, [])
        self.assertEqual(sorted(resultados), self.esperados())
        self.assertEqual(Serie.objects.using("hilos").count(), 1)
        self.assertEqual(Consecutivo.objects.using("hilos").get().ultimo, self.HILOS)

    def test_los_revertidos_no_dejan_huecos(self):
        """La mitad de las altas falla después de pedir su folio: los que se guardan quedan 1..N/2 sin huecos."""
        Serie.objects.using("hilos").create(clave="pedidos", **MENSUAL)
        dia = date(2026, 10, 8)
        contador = iter(range(self.HILOS))
        candado = threading.Lock()

        def documento():
            with candado:
                falla = next(contador) % 2 == 1
            with transaction.atomic(using="hilos"):
                folio = siguiente("pedidos", fecha=dia, using="hilos")
                time.sleep(0.02)
                if falla:
                    raise Revertir
                return folio

        resultados, errores = self.a_la_vez(documento, self.HILOS)
        self.assertEqual(len(errores), self.HILOS // 2)
        self.assertTrue(all(isinstance(e, Revertir) for e in errores))
        guardados = sorted(r for r in resultados if r)
        self.assertEqual(guardados, [f"POCT26-{n:03d}" for n in range(1, self.HILOS // 2 + 1)])
