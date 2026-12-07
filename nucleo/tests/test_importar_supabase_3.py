"""Importación desde Supabase, bloque 3: comercial (catálogos, levantamientos, cotizaciones, oportunidades)."""

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from djangom.actividades.models import Actividad
from djangom.embudo.models import Oportunidad
from djangom.ventas.models import PartidaVenta

from comercial.models import Componente, Cotizacion, FichaOportunidad, Levantamiento, PaqueteComponentes
from nucleo.folios import folio, folio_cotizacion
from nucleo.models import Parametros, RazonSocial, TerminosCondiciones


def u(n, bloque=0):
    return f"{bloque:08d}-0000-0000-0000-{n:012d}"


COE, CLI, CLI2, PROD, VEND = u(1), u(2), u(3), u(4), u(5)
ETAPA_ENV, ETAPA_LLAMADA = u(10), u(11)


def cotizacion(n, folio, **extra):
    base = {
        "id": u(n, 7), "folio": folio, "razon_social_id": COE, "cliente_id": CLI, "vendedor_id": VEND,
        "fecha": "2026-10-01", "fecha_vencimiento": "2026-10-08", "moneda": "MXN", "tipo_cambio": 1.0,
        "subtotal": 200.0, "iva_monto": 32.0, "total": 232.0, "estado": "enviada", "notas": "interna",
        "notas_observaciones": "para el cliente", "contacto_id": None, "atencion_a": "Ana", "vigencia_dias": 7,
        "aplica_iva": True, "iva_porcentaje": 16.0, "descuento_monto": 0.0, "descuento_porcentaje": 0.0,
        "etiquetas": ["urgente"], "terminos_id": None, "tiempo_entrega_texto": "2 semanas", "condiciones_pago_texto": "Contado",
        "lugar_entrega": "LAB, GUADALAJARA", "terminos_texto": "PRECIOS MAS IVA", "motivo_perdida": None, "competidor": None,
        "levantamiento_id": None, "enviada_en": "2026-10-01T10:00:00+00:00", "aceptada_en": None, "oc_cliente": None,
        "version": 1, "cotizacion_padre_id": None, "convertida_en": None, "cancelada_en": None, "motivo_cancelacion": None,
        "created_at": "2026-10-01T09:00:00+00:00", "updated_at": "2026-10-02T09:00:00+00:00", "created_by": VEND,
    }
    return {**base, **extra}


def partida(n, cot, **extra):
    base = {"id": u(n, 8), "cotizacion_id": cot, "orden": 1, "tipo": "catalogo", "producto_id": PROD, "codigo": "P-1",
            "descripcion": "Pieza", "cantidad": 2.0, "precio_unitario": 100.0, "importe": 200.0, "unidad": "Pieza",
            "marca": "ABB", "tiempo_entrega_partida": "1 sem", "notas_internas": None,
            "created_at": "2026-10-01T09:00:00+00:00"}
    return {**base, **extra}


def oportunidad(n, **extra):
    base = {"id": u(n, 9), "cliente_id": CLI, "contacto_id": None, "vendedor_id": VEND, "titulo": f"Oportunidad {n}",
            "descripcion": "nota", "linea_marca": "ABB", "monto_estimado": 200.0, "moneda": "MXN", "etapa_id": ETAPA_ENV,
            "categoria_forecast": "upside", "probabilidad": 50, "probabilidad_manual": None,
            "fecha_cierre_estimada": "2026-10-30", "disponibilidad": None, "proxima_accion": "Llamar",
            "fecha_proxima_accion": "2026-12-01", "cotizacion_id": None, "estado": "abierta", "motivo_perdida": None,
            "competidor": "Otra SA", "cerrada_en": None, "created_at": "2026-10-01T09:00:00+00:00",
            "updated_at": "2026-10-05T09:00:00+00:00", "criterio_id": None, "levantamiento_id": None}
    return {**base, **extra}


