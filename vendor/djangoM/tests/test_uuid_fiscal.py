"""djangom.uuid_fiscal: un mismo CFDI no vive a la vez como gasto y como factura de proveedor, porque se contaría dos veces.

Las carreras corren sobre el alias «hilos» (ver tests/test_inventario_hilos.py). `test_la_segunda_alta_espera` es la que
demuestra el candado en Postgres; en SQLite pasa por transaction_mode IMMEDIATE, que forma a las dos sin él.
"""

import json
import os
import subprocess
import sys
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections, models, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from djangom import acciones, contexto, permisos, uuid_fiscal
from djangom.compras import facturas
from djangom.compras.models import FacturaProveedor
from djangom.contactos.models import Contacto
from djangom.gastos import servicios as gastos
from djangom.gastos.models import CategoriaGasto, Gasto
from djangom.organizacion.models import Membresia, Organizacion
from djangom.organizacion.servicios import asignar_huerfanos
from djangom.pagos.models import Pago
from djangom.permisos import registro
from tests.gastos_base import CFDI, RFC_EMPRESA, RFC_PROVEEDOR
from tests.test_folios import _admite_hilos

User = get_user_model()
UUID = "6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B"
FECHA = date(2026, 10, 5)
AJUSTES = {
    "GASTOS_RFC_EMPRESA": RFC_EMPRESA, "COMPRAS_RFC_EMPRESA": RFC_EMPRESA, "COMPRAS_INVENTARIO": False,
    "ADJUNTOS_MODELOS": ["djangom_compras.facturaproveedor", "djangom_gastos.gasto"],
    "ADJUNTOS_EXTENSIONES": ["pdf", "xml"],
}  # fmt: skip


def xml() -> bytes:
    return (CFDI / "factura.xml").read_bytes()


class Altas:
    """Un gasto y una factura capturados a mano, con lo mínimo."""

    def alta_gasto(self, usuario=None, **datos):
        campos = {
            "categoria": self.categoria,
            "concepto": "Taxi",
            "fecha": FECHA,
            "importe": Decimal("116.00"),
            **datos,
        }
        return gastos.crear(usuario or self.ana, campos)

    def alta_factura(self, usuario=None, **datos):
        campos = {"proveedor": self.proveedor, "serie": "A", "folio": "7", "fecha": FECHA, "total": "116.00",
                  "traslados": "16.00", **datos}  # fmt: skip
        return facturas.registrar_factura(usuario or self.ana, campos)


