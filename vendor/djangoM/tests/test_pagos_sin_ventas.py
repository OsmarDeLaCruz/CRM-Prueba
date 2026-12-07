"""djangom.pagos sin djangom.ventas (T2-01, auditoría de CRM 2026-11-08: Creativo y hatch-crm escribieron su propia
tabla de pagos porque la FK `Pago.venta` exigía ventas y catálogo).

Un proceso aparte con tests/settings_pagos_sin_ventas.py (sin ventas, catálogo ni lo que cuelga de ellos) migra de
cero, registra el pedido propio del CRM por la FK (`PAGOS_MODELO_VENTA`) y una orden por la referencia genérica, cobra,
aplica un anticipo, revierte y consulta saldos: en la base y en Python, que tienen que dar lo mismo.
Con DJANGOM_PG corre en Postgres, en una base de prueba propia del proceso (auditoría 2026-11-08: siempre iba a SQLite).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase, override_settings

_SIN_VENTAS = r"""
import json
from datetime import date
from decimal import Decimal as D

import django

django.setup()

from django.db import connection

# Base de prueba nueva con migraciones reales: :memory: en SQLite y una propia en Postgres con DJANGOM_PG.
base_original = connection.creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import F, ProtectedError
from django.test import Client
from django.urls import reverse

from djangom.contactos import servicios as contactos
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.fuentes import Fuente, fuente_del_pago, registrar_fuente
from djangom.pagos.models import AcumuladoVenta, Pago
from tests.pagos_sin_ventas.models import Orden, Pedido

registrar_fuente(Fuente(
    modelo=Pedido, direccion="cobro", contacto="cliente", abiertos=lambda qs: qs, fecha=lambda d: d.fecha,
    cancelado=lambda d: None, dias_credito=lambda d: 0, titulo=lambda d: f"Pedido {d.folio}", campo_pago="venta",
    fecha_sql=F("fecha"), vence_sql=F("fecha"), acumulado="acumulado_cobros",
))
registrar_fuente(Fuente(
    modelo=Orden, direccion="cobro", contacto="cliente", abiertos=lambda qs: qs, fecha=lambda d: d.fecha,
    cancelado=lambda d: None, dias_credito=lambda d: 0, titulo=lambda d: f"Orden {d.folio}",
))

jefa = get_user_model().objects.create_superuser("jefa", "jefa@example.com", "x")
cliente = contactos.crear(jefa, {"tipo": "persona", "nombre": "Cliente Uno"})
pedido = Pedido.objects.create(folio="P-1", cliente=cliente, fecha=date(2026, 1, 15), total=D("1000.00"))
orden = Orden.objects.create(folio="O-1", cliente=cliente, fecha=date(2026, 1, 15), total=D("300.00"))

recibo = pagos.registrar_cobro(
    cliente, "1500", documentos=[(pedido, "400"), (orden, "100")], anticipo=True, forma_pago="03", usuario=jefa
)
anticipo = next(p for p in recibo if p.tipo == "anticipo")
pagos.aplicar_anticipo(anticipo, pedido, "250", jefa)
abono_pedido = next(p for p in recibo if p.venta_id == pedido.pk)
antes = {"pedido": str(pagos.saldo_de(pedido)), "orden": str(pagos.saldo_de(orden))}
pagos.revertir(abono_pedido, "Se capturó en el pedido equivocado", jefa)

def lista(pendientes):
    return sorted((str(p.documento), str(p.saldo)) for p in pendientes)

borrado = "se borró"
try:
    pedido.delete()
except ProtectedError:
    borrado = "protegido"

navegador = Client()
navegador.force_login(jefa)
print(json.dumps({
    "ventas": apps.is_installed("djangom.ventas"),
    "antes": antes,
    "despues": {"pedido": str(pagos.saldo_de(pedido)), "orden": str(pagos.saldo_de(orden))},
    "en_sql": lista(saldos.Pendientes("cobro")),
    "en_python": lista(saldos._pendientes_en_python("cobro", al=date.today())),
    "acumulado": str(AcumuladoVenta.objects.get(venta=pedido).cobrado),
    "fuentes": sorted(type(fuente_del_pago(p)).__name__ + ":" + fuente_del_pago(p).modelo.__name__
                      for p in Pago.objects.exclude(venta=None, documento_tipo=None)),
    "por_fk": Pago.objects.filter(venta=pedido).count(),
    "borrado": borrado,
    "bandeja": navegador.get(reverse("djangom_pagos:bandeja")).status_code,
    "motor": connection.vendor,
}))
connection.creation.destroy_test_db(base_original, verbosity=0)
"""


class PagosSinVentasTests(SimpleTestCase):
    def test_cobra_saldo_y_bandeja_sin_ventas(self):
        raiz = Path(__file__).resolve().parent.parent
        entorno = dict(os.environ) | {"PYTHONPATH": str(raiz), "DJANGO_SETTINGS_MODULE": "tests.settings_pagos_sin_ventas"}
        resultado = subprocess.run(
            [sys.executable, "-c", _SIN_VENTAS], cwd=raiz, capture_output=True, text=True, env=entorno, timeout=300,
            check=False,
        )  # fmt: skip
        self.assertEqual(resultado.returncode, 0, resultado.stderr[-3000:])
        salida = json.loads(resultado.stdout.strip().splitlines()[-1])
        self.assertFalse(salida["ventas"])
        # Dorados: pedido 1000 − 400 − 250 del anticipo = 350; orden 300 − 100 = 200. Revertir los 400 deja 750.
        self.assertEqual(salida["antes"], {"pedido": "350.00", "orden": "200.00"})
        self.assertEqual(salida["despues"], {"pedido": "750.00", "orden": "200.00"})
        self.assertEqual(salida["en_sql"], [["O-1", "200.00"], ["P-1", "750.00"]])
        self.assertEqual(salida["en_python"], salida["en_sql"])
        self.assertEqual(salida["acumulado"], "250.00")  # 400 + 250 − 400 del reverso
        self.assertEqual(salida["fuentes"], ["Fuente:Orden", "Fuente:Pedido", "Fuente:Pedido", "Fuente:Pedido"])
        self.assertEqual(salida["por_fk"], 3)
        self.assertEqual(salida["borrado"], "protegido")
        self.assertEqual(salida["bandeja"], 200)
        self.assertEqual(salida["motor"], "postgresql" if os.environ.get("DJANGOM_PG") else "sqlite")


class DestinoConVentasTests(SimpleTestCase):
    """Con djangom.ventas instalado la FK tiene que ser suya: ventas lee `venta.pagos` y su acumulado."""

    def test_revisa_destino(self):
        from djangom.pagos.apps import _revisar_destino

        self.assertEqual(_revisar_destino(), [])
        with override_settings(DJANGOM={"PAGOS_MODELO_VENTA": "crm.Pedido"}):
            errores = _revisar_destino()
        self.assertEqual([e.id for e in errores], ["djangom_pagos.E001"])
