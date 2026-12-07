"""Históricos de Exa (cotizaciones) y Access (OT): importación idempotente por folio, plantilla y consulta."""

import io
from decimal import Decimal as D
from pathlib import Path

from django.urls import reverse
from openpyxl import load_workbook

from catalogos.models import CotizacionHistorica, OrdenTrabajoHistorica
from catalogos.tests.test_vistas_catalogos import excel
from nucleo.models import RazonSocial
from nucleo.tests import fabrica
from nucleo.tests.base import Base

RAIZ = Path(__file__).resolve().parent.parent.parent
COTIZACIONES = [
    ["NUMERO", "FECHA", "CLIENTE", "AGENTE", "IMPORTE", "MONEDA", "ESTATUS"],
    ["C-1001", "15/03/2019", "LACTEOS DEL BAJIO SA DE CV", "Pedro", "$12,500.50", "DLS", "GANADA"],
    ["C-1002", "16/03/2019", "Lacteos del Bajio", "", "800", "", "RARO"],
]
OT = [
    ["OT", "FECHA", "CLIENTE", "MODELOBOMBA", "MOTOR", "SELLOMECANICO", "COPLE", "DIAMETRO", "AGENTE"],
    ["5001", "01/02/2018", "Lácteos del Bajío", "Goulds 3196", "10 HP", "Tipo 21", "L-100", "8 1/2", "Pedro"],
    ["5002", "", "Cliente que ya no existe", "", "", "", "", "", ""],
]