@override_settings(DJANGOM=AJUSTES, ROOT_URLCONF="tests.gastos_urls")
class Base(Altas, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol(
            "captura",
            "Captura",
            {"gastos": "administrar", "compras": "editar", "contactos": "ver", "adjuntos": "editar"},
        )
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = User.objects.create_user("ana", password="x")
        cls.beto = User.objects.create_user("beto", password="x")
        permisos.asignar_rol(cls.ana, "captura")
        permisos.asignar_rol(cls.beto, "captura")
        cls.categoria = CategoriaGasto.objects.create(nombre="Varios", exige_comprobante=False)
        cls.proveedor = Contacto.objects.create(
            nombre="Proveedora", rfc=RFC_PROVEEDOR, es_cliente=False, es_proveedor=True
        )

    def assertOcupado(self, alta, donde, **datos):
        with self.assertRaises(ValidationError) as caso:
            alta(**datos)
        self.assertIn(donde, caso.exception.message_dict["uuid"][0])


class CruceTests(Base):
    def test_gasto_con_el_uuid_de_una_factura_viva(self):
        self.alta_factura(uuid=UUID)
        self.assertOcupado(self.alta_gasto, "compras (Factura A-7)", uuid=UUID)
        self.assertFalse(Gasto.objects.exists())

    def test_factura_con_el_uuid_de_un_gasto_vivo(self):
        gasto = self.alta_gasto(uuid=UUID)
        self.assertOcupado(self.alta_factura, f"gastos ({gasto.folio})", uuid=UUID)
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_por_xml_en_los_dos(self):
        gastos.crear(self.ana, {"categoria": self.categoria}, xml=xml())
        with self.assertRaises(ValidationError) as caso:
            facturas.registrar_factura(self.ana, {"proveedor": self.proveedor}, xml=xml())
        self.assertIn("gastos (", caso.exception.message_dict["uuid"][0])

    def test_sin_uuid_no_se_cruza(self):
        self.alta_factura()
        self.alta_gasto()
        self.assertEqual((Gasto.objects.count(), FacturaProveedor.objects.count()), (1, 1))

    def test_al_editar_un_gasto_al_uuid_de_una_factura(self):
        self.alta_factura(uuid=UUID)
        gasto = self.alta_gasto()
        self.assertOcupado(lambda: gastos.editar(gasto, self.ana, {"uuid": UUID}), "compras (Factura A-7)")

    def test_por_acciones_con_el_mismo_error(self):
        self.alta_factura(uuid=UUID)
        entrada = {"categoria": self.categoria.pk, "concepto": "Taxi", "fecha": "2026-10-05", "importe": "116.00"}
        with self.assertRaises(acciones.ErrorDeAccion) as caso:
            acciones.ejecutar("gastos.crear", self.ana, {**entrada, "uuid": f"  {UUID.lower()} "}, via="mcp")
        self.assertIn("compras (Factura A-7)", caso.exception.mensaje)


class ComparacionTests(Base):
    def test_sin_importar_mayusculas_ni_espacios_en_lo_capturado(self):
        self.alta_factura(uuid=f"  {UUID.lower()}\t")
        self.assertOcupado(self.alta_gasto, "compras", uuid=f" {UUID.title()} ")

    def test_sin_importar_mayusculas_en_lo_guardado(self):
        factura = self.alta_factura()
        FacturaProveedor.objects.filter(pk=factura.pk).update(uuid=UUID.lower())
        self.assertOcupado(self.alta_gasto, "compras", uuid=UUID)

    def test_otro_uuid_no_choca(self):
        self.alta_factura(uuid=UUID)
        self.assertEqual(self.alta_gasto(uuid=UUID.replace("6F1D", "7F1D")).estado, "borrador")


class LiberacionTests(Base):
    def test_cancelar_el_gasto_libera(self):
        gastos.cancelar(self.alta_gasto(uuid=UUID), self.ana, "Era factura")
        self.assertEqual(self.alta_factura(uuid=UUID).uuid, UUID)

    def test_cancelar_la_factura_libera(self):
        facturas.cancelar_factura(self.alta_factura(uuid=UUID), self.ana, "Era gasto")
        self.assertEqual(self.alta_gasto(uuid=UUID).uuid, UUID)

    def test_borrar_libera(self):
        Gasto.objects.filter(pk=self.alta_gasto(uuid=UUID).pk).delete()
        factura = self.alta_factura(uuid=UUID)
        FacturaProveedor.objects.filter(pk=factura.pk).delete()
        self.assertEqual(self.alta_gasto(uuid=UUID).uuid, UUID)

    def test_rechazar_no_libera(self):
        gasto = gastos.enviar(self.alta_gasto(uuid=UUID), self.ana)
        gastos.rechazar(gasto, self.beto, "Falta firma")
        self.assertOcupado(self.alta_factura, "gastos (", uuid=UUID)


class DatosPreviosTests(Base):
    """Lo que ya estaba repetido antes de esta regla ni se toca ni rompe."""

    def setUp(self):
        self.factura = self.alta_factura()
        self.gasto = self.alta_gasto()
        FacturaProveedor.objects.filter(pk=self.factura.pk).update(uuid=UUID)
        Gasto.objects.filter(pk=self.gasto.pk).update(uuid=UUID)

    def test_el_gasto_repetido_se_sigue_moviendo(self):
        gasto = gastos.editar(self.gasto, self.ana, {"concepto": "Otro"})
        gasto = gastos.enviar(gasto, self.ana)
        gasto = gastos.aprobar(gasto, self.beto)
        self.assertEqual((gasto.estado, gasto.uuid), ("aprobado", UUID))

    def test_se_puede_cancelar_cualquiera(self):
        gastos.cancelar(self.gasto, self.ana, "Duplicado")
        facturas.cancelar_factura(self.factura, self.ana, "Duplicado")
        self.assertEqual(self.alta_gasto(uuid=UUID).uuid, UUID)

    def test_mismo_uuid_en_otra_forma_no_cuenta_como_nuevo(self):
        Gasto.objects.filter(pk=self.gasto.pk).update(uuid=UUID.lower())
        self.assertEqual(gastos.editar(self.gasto, self.ana, {"uuid": f" {UUID} "}).uuid, UUID)


class OrganizacionTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.norte = Organizacion.objects.create(nombre="Norte", rfc=RFC_EMPRESA, prefijo_folios="NOR")
        cls.sur = Organizacion.objects.create(nombre="Sur", rfc="OTR010101AB3", prefijo_folios="SUR")
        Membresia.objects.create(usuario=cls.ana, organizacion=cls.norte)
        Membresia.objects.create(usuario=cls.beto, organizacion=cls.sur)

    def test_en_otra_organizacion_no_choca(self):
        factura = self.alta_factura(self.ana, uuid=UUID)
        gasto = self.alta_gasto(self.beto, uuid=UUID)
        self.assertEqual((factura.organizacion, gasto.organizacion), (self.norte, self.sur))

    def test_en_la_misma_choca(self):
        self.alta_factura(self.ana, uuid=UUID)
        self.assertOcupado(self.alta_gasto, "compras", usuario=self.ana, uuid=UUID)

    def test_lo_sin_organizacion_ocupa_en_todas(self):
        factura = self.alta_factura(self.ana, uuid=UUID)
        FacturaProveedor.objects.filter(pk=factura.pk).update(organizacion=None)
        self.assertOcupado(self.alta_gasto, "compras", usuario=self.beto, uuid=UUID)

    def exigir_sin_organizacion(self, activa):
        with contexto.usar(organizacion=activa.pk), transaction.atomic():
            uuid_fiscal.exigir_libre(UUID, None, modulo="gastos", using="default")

    def test_sin_organizacion_revisa_todas_sin_decir_folio_ajeno(self):
        """Decisión uuid-huerfano (2026-11-08): sin organización no basta la activa; el choque con otra no da su folio."""
        self.alta_factura(self.ana, uuid=UUID)
        with self.assertRaises(ValidationError) as caso:
            self.exigir_sin_organizacion(self.sur)
        mensaje = caso.exception.message_dict["uuid"][0]
        self.assertIn("otra organización", mensaje)
        self.assertNotIn("A-7", mensaje)
        self.assertNotIn("compras", mensaje)

    def test_sin_organizacion_contra_otro_sin_organizacion_si_dice_donde(self):
        factura = self.alta_factura(self.ana, uuid=UUID)
        FacturaProveedor.objects.filter(pk=factura.pk).update(organizacion=None)
        with self.assertRaises(ValidationError) as caso:
            self.exigir_sin_organizacion(self.sur)
        self.assertIn("compras (Factura A-7)", caso.exception.message_dict["uuid"][0])

    def test_la_factura_repetida_de_otra_organizacion_no_da_su_folio(self):
        """Consejo sobre 3dbf07a: el UUID repetido dentro de compras no dice el título (serie y folio) de la factura de
        otra organización; en la misma sí lo dice."""
        self.alta_factura(self.ana, uuid=UUID)
        with self.assertRaises(ValidationError) as caso:
            self.alta_factura(self.beto, uuid=UUID, folio="8")
        mensaje = caso.exception.message_dict["uuid"][0]
        self.assertIn("otra organización", mensaje)
        self.assertNotIn("A-7", mensaje)
        with self.assertRaises(ValidationError) as caso:
            self.alta_factura(self.ana, uuid=UUID, folio="8")
        self.assertIn("A-7", caso.exception.message_dict["uuid"][0])

    def huerfano(self, uuid):
        """Un gasto de antes de las organizaciones: se da de alta sin UUID y se le pone luego, sin pasar por la regla."""
        gasto = self.alta_gasto(self.ana)
        Gasto.objects.filter(pk=gasto.pk).update(organizacion=None, uuid=uuid)
        return gasto

    def test_asignar_huerfanos_omite_el_uuid_que_ya_vive_en_la_organizacion(self):
        """Decisión uuid-huerfano (2026-11-08): asignar no deja el mismo CFDI dos veces en una organización."""
        self.alta_factura(self.ana, uuid=UUID)
        choca, libre = self.huerfano(UUID), self.huerfano(UUID.replace("6F1D", "7F1D"))
        hecho = asignar_huerfanos(self.norte, self.ana)
        self.assertEqual(hecho["omitidos"], {"djangom_gastos.gasto": [choca.pk]})
        self.assertEqual(hecho["asignados"]["djangom_gastos.gasto"], 1)
        choca.refresh_from_db()
        libre.refresh_from_db()
        self.assertEqual((choca.organizacion, libre.organizacion), (None, self.norte))

    def test_asignar_huerfanos_omite_dos_huerfanos_con_el_mismo_uuid(self):
        factura = self.alta_factura(self.ana, uuid=UUID.lower())
        FacturaProveedor.objects.filter(pk=factura.pk).update(organizacion=None)
        gasto = self.huerfano(UUID)
        hecho = asignar_huerfanos(self.sur, self.beto)
        esperado = {"djangom_gastos.gasto": [gasto.pk], "djangom_compras.facturaproveedor": [factura.pk]}
        self.assertEqual(hecho["omitidos"], esperado)
        self.assertFalse(FacturaProveedor.objects.filter(organizacion__isnull=False).exists())


    def test_asignar_huerfanos_omite_iguales_del_mismo_modulo(self):
        """Consejo sobre 3dbf07a: dentro de un módulo el índice único distingue mayúsculas, así que un huérfano en
        minúsculas puede repetir el UUID de otro huérfano o de un documento de la organización. Se omiten."""
        dentro = self.alta_gasto(self.ana, uuid=UUID)
        contra_dentro = self.huerfano(UUID.lower())
        par = (self.huerfano(UUID.replace("6F1D", "7F1D")), self.huerfano(UUID.replace("6F1D", "7F1D").lower()))
        hecho = asignar_huerfanos(self.norte, self.ana)
        self.assertEqual(hecho["omitidos"], {"djangom_gastos.gasto": sorted([contra_dentro.pk, *(g.pk for g in par)])})
        self.assertEqual(Gasto.objects.filter(organizacion=self.norte).get(), dentro)

    def test_asignar_huerfanos_omite_la_factura_huerfana_contra_un_gasto_de_la_organizacion(self):
        self.alta_gasto(self.ana, uuid=UUID)
        factura = self.alta_factura(self.ana)
        FacturaProveedor.objects.filter(pk=factura.pk).update(organizacion=None, uuid=UUID)
        hecho = asignar_huerfanos(self.norte, self.ana)
        self.assertEqual(hecho["omitidos"], {"djangom_compras.facturaproveedor": [factura.pk]})

    def test_asignar_huerfanos_deja_sin_organizacion_los_pagos_del_omitido(self):
        """Consejo sobre 3dbf07a: el pago de una factura omitida se queda sin organización con ella; el de una asignada
        pasa con la suya."""
        self.alta_gasto(self.ana, uuid=UUID)
        omitida, libre = self.alta_factura(self.ana), self.alta_factura(self.ana, folio="8")
        pago = facturas.pagar_factura(omitida, self.ana, "16.00", forma_pago="03")[0]
        otro = facturas.pagar_factura(libre, self.ana, "16.00", forma_pago="03")[0]
        FacturaProveedor.objects.filter(pk__in=[omitida.pk, libre.pk]).update(organizacion=None)
        FacturaProveedor.objects.filter(pk=omitida.pk).update(uuid=UUID)
        models.QuerySet(Pago).filter(pk__in=[pago.pk, otro.pk]).update(organizacion=None)
        hecho = asignar_huerfanos(self.norte, self.ana)
        self.assertEqual(hecho["omitidos"]["djangom_pagos.pago"], [pago.pk])
        self.assertEqual(Pago.objects.get(pk=pago.pk).organizacion, None)
        self.assertEqual(Pago.objects.get(pk=otro.pk).organizacion, self.norte)

    def test_asignar_huerfanos_deja_fuera_el_pago_creado_tras_la_foto(self):
        """Consejo sobre 3b22ef7: un pago creado en paralelo sobre un documento omitido, entre la foto de choques y el
        UPDATE, tampoco recibe la organización: la exclusión es un filtro que el UPDATE evalúa al correr."""
        self.alta_gasto(self.ana, uuid=UUID)
        omitida = self.alta_factura(self.ana)
        FacturaProveedor.objects.filter(pk=omitida.pk).update(organizacion=None, uuid=UUID)
        from djangom.organizacion import servicios as org

        listar_original = org.modelos_con_organizacion
        tardios = []

        def pago_en_paralelo_antes_del_update():
            # La segunda llamada es la del recorrido de UPDATE: la primera arma lo que se excluye.
            if len(tardios) == 0 and getattr(pago_en_paralelo_antes_del_update, "vista", False):
                tardio = facturas.pagar_factura(omitida, self.ana, "16.00", forma_pago="03")[0]
                models.QuerySet(Pago).filter(pk=tardio.pk).update(organizacion=None)
                tardios.append(tardio.pk)
            pago_en_paralelo_antes_del_update.vista = True
            return listar_original()

        with mock.patch.object(org, "modelos_con_organizacion", pago_en_paralelo_antes_del_update):
            hecho = asignar_huerfanos(self.norte, self.ana)
        self.assertEqual(Pago.objects.get(pk=tardios[0]).organizacion, None)
        self.assertIn(tardios[0], hecho["omitidos"]["djangom_pagos.pago"])

class RegistroTests(Base):
    def test_sin_el_otro_modulo_registrado_no_se_revisa(self):
        self.alta_factura(uuid=UUID)
        solo = {"gastos": uuid_fiscal._REGISTROS["gastos"]}
        with mock.patch.dict(uuid_fiscal._REGISTROS, solo, clear=True):
            self.assertEqual(self.alta_gasto(uuid=UUID).uuid, UUID)


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES)
class CarreraTests(Altas, TransactionTestCase):
    databases = {"hilos"}

    def setUp(self):
        self.ana = User.objects.create_user("ana", password="x")
        self.categoria = CategoriaGasto.objects.create(nombre="Varios", exige_comprobante=False)
        self.proveedor = Contacto.objects.create(
            nombre="Proveedora", rfc=RFC_PROVEEDOR, es_cliente=False, es_proveedor=True
        )

    def en_hilo(self, tarea, errores, barrera=None):
        def correr():
            try:
                if barrera is not None:
                    barrera.wait()
                tarea()
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=correr)
        hilo.start()
        return hilo

    def assertSegundaEspera(self, primera, segunda, donde):
        errores = []
        with transaction.atomic(using="hilos"):
            primera()
            hilo = self.en_hilo(segunda, errores)
            hilo.join(timeout=1)
            self.assertTrue(hilo.is_alive(), f"La segunda alta no esperó a la primera: {errores}")
        hilo.join(timeout=60)
        self.assertEqual(len(errores), 1)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertIn(donde, errores[0].message_dict["uuid"][0])

    def test_la_segunda_alta_espera_primero_gasto(self):
        self.assertSegundaEspera(lambda: self.alta_gasto(uuid=UUID), lambda: self.alta_factura(uuid=UUID), "gastos (")
        self.assertEqual((Gasto.objects.count(), FacturaProveedor.objects.count()), (1, 0))

    def test_la_segunda_alta_espera_primero_factura(self):
        self.assertSegundaEspera(lambda: self.alta_factura(uuid=UUID), lambda: self.alta_gasto(uuid=UUID), "compras (")
        self.assertEqual((Gasto.objects.count(), FacturaProveedor.objects.count()), (0, 1))

    def test_a_la_vez_solo_pasa_una(self):
        for vuelta in range(5):
            with self.subTest(vuelta=vuelta):
                uuid = UUID.replace("6F1D", f"{vuelta:04X}")
                errores, barrera = [], threading.Barrier(2)
                hilos = [
                    self.en_hilo(lambda u=uuid: self.alta_gasto(uuid=u), errores, barrera),
                    self.en_hilo(lambda u=uuid, f=str(vuelta): self.alta_factura(uuid=u, folio=f), errores, barrera),
                ]  # fmt: skip
                for hilo in hilos:
                    hilo.join(timeout=60)
                self.assertEqual(len(errores), 1, errores)
                self.assertIsInstance(errores[0], ValidationError)
                vivos = Gasto.objects.filter(uuid=uuid).count() + FacturaProveedor.objects.filter(uuid=uuid).count()
                self.assertEqual(vivos, 1)

    def test_fuera_de_transaccion_es_error_de_programacion(self):
        with self.assertRaises(RuntimeError):
            uuid_fiscal.exigir_libre(UUID, None, modulo="gastos", using="hilos")