FILAS = {
    "razones_sociales": [{"id": COE, "nombre": "COEBSA", "nombre_corto": "COEBSA", "prefijo_folio": "COE", "activo": True}],
    "profiles": [{"id": VEND, "email": "vende@prueba.mx", "nombre_completo": "Vendedor Uno", "rol": "ventas"}],
    "productos": [{"id": PROD, "clave": "P-1", "descripcion": "Pieza", "activo": True, "razon_social_id": COE, "unidad": "PZA",
                   "familia_catalogo_id": None, "precio_lista": 100.0}],
    "clientes": [
        {"id": CLI, "razon_social": "Cliente Uno", "activo": True, "codigo": 1001, "moneda_default": "MXN", "etiquetas": []},
        {"id": CLI2, "razon_social": "Cliente Dos", "activo": True, "codigo": 1002, "moneda_default": "MXN", "etiquetas": []},
    ],
    "configuracion": [
        {"id": u(1, 1), "clave": "iva_porcentaje", "valor": "8", "descripcion": ""},
        {"id": u(2, 1), "clave": "tipo_cambio_usd", "valor": "19.5", "descripcion": ""},
        {"id": u(3, 1), "clave": "umbral_forecast_marca", "valor": "3000", "descripcion": ""},
    ],
    "folios": [{"id": u(1, 2), "razon_social_id": COE, "documento": "cotizacion", "ultimo_numero": 40010}],
    "terminos_condiciones": [{"id": u(1, 3), "nombre": "Venta", "contenido": "TEXTO", "razon_social_id": None,
                              "es_default": True, "activo": True, "tiempo_entrega_texto": "1 sem"}],
    "resultados_seguimiento": [{"id": u(1, 4), "nombre": "Interesado", "orden": 1, "activo": True}],
    "acciones_seguimiento": [{"id": u(1, 5), "nombre": "Llamada de seguimiento", "orden": 1, "activo": True}],
    "etapas_embudo": [{"id": ETAPA_ENV, "nombre": "Cotización enviada"}, {"id": ETAPA_LLAMADA, "nombre": "Primera llamada"}],
    "componente_sets": [{"id": u(1, 6), "nombre": "Acoplamiento A", "descripcion": "x", "created_by": VEND,
                         "created_at": "2026-09-01T00:00:00+00:00"}],
    "componente_set_items": [{"id": u(1, 6) [:-1] + "9", "set_id": u(1, 6), "orden": 1, "producto_id": PROD,
                              "descripcion": "Cople", "cantidad": 1.0, "costo_unitario": 50.0, "moneda": "MXN",
                              "requiere_compra": False, "notas": None}],
    "levantamientos": [{"id": u(1, 10), "folio": "COE-LV-2026-0007", "razon_social_id": COE, "cliente_id": CLI,
                        "contacto_id": None, "vendedor_id": VEND, "estado": "cotizado", "fecha": "2026-09-10", "rev": 2,
                        "planta_ubicacion": "Planta 1", "flujo_valor": 6.5, "flujo_unidad": "m3/h", "fluido": "agua",
                        "tipo_solicitud": "inventada", "caracteristicas": ["sanitario"], "contiene_solidos": True,
                        "created_at": "2026-09-10T00:00:00+00:00", "updated_at": "2026-09-11T00:00:00+00:00"}],
    "cotizaciones": [
        cotizacion(1, "38600", levantamiento_id=u(1, 10)),
        cotizacion(2, "38601", estado="aceptada", aceptada_en="2026-10-03T10:00:00+00:00", oc_cliente="OC-9"),
        cotizacion(3, "38602", descuento_monto=20.0, subtotal=180.0, iva_monto=28.8, total=208.8, estado="borrador"),
        cotizacion(4, "38603", estado="cancelada", cancelada_en="2026-10-04T00:00:00+00:00", motivo_cancelacion="Ya no"),
        cotizacion(5, "38604", estado="aceptada", aceptada_en="2026-10-03T10:00:00+00:00"),  # será la versión anterior
        cotizacion(6, "38604-V2", estado="enviada", version=2, cotizacion_padre_id=u(5, 7),
                   created_at="2026-10-06T09:00:00+00:00"),
        cotizacion(7, "38605", moneda="USD", tipo_cambio=18.5, estado="perdida", motivo_perdida="Precio"),
    ],
    "cotizacion_partidas": [
        partida(1, u(1, 7)), partida(2, u(2, 7)), partida(3, u(3, 7), cantidad=2.0, importe=200.0),
        partida(4, u(4, 7)), partida(5, u(5, 7)), partida(6, u(6, 7)),
        partida(7, u(7, 7), tipo="libre", producto_id=None, codigo=None, descripcion="Servicio libre"),
        partida(8, u(1, 7), orden=2, tipo="equipo", unidad="Equipo"),
    ],
    "partida_componentes": [{"id": u(1, 11), "partida_id": u(8, 8), "producto_id": PROD, "descripcion": "Motor",
                             "cantidad": 1.0, "costo_unitario": 800.0, "moneda": "MXN", "requiere_compra": True,
                             "notas": "n", "marca": "WEG"}],
    "oportunidades": [
        oportunidad(1, cotizacion_id=u(2, 7), estado="ganada", cerrada_en="2026-10-03T10:00:00+00:00",
                    categoria_forecast="commit"),
        oportunidad(2, cotizacion_id=u(5, 7), estado="ganada", cerrada_en="2026-10-06T10:00:00+00:00"),
        oportunidad(3, estado="perdida", motivo_perdida=None, cerrada_en="2026-10-07T10:00:00+00:00", etapa_id=ETAPA_LLAMADA),
        oportunidad(4, etapa_id=ETAPA_LLAMADA, categoria_forecast="omit"),
    ],
    "seguimientos": [{"id": u(1, 12), "oportunidad_id": u(4, 9), "tipo": "llamada", "fecha": "2026-10-23T03:10:56+00:00",
                      "descripcion": "Se llamó", "usuario_id": VEND, "proxima_accion": "Volver a llamar",
                      "fecha_proxima_accion": "2026-10-28", "resultado_id": u(1, 4), "created_at": "2026-10-23T03:10:56+00:00"}],
}


