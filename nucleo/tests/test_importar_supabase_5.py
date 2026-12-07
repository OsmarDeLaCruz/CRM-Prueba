"""Importación desde Supabase, bloque 5: solicitudes de compra, órdenes de compra y recepciones."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from djangom.compras.models import OrdenCompra, PartidaRecepcion, Recepcion
from djangom.inventario.models import Existencia

from abasto.models import FichaRecepcion, PartidaSolicitud, SolicitudCompra
from nucleo.tests.test_importar_supabase_3 import COE, PROD, VEND, u
from nucleo.tests.test_importar_supabase_4 import FILAS as FILAS_4
from nucleo.tests.test_importar_supabase_4 import IFB, OT1

PROV = u(30)
SOL1, SOL2, OC1, OC2, OC3 = u(1, 31), u(2, 31), u(1, 32), u(2, 32), u(3, 32)
SP1, SP2, SP3 = u(1, 33), u(2, 33), u(3, 33)
OP1, OP2 = u(1, 34), u(2, 34)


def solicitud(id_, folio, **extra):
    base = {"id": id_, "folio": folio, "razon_social_id": COE, "fecha": "2026-10-12", "solicitante_id": VEND,
            "cliente_id": None, "orden_trabajo_id": OT1, "cotizacion_id": None, "origen_tipo": "inventada",
            "urgencia": "urgente", "estado": "ordenada", "notas": "Material de la OT", "motivo_rechazo": None,
            "motivo_cancelacion": None, "requerida_para": "2026-10-20", "proveedor_sugerido_id": PROV, "atendida_por": None,
            "created_at": "2026-10-12T09:00:00+00:00", "updated_at": "2026-10-13T09:00:00+00:00"}
    return {**base, **extra}


FILAS = {
    **FILAS_4,
    "productos": [{**FILAS_4["productos"][0], "existencia": 5.0, "costo_ultimo": 100.0, "inventariable": True}],
    "proveedores": [{"id": PROV, "razon_social": "Refacciones SA", "activo": True, "moneda_default": "MXN", "marcas": []}],
    "solicitudes_compra": [solicitud(SOL1, "COE-SC-2026-0019"), solicitud(SOL2, "COE-SC-2026-0020", estado="cancelada",
                                                                          motivo_cancelacion="Ya no", orden_trabajo_id=None)],
    "solicitud_compra_partidas": [
        {"id": SP1, "solicitud_id": SOL1, "producto_id": PROD, "codigo": "P-1", "descripcion": "Motor", "cantidad": 2.0,
         "cantidad_ordenada": 2.0},
        {"id": SP2, "solicitud_id": SOL1, "producto_id": None, "codigo": None, "descripcion": "Libre", "cantidad": 1.0,
         "cantidad_ordenada": 0.0},
        {"id": SP3, "solicitud_id": SOL2, "producto_id": PROD, "codigo": "P-1", "descripcion": "Otra", "cantidad": 1.0,
         "cantidad_ordenada": 0.0},
    ],
    "ot_materiales": [{**FILAS_4["ot_materiales"][0], "solicitud_compra_id": SOL1}, {**FILAS_4["ot_materiales"][1], "solicitud_compra_id": None}],
    "ordenes_compra": [
        {"id": OC1, "folio": "15559", "razon_social_id": COE, "proveedor_id": PROV, "estado": "enviada", "fecha": "2026-10-13",
         "fecha_entrega_estimada": "2026-10-25", "moneda": "MXN", "tipo_cambio": 1.0, "tasa_iva": 0.16, "subtotal": 200.0,
         "iva": 32.0, "total": 232.0, "notas": "Urgente", "condiciones_pago": "Contado", "tiempo_entrega_texto": "1 sem",
         "enviada_en": "2026-10-14T10:00:00+00:00", "recibida_en": None, "cancelada_en": None, "motivo_cancelacion": None,
         "autorizada_por": VEND, "autorizada_por_2": VEND, "autorizada_en": "2026-10-13T12:00:00+00:00",
         "para_cliente_id": None, "orden_trabajo_id": OT1, "cotizacion_id": None,
         "referencia_cotizacion_proveedor": "R-9", "link_cotizacion_proveedor": None, "contacto_proveedor": "Luis",
         "created_at": "2026-10-13T09:00:00+00:00", "updated_at": "2026-10-13T10:00:00+00:00", "created_by": VEND},
        {"id": OC2, "folio": "15559", "razon_social_id": IFB, "proveedor_id": PROV, "estado": "borrador", "fecha": "2026-10-13",
         "moneda": "MXN", "tipo_cambio": 1.0, "tasa_iva": 0.16, "subtotal": 100.0, "iva": 16.0, "total": 116.0,
         "autorizada_por": VEND, "autorizada_por_2": None, "autorizada_en": "2026-10-13T12:00:00+00:00",
         "created_at": "2026-10-13T09:00:00+00:00", "updated_at": "2026-10-13T10:00:00+00:00", "created_by": VEND},
    ],
    "oc_partidas": [
        {"id": OP1, "orden_compra_id": OC1, "orden": 1, "producto_id": PROD, "codigo": "P-1", "descripcion": "Motor", "cantidad": 2.0,
         "precio_unitario": 100.0, "descuento_pct": 0.0, "fecha_entrega_partida": "2026-10-25", "solicitud_partida_id": SP1},
        {"id": OP2, "orden_compra_id": OC2, "orden": 1, "producto_id": None, "codigo": None, "descripcion": "Libre", "cantidad": 1.0,
         "precio_unitario": 100.0, "descuento_pct": 0.0, "fecha_entrega_partida": None, "solicitud_partida_id": None},
    ],
    "recepciones": [{"id": u(1, 35), "orden_compra_id": OC1, "fecha": "2026-10-20", "notas": None, "factura_proveedor": "F-5",
                     "folio_factura": "A" * 36, "folio_guia": "G-1", "medio_recepcion": "entrega_directa",
                     "usuario_id": VEND, "created_by": VEND, "created_at": "2026-10-20T09:00:00+00:00"}],
    "recepcion_partidas": [{"id": u(1, 36), "recepcion_id": u(1, 35), "oc_partida_id": OP1, "cantidad_recibida": 2.0,
                            "costo_unitario_real": 98.5}],
}


class ImportarBloque5(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)

    def importar(self, bloque):
        salida = StringIO()
        call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        return salida.getvalue()

    def test_solicitudes(self):
        s = SolicitudCompra.objects.get(folio="COE-SC-2026-0019")
        self.assertEqual((s.estado, s.urgencia, s.origen, s.orden_trabajo.folio, s.proveedor_sugerido.nombre),
                         ("ordenada", "urgente", "manual", "COE-OT-2026-0004", "Refacciones SA"))
        self.assertEqual(s.notas, "Material de la OT\nRequerida para: 2026-10-20")
        cancelada = SolicitudCompra.objects.get(folio="COE-SC-2026-0020")
        self.assertEqual((cancelada.estado, cancelada.notas), ("cancelada", "Material de la OT\nRequerida para: 2026-10-20\nCancelada: Ya no"))
        motor, libre = s.partidas.order_by("pk")
        self.assertEqual((motor.cantidad, motor.cantidad_ordenada, motor.producto.codigo), (Decimal("2"), Decimal("2"), "P-1"))
        self.assertEqual(libre.producto, None)

    def test_las_solicitudes_se_ligan_con_su_material_y_su_orden_de_compra(self):
        motor = PartidaSolicitud.objects.get(descripcion="Motor")
        self.assertEqual(motor.material_ot.descripcion, "Motor")
        self.assertEqual(motor.partida_compra.orden.folio, "COE-OC-15559")
        self.assertIsNone(PartidaSolicitud.objects.get(descripcion="Libre").material_ot)

    def test_orden_de_compra_con_folio_por_empresa_y_montos(self):
        self.assertEqual(sorted(OrdenCompra.objects.values_list("folio", flat=True)), ["COE-OC-15559", "IFB-OC-15559"])
        o = OrdenCompra.objects.get(folio="COE-OC-15559")
        self.assertEqual((o.estado, o.subtotal, o.traslados, o.total, str(o.fecha_esperada)), ("enviada", Decimal("200.00"), Decimal("32.00"), Decimal("232.00"), "2026-10-25"))
        self.assertEqual((o.proveedor.nombre, o.almacen_id, str(o.enviada_el.date())), ("Refacciones SA", o.coebsa.razon_social.almacen_id, "2026-10-14"))
        self.assertEqual(o.datos_proveedor["contacto"], "Luis")
        self.assertEqual((o.coebsa.condiciones_pago, o.coebsa.tiempo_entrega, o.coebsa.referencia_cotizacion_proveedor), ("Contado", "1 sem", "R-9"))
        self.assertEqual(o.coebsa.orden_trabajo.folio, "COE-OT-2026-0004")
        self.assertEqual((o.partidas.get().coebsa.tiempo_entrega, o.partidas.get().producto.codigo), ("2026-10-25", "P-1"))
        self.assertEqual(o.creado.isoformat()[:10], "2026-10-13")

    def test_firmas(self):
        firmada = OrdenCompra.objects.get(folio="COE-OC-15559").coebsa
        self.assertTrue(firmada.autorizada)  # las dos firmas: autorizada
        self.assertEqual(str(firmada.autorizada_en.date()), "2026-10-13")
        una = OrdenCompra.objects.get(folio="IFB-OC-15559").coebsa
        self.assertFalse(una.autorizada)  # una sola firma: solo la primera
        self.assertIsNotNone(una.primera_firma_en)

    def test_la_recepcion_no_vuelve_a_entrar_al_inventario(self):
        antes = Existencia.objects.get(producto__codigo="P-1").cantidad
        r = Recepcion.objects.get()
        self.assertEqual((r.numero, r.orden.folio, str(r.fecha)), (1, "COE-OC-15559", "2026-10-20"))
        detalle = PartidaRecepcion.objects.get()
        self.assertEqual((detalle.cantidad, detalle.costo_unitario), (Decimal("2"), Decimal("98.5")))
        ficha = FichaRecepcion.objects.get()
        self.assertEqual((ficha.factura_proveedor, ficha.folio_guia, ficha.medio), ("F-5", "G-1", "entrega_directa"))
        self.importar("5")
        self.assertEqual(Existencia.objects.get(producto__codigo="P-1").cantidad, antes)

    def test_las_pantallas_abren_con_lo_importado_aunque_no_haya_usuarios(self):
        admin = get_user_model().objects.create_superuser("jefe", "jefe@prueba.mx", "x")
        self.client.force_login(admin)
        for nombre in ("compras:solicitudes", "compras:ordenes"):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200, nombre)
        for o in OrdenCompra.objects.all():
            self.assertEqual(self.client.get(reverse("compras:orden_detalle", args=[o.pk])).status_code, 200)
            self.assertEqual(self.client.get(reverse("compras:orden_pdf", args=[o.pk])).status_code, 200)
        for s in SolicitudCompra.objects.all():
            self.assertEqual(self.client.get(reverse("compras:solicitud_detalle", args=[s.pk])).status_code, 200)

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (SolicitudCompra.objects.count(), PartidaSolicitud.objects.count(), OrdenCompra.objects.count(), Recepcion.objects.count())
        salida = self.importar("5")
        self.assertEqual(antes, (SolicitudCompra.objects.count(), PartidaSolicitud.objects.count(), OrdenCompra.objects.count(), Recepcion.objects.count()))
        self.assertIn("ordenes_compra: 2 ya estaban", salida)
