"""Importación desde Supabase, bloque 7: apartados, tomas físicas y equivalencias."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from djangom.inventario.models import Conteo, Existencia, Reserva

from almacen.models import Apartado, Equivalencia
from nucleo.tests.test_importar_supabase_3 import COE, PROD, VEND, u
from nucleo.tests.test_importar_supabase_4 import OT1
from nucleo.tests.test_importar_supabase_6 import FILAS as FILAS_6
from nucleo.tests.test_importar_supabase_6 import REM1

AP1, AP2, AP3, AP4, AP5 = (u(n, 50) for n in range(1, 6))
REM_IFB = u(2, 22)


def apartado(id_, **extra):
    base = {"id": id_, "producto_id": PROD, "cantidad": 2.0, "cliente_id": None, "estado": "activo",
            "etapa_preparacion": "en_preparacion", "fecha_apartado": "2026-10-21T10:00:00+00:00", "fecha_limite": "2026-10-30",
            "entregado_en": None, "liberado_en": None, "motivo_liberacion": None, "origen_tipo": "remision", "origen_id": REM1,
            "created_at": "2026-10-21T10:00:00+00:00", "created_by": VEND}
    return {**base, **extra}


FILAS = {
    **FILAS_6,
    "productos": [{**FILAS_6["productos"][0], "existencia": 10.0, "costo_ultimo": 100.0, "inventariable": True}],
    "apartados": [
        apartado(AP1),                                                                       # activo, de la misma empresa
        apartado(AP2, estado="consumido", origen_tipo="orden_trabajo", origen_id=OT1, entregado_en="2026-10-22T10:00:00+00:00",
                 etapa_preparacion="listo_envio"),
        apartado(AP3, estado="liberado", cantidad=1.0, origen_tipo="cotizacion_aceptada", origen_id=u(2, 7),
                 liberado_en="2026-10-23T10:00:00+00:00", motivo_liberacion="Cambió el pedido"),
        apartado(AP4, origen_id=REM_IFB, cantidad=1.0),                                      # activo de IFB sobre producto de COE
        apartado(AP5, origen_id=u(99)),                                                      # su remisión no existe
    ],
    "ot_materiales": [{**FILAS_6["ot_materiales"][0], "apartado_id": AP2}, FILAS_6["ot_materiales"][1]],
    "remision_partidas": [{**FILAS_6["remision_partidas"][0], "apartado_id": AP1}, FILAS_6["remision_partidas"][1]],
    "tomas_inventario": [{"id": u(1, 51), "nombre": "Toma de octubre", "fecha": "2026-10-31", "estado": "cerrada", "razon_social_id": COE,
                          "notas": "ok", "cerrada_en": "2026-10-31T18:00:00+00:00", "cerrada_por": VEND, "created_by": VEND,
                          "created_at": "2026-10-31T09:00:00+00:00"}],
    "toma_conteos": [{"id": u(1, 52), "toma_id": u(1, 51), "producto_id": PROD, "existencia_sistema": 10.0, "cantidad_contada": 9.0}],
    "producto_equivalencias": [{"id": u(1, 53), "producto_id": PROD, "clave_alterna": "ALT-9", "fuente": "Fabricante", "notas": "n"}],
}


class ImportarBloque7(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        for b in ("1", "2", "3", "4", "5"):
            self.importar(b)
        get_user_model().objects.create_user("vende", "vende@prueba.mx", "x")  # la cuenta del VPS
        self.importar("6")
        self.salida = self.importar("7", fallar=False)

    def importar(self, bloque, fallar=True):
        salida = StringIO()
        try:
            call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        except Exception:
            if fallar:
                raise
        return salida.getvalue()

    def test_apartado_activo_aparta_de_verdad(self):
        a = Apartado.objects.get(remision__folio="COE-REM-1576", estado="activo", cantidad=2)
        self.assertEqual((a.etapa, str(a.fecha_limite), a.origen, a.razon_social.prefijo_folios), ("en_preparacion", "2026-10-30", "remision", "COE"))
        self.assertEqual(str(a.creado.date()), "2026-10-21")
        self.assertEqual(a.partida_remision.remision.folio, "COE-REM-1576")  # la partida de la remisión que lo usó
        reserva = Reserva.objects.get(referencia_id=str(a.pk), activa=True)
        self.assertEqual((reserva.cantidad, reserva.almacen_id), (Decimal("2"), a.almacen_id))

    def test_lo_apartado_baja_lo_disponible_de_la_empresa_dueña_del_producto(self):
        existencia = Existencia.objects.get(producto__codigo="P-1")
        self.assertEqual((existencia.cantidad, existencia.reservado), (Decimal("10"), Decimal("3")))  # 2 de COE + 1 de IFB
        cruzado = Apartado.objects.get(remision__folio="IFB-REM-1576")
        self.assertEqual((cruzado.razon_social.prefijo_folios, cruzado.almacen.razon_social.prefijo_folios), ("IFB", "COE"))

    def test_consumidos_y_liberados_son_historia_sin_reserva(self):
        consumido = Apartado.objects.get(orden_trabajo__folio="COE-OT-2026-0004")
        self.assertEqual((consumido.estado, consumido.consumido, consumido.etapa, str(consumido.entregado_en.date())),
                         ("consumido", Decimal("2"), "listo_envio", "2026-10-22"))
        self.assertEqual(consumido.material_ot.descripcion, "Motor")
        liberado = Apartado.objects.get(estado="liberado")
        self.assertEqual((liberado.cotizacion.folio, liberado.motivo_liberacion, str(liberado.liberado_en.date())), ("38601", "Cambió el pedido", "2026-10-23"))
        self.assertEqual(Reserva.objects.filter(activa=True).count(), 2)

    def test_un_apartado_sin_su_documento_se_reporta_y_los_demas_entran(self):
        self.assertEqual(Apartado.objects.count(), 4)
        self.assertIn("falta su producto o su remision", self.salida)

    def test_toma_fisica_como_conteo_aplicado(self):
        c = Conteo.objects.get()
        self.assertEqual((c.estado, c.almacen.razon_social.prefijo_folios, c.notas, str(c.cerrado.date())), ("aplicado", "COE", "Toma de octubre\nok", "2026-10-31"))
        partida = c.partidas.get()
        self.assertEqual((partida.producto.codigo, partida.sistema, partida.contado), ("P-1", Decimal("10"), Decimal("9")))
        self.assertEqual(Existencia.objects.get(producto__codigo="P-1").cantidad, Decimal("10"))  # no se vuelve a aplicar

    def test_equivalencia(self):
        e = Equivalencia.objects.get()
        self.assertEqual((e.producto.codigo, e.clave_alterna, e.fuente, e.notas), ("P-1", "ALT-9", "Fabricante", "n"))

    def test_las_pantallas_abren(self):
        self.client.force_login(get_user_model().objects.create_superuser("jefe", "jefe@prueba.mx", "x"))
        for nombre in ("almacen:inventario", "almacen:apartados", "almacen:conteos", "almacen:movimientos"):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 200, nombre)
        self.assertEqual(self.client.get(reverse("almacen:conteo", args=[Conteo.objects.get().pk])).status_code, 200)

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (Apartado.objects.count(), Reserva.objects.count(), Conteo.objects.count(), Equivalencia.objects.count())
        self.importar("7", fallar=False)
        self.assertEqual(antes, (Apartado.objects.count(), Reserva.objects.count(), Conteo.objects.count(), Equivalencia.objects.count()))