class ImportarBloque3(TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        for tabla, filas in FILAS.items():
            (self.carpeta / f"{tabla}.jsonl").write_text("\n".join(json.dumps(f) for f in filas), encoding="utf-8")
        self.importar("1")
        self.importar("2")
        self.importar("3")

    def importar(self, bloque):
        salida = StringIO()
        call_command("importar_supabase", "--origen", str(self.carpeta), "--bloque", bloque, stdout=salida)
        return salida.getvalue()

    def test_catalogos_y_parametros(self):
        p = Parametros.actuales()
        self.assertEqual((p.iva_tasa, p.tc_usd), (Decimal("8"), Decimal("19.5")))
        t = TerminosCondiciones.objects.get(nombre="Venta")
        self.assertEqual((t.texto, t.por_defecto), ("TEXTO", True))
        self.assertEqual(PaqueteComponentes.objects.get().componentes.get().descripcion, "Cople")

    def test_la_numeracion_sigue_despues_de_lo_importado(self):
        from django.db import transaction

        with transaction.atomic():
            self.assertEqual(folio_cotizacion(), "40011")  # max(contador 40010, folios de cotización)
            self.assertEqual(folio(RazonSocial.objects.get(), "levantamiento", fecha=None), "COE-LV-2026-0008")

    def test_levantamiento_conserva_sus_datos_y_vacia_lo_que_no_es_opcion(self):
        lv = Levantamiento.objects.get()
        self.assertEqual((lv.folio, lv.estado, lv.rev, lv.planta, lv.flujo_valor, lv.flujo_unidad, lv.fluido),
                         ("COE-LV-2026-0007", "cotizado", 2, "Planta 1", Decimal("6.5"), "m3/h", "agua"))
        self.assertEqual((lv.tipo_solicitud, lv.caracteristicas, lv.contiene_solidos), ("", ["sanitario"], True))
        self.assertEqual(lv.cliente.nombre, "Cliente Uno")

    def test_cotizacion_conserva_folio_fechas_y_montos(self):
        c = Cotizacion.objects.get(folio="38600")
        v = c.venta
        self.assertEqual((v.estado, v.folio, str(v.fecha), str(v.vigencia)), ("enviada", "COT-38600", "2026-10-01", "2026-10-08"))
        self.assertEqual((v.subtotal, v.traslados, v.total), (Decimal("400.00"), Decimal("64.00"), Decimal("464.00")))
        self.assertEqual((c.atencion_a, c.tiempo_entrega, c.condiciones_pago, c.etiquetas), ("Ana", "2 semanas", "Contado", ["urgente"]))
        self.assertEqual((v.notas, v.notas_internas), ("para el cliente", "interna"))
        self.assertEqual(c.creado.isoformat()[:10], "2026-10-01")
        self.assertEqual(c.levantamiento.folio, "COE-LV-2026-0007")
        self.assertEqual(v.vendedor, None)  # la cuenta del VPS no existe aún: el nombre queda aparte
        self.assertEqual(v.extra["vendedor_anterior"], "Vendedor Uno")

    def test_partidas_y_componentes(self):
        c = Cotizacion.objects.get(folio="38600")
        uno, equipo = c.venta.partidas.order_by("orden")
        self.assertEqual((uno.producto.codigo, uno.cantidad, uno.precio_unitario, uno.coebsa.marca, uno.coebsa.unidad),
                         ("P-1", Decimal("2"), Decimal("100"), "ABB", "pieza"))
        self.assertEqual((equipo.coebsa.tipo, equipo.coebsa.unidad), ("equipo", "equipo"))
        comp = Componente.objects.get()
        self.assertEqual((comp.partida_id, comp.costo_unitario, comp.requiere_compra, comp.marca), (equipo.pk, Decimal("800"), True, "WEG"))
        libre = Cotizacion.objects.get(folio="38605").venta.partidas.get()
        self.assertIsNone(libre.producto)

    def test_estados(self):
        estados = {c.folio: (c.estado, c.venta.estado) for c in Cotizacion.objects.all()}
        self.assertEqual(estados["38601"], ("aceptada", "aceptada"))
        self.assertEqual(estados["38602"], ("borrador", "borrador"))
        self.assertEqual(estados["38603"], ("cancelada", "cancelada"))
        self.assertEqual(estados["38605"], ("perdida", "enviada"))
        pedido = Cotizacion.objects.get(folio="38601").venta
        self.assertEqual(pedido.folio_pedido, "PED-38601")
        self.assertEqual(str(pedido.aceptada_el.date()), "2026-10-03")
        self.assertEqual(Cotizacion.objects.get(folio="38601").oc_cliente, "OC-9")
        self.assertEqual(Cotizacion.objects.get(folio="38603").venta.motivo_cancelacion, "Ya no")

    def test_versiones(self):
        v1, v2 = Cotizacion.objects.get(folio="38604"), Cotizacion.objects.get(folio="38604-V2")
        self.assertEqual((v2.version, v2.padre_id), (2, v1.pk))
        self.assertEqual((v1.estado, v1.venta.estado), ("reemplazada", "cancelada"))
        self.assertEqual(str(v1.reemplazada_en.date()), "2026-10-06")

    def test_descuento_en_pesos_pasa_a_porcentaje_y_conserva_el_total(self):
        c = Cotizacion.objects.get(folio="38602")
        self.assertEqual(c.descuento_porcentaje, Decimal("10.00"))  # 20 sobre 200
        self.assertEqual(c.venta.total, Decimal("208.80"))
        self.assertIn("Descuento original: $20.00", c.venta.notas_internas)

    def test_oportunidades(self):
        ganada, ganada2, perdida, abierta = (Oportunidad.objects.get(titulo=f"Oportunidad {n}") for n in (1, 2, 3, 4))
        self.assertEqual((ganada.etapa.tipo, str(ganada.fecha_cierre)), ("ganada", "2026-10-03"))
        self.assertEqual((perdida.etapa.tipo, perdida.motivo_perdida.nombre), ("perdida", "Otro"))  # sin motivo: Otro
        self.assertEqual((abierta.etapa.nombre, abierta.extra["etapa_anterior"]), ("Nueva", "Primera llamada"))
        self.assertEqual(Oportunidad.objects.get(titulo="Oportunidad 1").ficha.categoria_forecast, "comprometido")
        self.assertEqual(abierta.ficha.categoria_forecast, "omitido")
        self.assertEqual((abierta.ficha.razon_social.prefijo_folios, abierta.ficha.proxima_accion), ("COE", "Llamar"))
        self.assertEqual(ganada.creado.isoformat()[:10], "2026-10-01")
        self.assertEqual(abierta.extra["competidor"], "Otra SA")
        self.assertIsNone(abierta.probabilidad)  # la de su etapa
        self.assertEqual(FichaOportunidad.objects.count(), 4)
        self.assertEqual(ganada2.documento.pk, Cotizacion.objects.get(folio="38604-V2").venta_id)  # la última versión

    def test_la_oportunidad_y_sus_versiones_quedan_ligadas(self):
        op = Oportunidad.objects.get(titulo="Oportunidad 2")
        self.assertEqual({c.folio for c in Cotizacion.objects.filter(oportunidad=op)}, {"38604", "38604-V2"})
        self.assertEqual(Cotizacion.objects.get(folio="38601").oportunidad.titulo, "Oportunidad 1")

    def test_seguimiento(self):
        a = Actividad.objects.get()
        self.assertEqual((a.tipo, a.estado, a.notas, a.extra["resultado_nombre"]), ("llamada", "hecha", "Se llamó", "Interesado"))
        self.assertEqual(a.object_id, str(Oportunidad.objects.get(titulo="Oportunidad 4").pk))

    def test_se_puede_repetir_sin_duplicar(self):
        antes = (Cotizacion.objects.count(), PartidaVenta.objects.count(), Oportunidad.objects.count(), Actividad.objects.count(),
                 Componente.objects.count(), Levantamiento.objects.count())
        salida = self.importar("3")
        despues = (Cotizacion.objects.count(), PartidaVenta.objects.count(), Oportunidad.objects.count(), Actividad.objects.count(),
                   Componente.objects.count(), Levantamiento.objects.count())
        self.assertEqual(antes, despues)
        self.assertIn("cotizaciones: 7 ya estaban", salida)
