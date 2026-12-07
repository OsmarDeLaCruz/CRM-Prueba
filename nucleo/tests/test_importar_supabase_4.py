"""Importación desde Supabase, bloque 4: órdenes de trabajo, remisiones, actas de equipo."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from djangom.auditoria.models import Registro

from nucleo.folios import folio
from nucleo.models import RazonSocial
from nucleo.tests.test_importar_supabase_3 import CLI, COE, PROD, VEND, u
from nucleo.tests.test_importar_supabase_3 import FILAS as FILAS_3
from operacion.models import Equipo, EquipoOT, MaterialOT, OrdenTrabajo, PartidaRemision, Remision, ServicioEquipo

IFB = u(20)
OT1, OT2, EQ1, EQ2 = u(1, 21), u(2, 21), u(3, 21), u(4, 21)
REM1, REM2, REM3 = u(1, 22), u(2, 22), u(3, 22)


def ot(id_, folio_, **extra):
    base = {"id": id_, "folio": folio_, "razon_social_id": COE, "cliente_id": CLI, "cotizacion_id": u(2, 7),
            "oc_cliente": "OC-1", "vendedor_id": VEND, "asignado_a": None, "tipo": "ensamble", "prioridad": "urgente",
            "estado": "esperando_material", "fecha": "2026-10-10", "fecha_compromiso": "2026-10-20",
            "descripcion": "x", "descripcion_trabajo": "Bomba 3x1.5", "observaciones_generales": "S", "notas": "nota",
            "terminada_en": None, "cerrada_en": None, "cerrada_por": None, "cancelada_en": None, "cancelada_por": None,
            "motivo_cancelacion": None, "partida_id": None, "cantidad": 2.0, "responsable_id": None,
            "created_at": "2026-10-10T09:00:00+00:00", "updated_at": "2026-10-11T09:00:00+00:00", "created_by": VEND}
    return {**base, **extra}


def remision(id_, folio_, razon=COE, **extra):
    base = {"id": id_, "folio": folio_, "razon_social_id": razon, "cliente_id": CLI, "cotizacion_id": u(2, 7),
            "orden_trabajo_id": OT1, "vendedor_id": VEND, "fecha": "2026-10-21", "tipo": "venta", "estado": "facturada",
            "oc_cliente": "OC-1", "factura_o_salida": "F-77", "direccion_entrega": "Calle 1", "colonia": "Centro",
            "cp": "44100", "moneda": "MXN", "tipo_cambio": 1.0, "mostrar_precios": True, "aplica_iva": True,
            "iva_porcentaje": 16.0, "subtotal": 100.0, "iva": 16.0, "total": 116.0, "observaciones": "obs",
            "recibido_por_nombre": "Juan", "firma_fecha": "2026-10-22T10:00:00+00:00", "equipo_id": None,
            "facturada_en": "2026-10-23T10:00:00+00:00", "devuelta_en": None, "cancelada_en": None,
            "motivo_cancelacion": None, "fecha_limite_devolucion": None, "salida_confirmada_en": None,
            "created_at": "2026-10-21T09:00:00+00:00", "updated_at": "2026-10-21T10:00:00+00:00", "created_by": VEND}
    return {**base, **extra}


FILAS = {
    **FILAS_3,
    "razones_sociales": [*FILAS_3["razones_sociales"], {"id": IFB, "nombre": "IFB", "nombre_corto": "IFB",
                                                       "prefijo_folio": "IFB", "activo": True}],
    "ordenes_trabajo": [ot(OT1, "COE-OT-2026-0004"), ot(OT2, "COE-OT-2026-0002", estado="terminada",
                                                        terminada_en="2026-10-15T10:00:00+00:00", tipo="rara")],
    "ot_equipos": [
        {"id": EQ1, "orden_trabajo_id": OT1, "orden": 1, "cantidad": 2.0, "es_reparacion": False, "bomba": "Goulds",
         "motor_motorreductor": "WEG 10HP", "cople_tamano_tipo": "L-100", "base_1_material_calibre": "cal 12",
         "numeros_serie": ["SN1", "SN2"], "dim_bomba_largo": 1.5, "recorte": "8 1/2"},
        {"id": EQ2, "orden_trabajo_id": OT1, "orden": 2, "cantidad": 1.0},
    ],
    "ot_materiales": [
        {"id": u(1, 23), "orden_trabajo_id": OT1, "ot_equipo_id": EQ1, "producto_id": PROD, "descripcion": "Motor",
         "cantidad_requerida": 2.0, "cantidad_surtida": 1.0, "estado": "requiere_compra", "created_at": "2026-10-10T09:00:00+00:00"},
        {"id": u(2, 23), "orden_trabajo_id": OT1, "ot_equipo_id": None, "producto_id": None, "descripcion": "Libre",
         "cantidad_requerida": 1.0, "cantidad_surtida": 0.0, "estado": "pendiente", "created_at": "2026-10-10T09:00:00+00:00"},
    ],
    "orden_trabajo_componentes": [{"id": u(1, 24), "orden_trabajo_id": OT1, "producto_id": PROD}],
    "ot_bitacora": [
        {"id": u(1, 25), "orden_trabajo_id": OT1, "fecha": "2026-10-10T10:00:00+00:00", "usuario_id": VEND,
         "tipo": "cambio_estado", "descripcion": "Estado: Esperando material", "archivo_url": None},
    ],
    "remisiones": [
        remision(REM1, "1576"),
        remision(REM2, "1576", razon=IFB, cotizacion_id=None, orden_trabajo_id=None, estado="abierta", facturada_en=None),
        remision(REM3, "1580", tipo="prestamo", fecha_limite_devolucion="2026-11-05", estado="cancelada",
                 cancelada_en="2026-10-30T10:00:00+00:00", motivo_cancelacion="Ya no", equipo_id=u(1, 26)),
    ],
    "remision_partidas": [
        {"id": u(1, 27), "remision_id": REM1, "orden": 1, "producto_id": PROD, "codigo": "P-1", "descripcion": "Pieza",
         "cantidad": 1.0, "cantidad_devuelta": 0.0, "precio_unitario": 100.0, "importe": 100.0},
        {"id": u(2, 27), "remision_id": REM2, "orden": 1, "producto_id": None, "codigo": None, "descripcion": "Libre",
         "cantidad": 3.0, "cantidad_devuelta": 9.0, "precio_unitario": 0.0, "importe": 0.0},
    ],
    "equipos": [{"id": u(1, 26), "folio_acta": "COE-EQ-2026-0003", "razon_social_id": COE, "cliente_id": CLI,
                 "orden_trabajo_id": OT1, "ot_equipo_id": EQ1, "estado": "validado", "fecha": "2026-10-05",
                 "marca": "Goulds", "serie_bomba": "SB-1", "tipo_bomba": "inventada", "contenido_solidos": "no_contiene",
                 "caracteristicas_especiales": ["abrasivo"], "firma_cliente_fecha": "2026-10-05",
                 "factura_remision": "F-77", "cotizacion_id": None, "created_at": "2026-10-05T09:00:00+00:00",
                 "updated_at": "2026-10-05T10:00:00+00:00", "created_by": VEND}],
    "equipo_servicios": [{"id": u(1, 28), "equipo_id": u(1, 26), "fecha": "2026-11-01", "tipo": "mantenimiento",
                          "descripcion": "Cambio de sello", "tecnico": "Luis", "notas": "ok", "refacciones_usadas": "Sello",
                          "orden_trabajo_id": None, "created_at": "2026-11-01T09:00:00+00:00"}],
}


class ImportarBloque4(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4"):
            self.importar(b)

    def importar(self, bloque):
        salida = StringIO()
        call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        return salida.getvalue()

    def test_orden_de_trabajo(self):
        o = OrdenTrabajo.objects.get(folio="COE-OT-2026-0004")
        self.assertEqual((o.estado, o.prioridad, o.tipo, str(o.fecha), str(o.fecha_compromiso)),
                         ("esperando_material", "urgente", "ensamble", "2026-10-10", "2026-10-20"))
        self.assertEqual((o.descripcion, o.observaciones, o.oc_cliente), ("Bomba 3x1.5", "S\nnota", "OC-1"))
        self.assertEqual((o.cliente.nombre, o.cotizacion.folio, o.razon_social.prefijo_folios), ("Cliente Uno", "38601", "COE"))
        self.assertEqual(o.creado.isoformat()[:10], "2026-10-10")
        self.assertEqual(o.cantidad, 3)  # la de las OT es la suma de sus equipos
        otra = OrdenTrabajo.objects.get(folio="COE-OT-2026-0002")
        self.assertEqual((otra.estado, otra.tipo, str(otra.terminada_en.date())), ("terminada", "ensamble", "2026-10-15"))

    def test_equipos_de_la_ot(self):
        e = EquipoOT.objects.get(numeros_serie=["SN1", "SN2"])
        self.assertEqual((e.cantidad, e.bomba, e.motor, e.cople, e.base_1_material, e.dim_bomba_largo, e.recorte),
                         (2, "Goulds", "WEG 10HP", "L-100", "cal 12", Decimal("1.50"), "8 1/2"))

    def test_materiales_y_los_componentes_repetidos_no_se_duplican(self):
        motor, libre = MaterialOT.objects.order_by("pk")
        self.assertEqual((motor.estado, motor.cantidad, motor.producto.codigo, motor.equipo.orden), ("requiere_compra", Decimal("2"), "P-1", 1))
        self.assertEqual((libre.producto, libre.estado, libre.equipo), (None, "pendiente", None))
        self.assertEqual(MaterialOT.objects.count(), 2)  # orden_trabajo_componentes no agrega nada

    def test_la_bitacora_va_con_su_fecha(self):
        registro = Registro.objects.get(nota="Estado: Esperando material")
        self.assertEqual((str(registro.fecha.date()), registro.datos["tipo"]), ("2026-10-10", "cambio_estado"))

    def test_remisiones_con_folio_por_empresa(self):
        folios = sorted(Remision.objects.values_list("folio", flat=True))
        self.assertEqual(folios, ["COE-REM-1576", "COE-REM-1580", "IFB-REM-1576"])  # el 1576 existía en dos empresas
        r = Remision.objects.get(folio="COE-REM-1576")
        self.assertEqual((r.estado, r.factura, r.recibido_por, r.tasa_iva, r.subtotal, r.iva, r.total),
                         ("facturada", "F-77", "Juan", Decimal("16"), Decimal("100"), Decimal("16"), Decimal("116")))
        self.assertEqual(r.entregar_en, "Calle 1, Centro, 44100")
        self.assertEqual((r.orden_trabajo.folio, r.cotizacion.folio), ("COE-OT-2026-0004", "38601"))
        self.assertEqual(r.firma_fecha.isoformat()[:10], "2026-10-22")
        prestamo = Remision.objects.get(folio="COE-REM-1580")
        self.assertEqual((prestamo.tipo, prestamo.estado, str(prestamo.fecha_limite_devolucion), prestamo.motivo_cancelacion),
                         ("prestamo", "cancelada", "2026-11-05", "Ya no"))

    def test_partidas_de_remision(self):
        uno = PartidaRemision.objects.get(remision__folio="COE-REM-1576")
        self.assertEqual((uno.producto.codigo, uno.cantidad, uno.importe), ("P-1", Decimal("1"), Decimal("100")))
        self.assertEqual(uno.partida_venta.venta.folio, "COT-38601")  # la partida de la cotización que entrega
        libre = PartidaRemision.objects.get(remision__folio="IFB-REM-1576")
        self.assertEqual((libre.producto, libre.partida_venta, libre.cantidad_devuelta), (None, None, Decimal("3")))  # tope: lo entregado

    def test_acta_y_su_servicio(self):
        a = Equipo.objects.get()
        self.assertEqual((a.folio, a.estado, a.marca, a.series_bomba, a.factura), ("COE-EQ-2026-0003", "validado", "Goulds", "SB-1", "F-77"))
        self.assertEqual((a.tipo_bomba, a.contenido_solidos, a.caracteristicas_especiales), ("", "no_contiene", ["abrasivo"]))
        self.assertEqual((a.orden_trabajo.folio, a.equipo_ot.orden, a.firma_cliente_fecha.isoformat()[:10]), ("COE-OT-2026-0004", 1, "2026-10-05"))
        self.assertEqual(a.remision.folio, "COE-REM-1580")  # la remisión que entregó el acta
        s = ServicioEquipo.objects.get()
        self.assertEqual((s.equipo_id, s.tipo, s.tecnico, s.notas), (a.pk, "mantenimiento", "Luis", "ok\nRefacciones: Sello"))

    def test_la_numeracion_sigue(self):
        with transaction.atomic():
            razon = RazonSocial.objects.get(prefijo_folios="COE")
            self.assertEqual(folio(razon, "orden_trabajo"), "COE-OT-2026-0005")
            self.assertEqual(folio(razon, "equipo"), "COE-EQ-2026-0004")

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (OrdenTrabajo.objects.count(), EquipoOT.objects.count(), MaterialOT.objects.count(), Remision.objects.count(),
                 PartidaRemision.objects.count(), Equipo.objects.count(), Registro.objects.count())
        salida = self.importar("4")
        despues = (OrdenTrabajo.objects.count(), EquipoOT.objects.count(), MaterialOT.objects.count(), Remision.objects.count(),
                   PartidaRemision.objects.count(), Equipo.objects.count(), Registro.objects.count())
        self.assertEqual(antes, despues)
        self.assertIn("ordenes_trabajo: 2 ya estaban", salida)