class Historicos(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente("Lácteos del Bajío, S.A. de C.V.")

    def _importar(self, nombre, filas):
        url = reverse(f"catalogos:importar_{nombre}")
        r = self.client.post(url, {"accion": "revisar", "archivo": excel(filas)})
        self.assertEqual(r.status_code, 200, r.content[:2000])
        return r, self.client.post(url, {"accion": "confirmar", "token": r.context["token"]})

    def test_cotizaciones_ligan_cliente_mapean_estado_y_no_duplican(self):
        self.entrar("direccion")
        self._importar("cotizaciones_historicas", COTIZACIONES)
        a, b = CotizacionHistorica.objects.order_by("folio")
        self.assertEqual((a.cliente, a.total, a.moneda, a.estado, a.razon_social), (self.cliente, D("12500.50"), "USD",
                                                                                     "aceptada", self.coe))  # fmt: skip
        self.assertEqual((b.cliente, b.moneda, b.estado), (self.cliente, "MXN", "enviada"))
        self.assertEqual(a.datos_originales["Cliente"], "LACTEOS DEL BAJIO SA DE CV")
        r, _ = self._importar("cotizaciones_historicas", COTIZACIONES)
        self.assertEqual(r.context["resultado"].conteo["sin_cambios"], 2)
        self.assertEqual(CotizacionHistorica.objects.count(), 2)
        corregido = [*COTIZACIONES[:2], [*COTIZACIONES[2][:4], "900", "", "PERDIDA"]]
        self._importar("cotizaciones_historicas", corregido)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.total, b.total, b.estado), (D("12500.50"), D("900"), "perdida"))

    def test_cotizacion_sin_cliente_conocido_es_error(self):
        self.entrar("direccion")
        url = reverse("catalogos:importar_cotizaciones_historicas")
        filas = [COTIZACIONES[0], ["C-9", "01/01/2019", "Nadie Conocido", "", "10", "", ""]]
        r = self.client.post(url, {"accion": "revisar", "archivo": excel(filas)})
        self.assertContains(r, "impórtalo primero", status_code=r.status_code)
        self.assertFalse(CotizacionHistorica.objects.exists())

    def test_sin_filas_buenas_no_ofrece_importar_las_demas(self):
        self.entrar("direccion")
        url = reverse("catalogos:importar_cotizaciones_historicas")
        malas = [COTIZACIONES[0], ["C-9", "01/01/2019", "Nadie Conocido", "", "10", "", ""]]
        r = self.client.post(url, {"accion": "revisar", "archivo": excel(malas)})
        self.assertNotContains(r, "Importar sin las filas con error", status_code=r.status_code)
        self.assertContains(r, "Corrige las filas marcadas", status_code=r.status_code)
        r = self.client.post(url, {"accion": "revisar", "archivo": excel([*malas, COTIZACIONES[1]])})
        self.assertContains(r, "Importar sin las filas con error", status_code=r.status_code)

    def test_ot_guardan_texto_si_no_hay_cliente(self):
        self.entrar("direccion")
        self._importar("ot_historicas", OT)
        a, b = OrdenTrabajoHistorica.objects.order_by("folio")
        self.assertEqual((a.cliente, a.bomba, a.sello, a.recorte), (self.cliente, "Goulds 3196", "Tipo 21", "8 1/2"))
        self.assertEqual((b.cliente, b.cliente_texto, b.fecha), (None, "Cliente que ya no existe", None))
        self._importar("ot_historicas", OT)
        self.assertEqual(OrdenTrabajoHistorica.objects.count(), 2)

    def test_plantilla_con_las_columnas(self):
        self.entrar("direccion")
        r = self.client.get(reverse("catalogos:importar_plantilla", args=["ot"]))
        hoja = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in hoja[1]][:3], ["Folio", "Fecha", "Cliente"])
        self.assertEqual(self.client.get(reverse("catalogos:importar_plantilla", args=["otro"])).status_code, 404)
        self.entrar("ventas")
        self.assertEqual(self.client.get(reverse("catalogos:importar_plantilla", args=["ot"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalogos:importar_ot_historicas")).status_code, 403)

    def test_consulta_en_ficha_lista_y_busqueda_con_alcance(self):
        self.entrar("direccion")
        self._importar("cotizaciones_historicas", COTIZACIONES)
        self._importar("ot_historicas", OT)
        ficha = reverse("catalogos:cliente_detalle", args=[self.cliente.pk])
        r = self.client.get(ficha, {"pestana": "historicos"})
        self.assertContains(r, "C-1001")
        self.assertContains(r, "Goulds 3196")
        r = self.client.get(reverse("catalogos:historicos"), {"pestana": "ot", "q": "goulds"})
        self.assertContains(r, "5001")
        self.assertNotContains(r, "5002")
        r = self.client.get(reverse("buscar"), {"q": "C-1001"})
        self.assertContains(r, "Cotizaciones históricas")
        # Ventas, «solo lo propio»: no ve cotizaciones históricas de clientes ajenos.
        vende = self.entrar("ventas")
        r = self.client.get(reverse("catalogos:historicos"))
        self.assertNotContains(r, "C-1001")
        self.cliente.responsable = vende
        self.cliente.save()
        self.assertContains(self.client.get(reverse("catalogos:historicos")), "C-1001")

    def test_sin_permisos_no_hay_lista(self):
        self.entrar("almacen")
        r = self.client.get(reverse("catalogos:historicos"))
        self.assertIn(r.status_code, (200, 403))
        self.assertNotContains(r, "C-1001", status_code=r.status_code)


def _cargar_ejemplos():
    import importlib.util
    from pathlib import Path

    ruta = Path(__file__).resolve().parents[2] / "herramientas" / "ejemplos_historicos.py"
    spec = importlib.util.spec_from_file_location("ejemplos_historicos", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class HistoricosExportReal(Base):
    """Casos difíciles de un export de Exa/Access, por la vista: subir, vista previa, aplicar, volver a subir."""

    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente("Lácteos del Bajío, S.A. de C.V.")
        self.entrar("direccion")

    def _subir(self, nombre, filas):
        url = reverse(f"catalogos:importar_{nombre}")
        previa = self.client.post(url, {"accion": "revisar", "archivo": excel(filas)})
        self.assertEqual(previa.status_code, 200, previa.content[:2000])
        return url, previa

    def test_cotizaciones_dificiles_con_titulo_alias_y_errores_por_fila(self):
        from datetime import datetime

        filas = [
            ["COTIZACIONES HISTORICAS EXA", None, None],
            ["Exportado el 03/11/2026"],
            [],
            ["No. Cotización", "FECHA", "cliente", "Agente", "Importe", "Moneda", "Status"],
            ["C-1", datetime(2019, 3, 15), "LACTEOS DEL BAJIO", "Pedro", "$12,500.50", "dls", "Ganada"],
            [None, None, None, None, None, None, None],
            ["C-2", "16/03/2019", "Lácteos del Bajío", "", 800, "", "estado raro"],
            ["C-1", "17/03/2019", "Lácteos del Bajío", "", "10", "", ""],
            ["C-3", "18/03/2019", "Cliente fantasma", "", "10", "", ""],
            ["C-4", "no es fecha", "Lácteos del Bajío", "", "10", "", ""],
            ["C-5", "19/03/2019", "Lácteos del Bajío", "", "abc", "", ""],
            ["C-6", "20/03/2019", "Lácteos del Bajío", "", "(150.00)", "", ""],
        ]
        url, previa = self._subir("cotizaciones_historicas", filas)
        res = previa.context["resultado"]
        self.assertEqual(res.fila_encabezado, 4)
        self.assertEqual(res.conteo["nuevos"], 2)
        self.assertEqual(res.conteo["con_error"], 5)
        self.assertEqual(res.conteo["vacias"], 1)
        self.assertContains(previa, "impórtalo primero")
        self.assertContains(previa, "</span>9</th>")  # el cliente fantasma, en su número de fila de Excel
        errores = " ".join(m for f in res.con_error for ms in f.errores.values() for m in ms)
        for esperado in ("impórtalo primero", "fecha", "cantidad"):
            self.assertIn(esperado, errores)
        self.assertTrue(any(f.valores.get("folio") == "C-1" and f.con_error for f in res.filas))
        self.assertNotContains(previa, 'name="saltar" value="1" required')
        self.assertContains(previa, '<input type="hidden" name="saltar" value="1">')
        # Con errores, sin «saltar» no se guarda nada; con «saltar» entran solo las buenas.
        self.assertContains(self.client.post(url, {"accion": "confirmar", "token": previa.context["token"]}),
                            "", status_code=422)
        self.assertFalse(CotizacionHistorica.objects.exists())
        r = self.client.post(url, {"accion": "confirmar", "token": previa.context["token"], "saltar": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(sorted(CotizacionHistorica.objects.values_list("folio", flat=True)), ["C-1", "C-2"])
        c1 = CotizacionHistorica.objects.get(folio="C-1")
        self.assertEqual((c1.total, c1.moneda, c1.estado, c1.cliente), (D("12500.50"), "USD", "aceptada", self.cliente))
        self.assertEqual(CotizacionHistorica.objects.get(folio="C-2").estado, "enviada")
        # Idempotente: lo mismo otra vez no crea ni cambia nada.
        _, otra = self._subir("cotizaciones_historicas", filas)
        self.assertEqual(otra.context["resultado"].conteo["sin_cambios"], 2)
        self.assertEqual(CotizacionHistorica.objects.count(), 2)
        ficha = self.client.get(reverse("catalogos:cliente_detalle", args=[self.cliente.pk]), {"pestana": "historicos"})
        self.assertContains(ficha, "C-1")
        self.assertContains(self.client.get(reverse("catalogos:historicos")), "C-2")

    def test_ot_dificiles(self):
        from datetime import datetime

        filas = [
            ["ORDENES DE TRABAJO"],
            ["ORDEN", "Fecha", "CLIENTE", "Modelo Bomba", "Motor", "Sello Mecánico", "Cople", "Diámetro", "Agente"],
            [7001, datetime(2018, 2, 1), "Lácteos del Bajío", "Goulds 3196", "10 HP", "T21", "L-100", "8 1/2", ""],
            [None] * 9,
            ["7002", "03/02/2018", "Nadie", "", "", "", "", "", ""],
            [7001, "04/02/2018", "Lácteos del Bajío", "", "", "", "", "", ""],
            [7003, "ayer", "Lácteos del Bajío", "", "", "", "", "", ""],
        ]
        url, previa = self._subir("ot_historicas", filas)
        res = previa.context["resultado"]
        self.assertEqual((res.conteo["nuevos"], res.conteo["con_error"], res.conteo["vacias"]), (2, 2, 1))
        self.client.post(url, {"accion": "confirmar", "token": previa.context["token"], "saltar": "1"})
        self.assertEqual(sorted(OrdenTrabajoHistorica.objects.values_list("folio", flat=True)), ["7001", "7002"])
        self.assertIsNone(OrdenTrabajoHistorica.objects.get(folio="7002").cliente)
        _, otra = self._subir("ot_historicas", filas)
        self.assertEqual(otra.context["resultado"].conteo["sin_cambios"], 2)
        self.assertContains(self.client.get(reverse("catalogos:historicos"), {"pestana": "ot"}), "Goulds 3196")

    def test_los_excel_de_ejemplo_se_importan_tal_cual(self):
        import tempfile
        from pathlib import Path

        RazonSocial.objects.filter(pk=self.coe.pk).update(nombre_corto="COEBSA")
        RazonSocial.objects.create(nombre="CDM Pumps", nombre_corto="CDM Pumps", prefijo_folios="CDM")
        self.client.post(reverse("cambiar_empresa"), {"empresa": self.coe.pk})
        with tempfile.TemporaryDirectory() as tmp:
            cot, ot = _cargar_ejemplos().generar(Path(tmp))
            for nombre, ruta in (("cotizaciones_historicas", cot), ("ot_historicas", ot)):
                with open(ruta, "rb") as f:
                    url = reverse(f"catalogos:importar_{nombre}")
                    previa = self.client.post(url, {"accion": "revisar", "archivo": f})
                self.assertEqual(previa.status_code, 200)
                self.assertEqual([f.errores for f in previa.context["resultado"].filas if f.con_error], [])
                self.client.post(url, {"accion": "confirmar", "token": previa.context["token"], "saltar": "1"})
        self.assertEqual(CotizacionHistorica.objects.count(), 3)
        self.assertEqual(OrdenTrabajoHistorica.objects.count(), 3)


class NumeroDeSerie(Base):
    def setUp(self):
        self.cliente = fabrica.cliente("Lácteos del Bajío, S.A. de C.V.")

    def _importar(self, nombre, filas):
        url = reverse(f"catalogos:importar_{nombre}")
        r = self.client.post(url, {"accion": "revisar", "archivo": excel(filas)})
        self.assertEqual(r.status_code, 200, r.content[:2000])
        return r, self.client.post(url, {"accion": "confirmar", "token": r.context["token"]})

    def test_ot_con_columna_de_serie_se_ve_en_la_vista_previa_y_se_guarda(self):
        self.entrar("direccion")
        filas = [[*OT[0], "NUMERO DE SERIE"], [*OT[1], 778899.0], [*OT[2], ""]]
        revision, _ = self._importar("ot_historicas", filas)
        self.assertContains(revision, "Número de serie")
        self.assertContains(revision, "778899")
        a, b = OrdenTrabajoHistorica.objects.order_by("folio")
        self.assertEqual((a.numero_serie, b.numero_serie), ("778899", ""))
        self.assertEqual(a.datos_originales["Número de serie"], "778899")

    def test_ot_acepta_los_encabezados_comunes_de_serie(self):
        self.entrar("direccion")
        for i, encabezado in enumerate(("Número de serie", "NO SERIE", "No. de serie", "NUMSERIE", "SERIE", "Serie bomba")):
            with self.subTest(encabezado=encabezado):
                folio = f"X-{i}"
                self._importar("ot_historicas", [["OT", encabezado], [folio, f"S-{i}"]])
                self.assertEqual(OrdenTrabajoHistorica.objects.get(folio=folio).numero_serie, f"S-{i}")

    def test_ot_sin_columna_de_serie_importa_y_no_borra_la_serie_ya_guardada(self):
        self.entrar("direccion")
        self._importar("ot_historicas", OT)
        self.assertEqual(OrdenTrabajoHistorica.objects.get(folio="5001").numero_serie, "")
        self._importar("ot_historicas", [[*OT[0], "SERIE"], [*OT[1], "S-1"], [*OT[2], ""]])
        self.assertEqual(OrdenTrabajoHistorica.objects.get(folio="5001").numero_serie, "S-1")
        r, _ = self._importar("ot_historicas", OT)
        self.assertEqual(r.context["resultado"].conteo["sin_cambios"], 2)
        self.assertEqual(OrdenTrabajoHistorica.objects.get(folio="5001").numero_serie, "S-1")

    def test_serie_demasiado_larga_es_error_de_celda(self):
        self.entrar("direccion")
        url = reverse("catalogos:importar_ot_historicas")
        r = self.client.post(url, {"accion": "revisar", "archivo": excel([["OT", "SERIE"], ["X", "9" * 121]])})
        self.assertContains(r, "caben 120", status_code=r.status_code)

    def test_plantilla_y_ejemplo_traen_la_columna_de_serie(self):
        self.entrar("direccion")
        r = self.client.get(reverse("catalogos:importar_plantilla", args=["ot"]))
        encabezados = [c.value for c in load_workbook(io.BytesIO(r.content)).active[1]]
        self.assertIn("Número de serie", encabezados)
        hoja = load_workbook(RAIZ / "docs/ejemplos/historicos/ejemplo-ot-historicas.xlsx").active
        columna = [c.value for c in hoja[1]].index("Número de serie")
        self.assertTrue(hoja.cell(2, columna + 1).value)

    def test_lista_de_historicos_busca_y_muestra_la_serie(self):
        OrdenTrabajoHistorica.objects.create(folio="5001", numero_serie="S-778")
        OrdenTrabajoHistorica.objects.create(folio="5002", numero_serie="OTRA")
        self.entrar("direccion")
        r = self.client.get(reverse("catalogos:historicos"), {"pestana": "ot", "q": "S-778"})
        self.assertContains(r, "S-778")
        self.assertNotContains(r, "5002")
