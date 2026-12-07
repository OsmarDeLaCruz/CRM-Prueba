"""Importación desde Supabase, bloque 6: costos de venta, esquemas y comisiones, historial de costos y de claves."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from djangom.auditoria.models import Registro
from djangom.catalogo.models import Producto

from finanzas.models import Comision, CostoVenta, EsquemaComision, PartidaCosto
from nucleo.tests.test_importar_supabase_3 import CLI, PROD, VEND, u
from nucleo.tests.test_importar_supabase_5 import FILAS as FILAS_5
from operacion.models import Remision

CV1, CV2, CV3, CV4 = (u(n, 40) for n in (1, 2, 3, 4))
REM1 = u(1, 22)


def costo(id_, folio, documento_id, tipo="cotizacion", **extra):
    base = {"id": id_, "documento_tipo": tipo, "documento_id": documento_id, "folio": folio, "cliente_id": CLI,
            "vendedor_id": VEND, "fecha": "2026-10-03", "moneda": "MXN", "ingreso_total": 400.0, "costo_estimado": 250.0,
            "costo_real": 260.0, "utilidad_real": 140.0, "estado_revision": "confirmado", "revisado_por": VEND,
            "revisado_en": "2026-10-10T10:00:00+00:00", "cobrada_en": "2026-10-12T10:00:00+00:00", "cancelada_en": None,
            "created_at": "2026-10-03T09:00:00+00:00", "updated_at": "2026-10-10T09:00:00+00:00"}
    return {**base, **extra}


FILAS = {
    **FILAS_5,
    "costos_venta": [
        costo(CV1, "38604", u(5, 7), ingreso_total=100.0),         # la versión 1 de 38604: la vigente es la V2
        costo(CV2, "38604-V2", u(6, 7)),
        costo(CV3, "1576", REM1, tipo="remision", costo_real=None, utilidad_real=None, estado_revision="pendiente", cobrada_en=None),
        costo(CV4, "38601", u(2, 7), vendedor_id=u(99), costo_estimado=10.0),
    ],
    "costos_venta_partidas": [
        {"id": u(1, 41), "costo_venta_id": CV2, "producto_id": PROD, "orden": 1, "codigo": "P-1", "descripcion": "Pieza",
         "cantidad": 2.0, "costo_estimado_unitario": 100.0, "costo_real_unitario": 105.0, "ingreso_partida": 400.0, "notas": "n"},
        {"id": u(2, 41), "costo_venta_id": CV1, "producto_id": PROD, "orden": 1, "descripcion": "De la V1", "cantidad": 1.0,
         "costo_estimado_unitario": 1.0, "costo_real_unitario": None, "ingreso_partida": 100.0},
    ],
    "esquemas_comision": [{"id": u(1, 42), "nombre": "General", "tipo": "porcentaje_venta", "porcentaje": 3.0,
                           "porcentaje_utilidad": 0.0, "condiciones": "c", "aplica_a_vendedor_id": None,
                           "momento": "cobrar", "activo": True}],
    "comisiones": [
        {"id": u(1, 43), "vendedor_id": VEND, "documento_tipo": "cotizacion", "documento_id": u(2, 7), "periodo": "2026-10-15",
         "base_calculo": "venta", "monto_base": 400.0, "esquema_id": u(1, 42), "porcentaje_aplicado": 3.0,
         "monto_comision": 12.0, "estado": "calculada"},
    ],
    "historial_costos": [
        {"id": u(1, 44), "producto_id": PROD, "costo_anterior": 17.8, "costo_nuevo": 17.88, "moneda": "MXN", "tipo_cambio": None,
         "origen": "ajuste_manual", "referencia_id": None, "usuario_id": VEND, "fecha": "2026-10-06T03:46:24+00:00", "notas": "ajuste"},
        {"id": u(2, 44), "producto_id": PROD, "costo_anterior": None, "costo_nuevo": 100.0, "moneda": "USD", "tipo_cambio": 18.5,
         "origen": "compra", "referencia_id": None, "usuario_id": None, "fecha": "2026-10-07T03:46:24+00:00", "notas": None},
    ],
    "producto_costos": [{"id": u(1, 45), "producto_id": PROD, "costo": 90.0, "moneda": "MXN", "origen": "manual", "fecha": "2026-09-08"}],
    "producto_historial_claves": [{"id": u(1, 46), "producto_id": PROD, "clave_anterior": "0.221", "clave_nueva": "P-1",
                                   "usuario_id": VEND, "created_at": "2026-11-06T03:46:13+00:00"}],
}


class ImportarBloque6(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)
        self.vendedor = get_user_model().objects.create_user("vende", "vende@prueba.mx", "x")  # la cuenta del VPS
        self.salida = self.importar("6")

    def importar(self, bloque):
        salida = StringIO()
        call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        return salida.getvalue()

    def test_un_costo_por_venta_el_de_la_version_vigente(self):
        c = CostoVenta.objects.get(documento_folio="38604-V2")
        self.assertEqual((c.cotizacion.folio, c.cotizacion_raiz.folio, c.razon_social.prefijo_folios), ("38604-V2", "38604", "COE"))
        self.assertEqual(CostoVenta.objects.filter(documento_folio="38604").count(), 0)  # la de la V1 no se repite
        self.assertIn("la venta ya tiene el costo de su versión más reciente", self.salida)
        self.assertEqual((c.ingreso, c.costo_estimado, c.costo_real, c.utilidad_real), (Decimal("400"), Decimal("250"), Decimal("260"), Decimal("140")))
        self.assertEqual((c.estado_revision, c.revisado_por, str(c.cobrada_en.date()), c.vendedor), ("confirmado", self.vendedor, "2026-10-12", self.vendedor))

    def test_partidas_de_costo(self):
        p = PartidaCosto.objects.get()  # solo las de la fila que se importó
        self.assertEqual((p.producto.codigo, p.cantidad, p.precio_unitario, p.costo_estimado_unitario, p.costo_real_unitario),
                         ("P-1", Decimal("2"), Decimal("200"), Decimal("100"), Decimal("105")))

    def test_costo_de_una_remision_sin_cotizacion(self):
        c = CostoVenta.objects.get(documento_folio="1576")
        self.assertEqual((c.remision.folio, c.cotizacion_raiz, c.estado_revision, c.costo_real), ("COE-REM-1576", None, "pendiente", None))
        self.assertEqual(Remision.objects.get(pk=c.remision_id).costo_venta, c)

    def test_el_vendedor_sin_cuenta_queda_vacio(self):
        self.assertIsNone(CostoVenta.objects.get(documento_folio="38601").vendedor)

    def test_esquema_y_comision(self):
        e = EsquemaComision.objects.get()
        self.assertEqual((e.nombre, e.tipo, e.momento, e.porcentaje, e.vendedor, e.activo), ("General", "porcentaje_venta", "cobrar", Decimal("3"), None, True))
        c = Comision.objects.get()
        self.assertEqual((c.vendedor, str(c.periodo), c.monto_base, c.monto_comision, c.estado, c.costo_venta.documento_folio),
                         (self.vendedor, "2026-10-01", Decimal("400"), Decimal("12"), "calculada", "38601"))

    def test_historial_de_costos_va_a_la_bitacora_del_producto(self):
        producto = Producto.objects.get(codigo="P-1")
        r = Registro.objects.get(origen="ajuste_manual")
        self.assertEqual((r.cambios, r.nota, str(r.fecha.date()), r.usuario), ({"Costo (MXN)": [17.8, 17.88]}, "ajuste", "2026-10-06", self.vendedor))
        self.assertEqual(r.object_id, str(producto.pk))
        compra = Registro.objects.get(origen="compra")
        self.assertEqual((compra.cambios, compra.datos["tipo_cambio"]), ({"Costo (USD)": [None, 100.0]}, 18.5))
        clave = Registro.objects.get(cambios={"Clave": ["0.221", "P-1"]})
        self.assertEqual(str(clave.fecha.date()), "2026-11-06")

    def test_producto_costos_no_se_importa_y_se_avisa_si_no_coincide(self):
        self.assertIn("producto_costos dice 90.0000 MXN", self.salida)

    def test_las_pantallas_abren(self):
        self.client.force_login(get_user_model().objects.create_superuser("jefe", "jefe@prueba.mx", "x"))
        for nombre in ("finanzas:costos", "finanzas:comisiones"):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200, nombre)
        for c in CostoVenta.objects.all():
            self.assertEqual(self.client.get(reverse("finanzas:costo_detalle", args=[c.pk])).status_code, 200)

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (CostoVenta.objects.count(), PartidaCosto.objects.count(), Registro.objects.count(), Comision.objects.count())
        salida = self.importar("6")
        self.assertEqual(antes, (CostoVenta.objects.count(), PartidaCosto.objects.count(), Registro.objects.count(), Comision.objects.count()))
        self.assertIn("historial_costos: 2 ya estaban", salida)