# Corre en un proceso aparte con el otro módulo fuera de INSTALLED_APPS: registra dos veces el mismo UUID en el suyo.
_SOLO = """
import json, django
django.setup()
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from djangom import uuid_fiscal

call_command("migrate", run_syncdb=True, verbosity=0)
usuario = get_user_model().objects.create_user("ana", password="x")
UUID = "6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B"


def gasto():
    from djangom.gastos import servicios
    from djangom.gastos.models import CategoriaGasto

    categoria = CategoriaGasto.objects.create(nombre=f"Varios {CategoriaGasto.objects.count()}", exige_comprobante=False)
    datos = {"categoria": categoria, "concepto": "Taxi", "importe": "116.00", "uuid": UUID}
    return servicios.crear(usuario, datos)


def factura():
    from datetime import date
    from djangom.compras import facturas
    from djangom.contactos.models import Contacto

    proveedor, _ = Contacto.objects.get_or_create(nombre="Proveedora", es_proveedor=True, es_cliente=False)
    datos = {"proveedor": proveedor, "folio": "1", "fecha": date(2026, 10, 5), "total": "116.00", "uuid": UUID}
    return facturas.registrar_factura(usuario, datos)


alta = gasto if "djangom.gastos" in django.conf.settings.INSTALLED_APPS else factura
alta()
try:
    alta()
    repetido = ""
except ValidationError as error:
    repetido = error.message_dict["uuid"][0]
print(json.dumps({"registros": sorted(uuid_fiscal._REGISTROS), "repetido": repetido}))
"""


class SinElOtroModuloTests(TestCase):
    def correr_sin(self, modulo: str) -> dict:
        raiz = Path(__file__).resolve().parent.parent
        entorno = {k: v for k, v in os.environ.items() if k != "DJANGOM_PG"}
        entorno |= {"PYTHONPATH": str(raiz), "DJANGO_SETTINGS_MODULE": "tests.settings_sin_modulo",
                    "DJANGOM_SIN_MODULO": modulo}  # fmt: skip
        resultado = subprocess.run(
            [sys.executable, "-c", _SOLO], cwd=raiz, capture_output=True, text=True, env=entorno, timeout=300, check=False
        )  # fmt: skip
        self.assertEqual(resultado.returncode, 0, resultado.stderr[-2000:])
        return json.loads(resultado.stdout.strip().splitlines()[-1])

    def test_gastos_sin_compras(self):
        salida = self.correr_sin("djangom.compras")
        self.assertEqual(salida["registros"], ["gastos"])
        self.assertIn("en otro gasto", salida["repetido"])

    def test_compras_sin_gastos(self):
        salida = self.correr_sin("djangom.gastos")
        self.assertEqual(salida["registros"], ["compras"])
        self.assertIn("ya está registrado", salida["repetido"])
