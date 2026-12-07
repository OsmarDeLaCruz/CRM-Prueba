"""djangom.gastos: cálculo con casos dorados, transiciones, reglas de aprobación, tope, CFDI y dos organizaciones."""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import contexto, permisos
from djangom.adjuntos.models import Adjunto
from djangom.auditoria import historial
from djangom.contactos import servicios as contactos
from djangom.gastos import calculo, consultas, servicios
from djangom.gastos.models import TRANSICIONES, Estado, FormaPagoGasto, Gasto
from djangom.impuestos import ErrorImpuestos
from djangom.organizacion.models import Membresia, Organizacion
from djangom.pagos.models import Pago
from tests.gastos_base import AJUSTES, FECHA, RFC_EMPRESA, UUID, Base, D, pdf, xml

IVA_16 = {"objeto_impuesto": "02", "iva": "16"}
IVA_8 = {"objeto_impuesto": "02", "iva": "8"}
EXENTO = {"objeto_impuesto": "02", "iva": "exento"}
NO_OBJETO = {"objeto_impuesto": "01"}
HONORARIOS = {"objeto_impuesto": "02", "iva": "16", "retiene_iva": "0.106667", "retiene_isr": "0.10"}

# importe, fiscal, incluye impuestos, moneda, tipo de cambio → subtotal, traslados, retenciones, total, total en pesos.
# Hechos a mano, no con la función que prueban.
CASOS_DORADOS = [
    ("ticket con IVA", "1160.00", IVA_16, True, "MXN", "1", "1000.00", "160.00", "0", "1160.00", "1160.00"),
    ("sin IVA, se le suma", "1000.00", IVA_16, False, "MXN", "1", "1000.00", "160.00", "0", "1160.00", "1160.00"),
    ("frontera 8 %", "108.00", IVA_8, True, "MXN", "1", "100.00", "8.00", "0", "108.00", "108.00"),
    ("exento", "100.00", EXENTO, True, "MXN", "1", "100.00", "0", "0", "100.00", "100.00"),
    ("no objeto", "250.50", NO_OBJETO, False, "MXN", "1", "250.50", "0", "0", "250.50", "250.50"),
    ("honorarios con retenciones", "10000.00", HONORARIOS, False, "MXN", "1", "10000.00", "1600.00", "2066.67", "9533.33",
     "9533.33"),
    ("centavo del desglose", "116.01", IVA_16, True, "MXN", "1", "100.01", "16.00", "0", "116.01", "116.01"),
    ("dólares con IVA", "100.00", IVA_16, True, "USD", "17.25", "86.21", "13.79", "0", "100.00", "1725.00"),
    ("tipo de cambio de 6 decimales", "33.33", NO_OBJETO, False, "USD", "17.123456", "33.33", "0", "0", "33.33", "570.72"),
    ("el medio centavo sube", "0.50", NO_OBJETO, False, "EUR", "1.01", "0.50", "0", "0", "0.50", "0.51"),
]  # fmt: skip


class CalculoTests(SimpleTestCase):
    def test_casos_dorados(self):
        for nombre, importe, fiscal, incluye, moneda, tc, subtotal, traslados, retenciones, total, mxn in CASOS_DORADOS:
            with self.subTest(nombre):
                r = calculo.calcular_importes(
                    D(importe), fiscal, incluye_impuestos=incluye, moneda=moneda, tipo_cambio=D(tc)
                )
                self.assertEqual(
                    (r.subtotal, r.traslados, r.retenciones, r.total, r.total_mxn),
                    (D(subtotal), D(traslados), D(retenciones), D(total), D(mxn)),
                )

    def test_todo_es_decimal(self):
        r = calculo.calcular_importes(D("1160.00"), IVA_16)
        for campo in ("subtotal", "descuento", "traslados", "retenciones", "total", "total_mxn"):
            self.assertIsInstance(getattr(r, campo), Decimal)

    def test_fiscal_invalido_y_float(self):
        with self.assertRaises(ErrorImpuestos):
            calculo.calcular_importes(D("10"), {"objeto_impuesto": "02", "iva": "99"})
        with self.assertRaises(ErrorImpuestos):
            calculo.calcular_importes(0.1, IVA_16)


class CapturaTests(Base):
    def test_alta_con_folio_montos_y_bitacora(self):
        g = self.gasto(extra={"centro": "A"}, proveedor=self.proveedor)
        self.assertTrue(g.folio.startswith("GTO-"))
        self.assertEqual((g.estado, g.subtotal, g.traslados, g.total, g.total_mxn),
                         (Estado.BORRADOR, D("100.00"), D("16.00"), D("116.00"), D("116.00")))  # fmt: skip
        self.assertEqual((g.hecho_por, g.creado_por, g.extra), (self.ana, self.ana, {"centro": "A"}))
        self.assertEqual(historial(g).count(), 1)

    def test_el_fiscal_sale_de_la_captura_de_la_categoria_o_del_proyecto(self):
        exenta = servicios.crear_categoria(self.jefa, {"nombre": "Exenta", "fiscal": EXENTO, "exige_comprobante": False})
        self.assertEqual(self.gasto(categoria=exenta).traslados, D("0"))
        self.assertEqual(self.gasto(categoria=exenta, fiscal=IVA_16).traslados, D("16.00"))
        with override_settings(DJANGOM={**AJUSTES, "GASTOS_FISCAL": EXENTO}):
            self.assertEqual(self.gasto().traslados, D("0"))

    def test_dolares_piden_tipo_de_cambio_y_pesos_lo_ignoran(self):
        with self.assertRaises(ValidationError) as caso:
            self.gasto(moneda="USD")
        self.assertIn("tipo_cambio", caso.exception.message_dict)
        self.assertEqual(self.gasto(tipo_cambio=D("20")).tipo_cambio, D("1"))
        g = self.gasto(moneda="USD", tipo_cambio=D("17.25"), importe=D("100.00"))
        self.assertEqual((g.total, g.total_mxn), (D("100.00"), D("1725.00")))

    def test_reglas_de_captura(self):
        casos = {
            "importe": {"importe": D("0")},
            "concepto": {"concepto": "  "},
            "fecha": {"fecha": timezone.localdate() + timedelta(days=1)},
            "forma_pago": {"forma_pago": "tarjeta"},
            "uuid": {"uuid": "no-es-uuid"},
            "fiscal": {"fiscal": {"objeto_impuesto": "02", "iva": "99"}},
        }
        for campo, datos in casos.items():
            with self.subTest(campo), self.assertRaises(ValidationError) as caso:
                self.gasto(**datos)
            self.assertIn(campo, caso.exception.message_dict)
        self.assertEqual(Gasto.objects.count(), 0)

    def test_categoria_inactiva_no_se_usa(self):
        inactiva = servicios.editar_categoria(self.papeleria, self.jefa, {"activo": False})
        with self.assertRaises(ValidationError) as caso:
            self.gasto(categoria=inactiva)
        self.assertIn("categoria", caso.exception.message_dict)

    def test_el_proveedor_tiene_que_serlo(self):
        cliente = contactos.crear(self.jefa, {
            "tipo": "empresa", "nombre": "Solo cliente", "es_cliente": True, "es_proveedor": False,
            "rfc": "CLI010101AB4", "regimen_fiscal": "601", "cp_fiscal": "44100",
        })  # fmt: skip
        with self.assertRaises(ValidationError) as caso:
            self.gasto(proveedor=cliente)
        self.assertIn("proveedor", caso.exception.message_dict)

    def test_capturar_por_otro_solo_si_administra(self):
        with self.assertRaises(ValidationError) as caso:
            servicios.crear(self.ana, {"categoria": self.papeleria, "concepto": "x", "importe": D("1")}, hecho_por=self.beto)
        self.assertIn("hecho_por", caso.exception.message_dict)
        datos = {"categoria": self.papeleria, "concepto": "x", "importe": D("1")}
        g = servicios.crear(self.jefa, datos, hecho_por=self.beto)
        self.assertEqual((g.hecho_por, g.creado_por), (self.beto, self.jefa))

    def test_editar_recalcula_y_solo_en_borrador(self):
        g = self.gasto()
        g = servicios.editar(g, self.ana, {"importe": D("232.00")})
        self.assertEqual(g.total, D("232.00"))
        servicios.enviar(g, self.ana)
        with self.assertRaises(ValidationError):
            servicios.editar(g, self.ana, {"importe": D("1.00")})
        self.assertEqual(Gasto.objects.get(pk=g.pk).total, D("232.00"))

    def test_quien_aprueba_no_retoca_el_borrador_de_otro(self):
        g = self.gasto()
        with self.assertRaises(ValidationError):
            servicios.editar(g, self.jefa, {"importe": D("1.00")})
        with self.assertRaises(ValidationError):
            servicios.enviar(g, self.jefa)

    def test_categoria_con_nombre_repetido(self):
        with self.assertRaises(ValidationError) as caso:
            servicios.crear_categoria(self.jefa, {"nombre": "viáticos"})
        self.assertIn("nombre", caso.exception.message_dict)


class TransicionesTests(Base):
    def llegar(self, estado: str) -> Gasto:
        if estado == Estado.BORRADOR:
            return self.gasto()
        if estado == Estado.ENVIADO:
            return self.enviado()
        if estado == Estado.APROBADO:
            return self.aprobado()
        if estado == Estado.RECHAZADO:
            return servicios.rechazar(self.enviado(), self.jefa, "Falta firma")
        if estado == Estado.REEMBOLSADO:
            return servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        return servicios.cancelar(self.gasto(), self.ana, "Error")

    def mover(self, gasto, destino):
        if destino == Estado.ENVIADO:
            return servicios.enviar(gasto, self.ana)
        if destino == Estado.APROBADO:
            return servicios.aprobar(gasto, self.jefa)
        if destino == Estado.RECHAZADO:
            return servicios.rechazar(gasto, self.jefa, "No")
        if destino == Estado.REEMBOLSADO:
            return servicios.reembolsar(gasto, self.jefa, "SPEI 2")
        if destino == Estado.CANCELADO:
            return servicios.cancelar(gasto, self.ana, "Ya no")
        return servicios.corregir(gasto, self.ana)

    def test_toda_la_matriz(self):
        for origen in Estado.values:
            for destino in Estado.values:
                if origen == destino:
                    continue
                with self.subTest(origen=origen, destino=destino):
                    gasto = self.llegar(origen)
                    if destino in TRANSICIONES[Estado(origen)]:
                        self.assertEqual(self.mover(gasto, destino).estado, destino)
                    else:
                        with self.assertRaises(ValidationError):
                            self.mover(gasto, destino)
                        self.assertEqual(Gasto.objects.get(pk=gasto.pk).estado, origen)

    def test_rechazo_pide_motivo_y_se_corrige(self):
        g = self.enviado()
        with self.assertRaises(ValidationError) as caso:
            servicios.rechazar(g, self.jefa, "  ")
        self.assertIn("motivo", caso.exception.message_dict)
        g = servicios.rechazar(g, self.jefa, "Falta firma")
        self.assertEqual((g.motivo_rechazo, g.revisado_por), ("Falta firma", self.jefa))
        g = servicios.corregir(g, self.ana)
        self.assertEqual((g.estado, g.motivo_rechazo, g.revisado_por), (Estado.BORRADOR, "", None))
        self.assertTrue(any("Falta firma" in r.nota for r in historial(g)))
        servicios.editar(g, self.ana, {"importe": D("58.00")})
        self.assertEqual(servicios.enviar(g, self.ana).estado, Estado.ENVIADO)

    def test_cancelar_pide_motivo(self):
        with self.assertRaises(ValidationError):
            servicios.cancelar(self.gasto(), self.ana, "")

    def test_cada_transicion_deja_bitacora(self):
        g = self.aprobado()
        estados = [r.cambios.get("estado") for r in historial(g) if r.cambios]
        self.assertIn(["borrador", "enviado"], estados)
        self.assertIn(["enviado", "aprobado"], estados)


class AutoaprobacionTests(Base):
    def test_rechazada_aun_con_permiso(self):
        g = self.enviado(self.jefa)
        with self.assertRaises(ValidationError):
            servicios.aprobar(g, self.jefa)
        with self.assertRaises(ValidationError):
            servicios.rechazar(g, self.jefa, "Me rechazo")
        self.assertEqual(Gasto.objects.get(pk=g.pk).estado, Estado.ENVIADO)
        self.assertEqual(servicios.aprobar(g, self.gerente).revisado_por, self.gerente)

    def test_capturar_por_otro_tampoco_deja_aprobar(self):
        datos = {"categoria": self.papeleria, "concepto": "x", "importe": D("1")}
        g = servicios.crear(self.jefa, datos, hecho_por=self.ana)
        servicios.enviar(g, self.ana)
        with self.assertRaises(ValidationError):
            servicios.aprobar(g, self.jefa)
        self.assertEqual(servicios.aprobar(g, self.gerente).estado, Estado.APROBADO)

    def test_sin_usuario_no_se_aprueba(self):
        with self.assertRaises(ValidationError):
            servicios.aprobar(self.enviado(), None)

    def test_la_base_tampoco_lo_deja(self):
        g = self.enviado()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Gasto.objects.filter(pk=g.pk).update(revisado_por=self.ana)


class TopeTests(Base):
    def en_viaticos(self, importe: str) -> Gasto:
        g = self.gasto(categoria=self.viaticos, importe=D(importe))
        servicios.adjuntar_comprobante(g, self.ana, pdf())
        return g

    def test_en_el_tope_pasa_y_un_centavo_arriba_no(self):
        self.assertEqual(servicios.enviar(self.en_viaticos("1000.00"), self.ana).estado, Estado.ENVIADO)
        g = self.en_viaticos("1000.01")
        with self.assertRaises(ValidationError) as caso:
            servicios.enviar(g, self.ana)
        self.assertIn("total", caso.exception.message_dict)
        self.assertEqual(Gasto.objects.get(pk=g.pk).estado, Estado.BORRADOR)

    def test_se_mide_en_pesos(self):
        g = self.gasto(categoria=self.viaticos, importe=D("100.00"), moneda="USD", tipo_cambio=D("20"))
        servicios.adjuntar_comprobante(g, self.ana, pdf())
        with self.assertRaises(ValidationError):
            servicios.enviar(g, self.ana)

    def test_es_dato_configurable(self):
        g = self.en_viaticos("1500.00")
        servicios.editar_categoria(self.viaticos, self.jefa, {"tope": D("2000")})
        self.assertEqual(servicios.enviar(g, self.ana).estado, Estado.ENVIADO)
        g = self.en_viaticos("3000.00")
        servicios.editar_categoria(self.viaticos, self.jefa, {"tope": None})
        self.assertEqual(servicios.enviar(g, self.ana).estado, Estado.ENVIADO)

    def test_tope_negativo_rechazado(self):
        with self.assertRaises(ValidationError):
            servicios.editar_categoria(self.viaticos, self.jefa, {"tope": D("-1")})

    def test_categoria_que_exige_comprobante(self):
        g = self.gasto(categoria=self.viaticos)
        with self.assertRaises(ValidationError) as caso:
            servicios.enviar(g, self.ana)
        self.assertIn("comprobante", caso.exception.message_dict)
        adjunto = servicios.adjuntar_comprobante(g, self.ana, pdf())
        servicios.quitar_comprobante(g, self.ana, adjunto)
        with self.assertRaises(ValidationError):
            servicios.enviar(g, self.ana)
        servicios.adjuntar_comprobante(g, self.ana, pdf("otro.pdf"))
        self.assertEqual(servicios.enviar(g, self.ana).estado, Estado.ENVIADO)

    def test_comprobante_congelado_al_enviar(self):
        g = self.gasto()
        adjunto = servicios.adjuntar_comprobante(g, self.ana, pdf())
        servicios.enviar(g, self.ana)
        with self.assertRaises(ValidationError):
            servicios.adjuntar_comprobante(g, self.ana, pdf("dos.pdf"))
        with self.assertRaises(ValidationError):
            servicios.quitar_comprobante(g, self.ana, adjunto)


class CfdiTests(Base):
    def con_xml(self, contenido=None, usuario=None, **datos):
        campos = {"categoria": self.papeleria, **datos}
        return servicios.crear(usuario or self.ana, campos, xml=contenido if contenido is not None else xml())

    def test_el_cfdi_manda_y_se_guarda_como_comprobante(self):
        g = self.con_xml(concepto="Tornillos", importe=D("1"), fecha=FECHA)
        self.assertEqual(g.uuid, UUID)
        self.assertEqual((g.subtotal, g.traslados, g.total, g.total_mxn),
                         (D("500.00"), D("80.00"), D("580.00"), D("580.00")))  # fmt: skip
        self.assertEqual((g.proveedor, g.concepto), (self.proveedor, "Tornillos"))
        self.assertEqual(g.cfdi["emisor"]["rfc"], "PRV020202CD3")
        self.assertEqual(consultas.comprobantes_de(g).get().descripcion, servicios.DESCRIPCION_XML)

    def test_sin_concepto_toma_el_del_emisor_y_cuenta_como_comprobante(self):
        g = self.con_xml(categoria=self.viaticos)
        self.assertEqual(g.concepto, "PROVEEDORA DE EJEMPLO")
        self.assertEqual(servicios.enviar(g, self.ana).estado, Estado.ENVIADO)

    def test_cfdi_en_dolares(self):
        g = self.con_xml(xml(reemplazos={'Moneda="MXN"': 'Moneda="USD" TipoCambio="17.250000"'}))
        self.assertEqual((g.moneda, g.tipo_cambio, g.total, g.total_mxn), ("USD", D("17.25"), D("580.00"), D("10005.00")))

    def test_uuid_repetido_rechazado(self):
        self.con_xml()
        with self.assertRaises(ValidationError) as caso:
            self.con_xml(usuario=self.beto)
        self.assertIn("uuid", caso.exception.message_dict)
        self.assertEqual(Gasto.objects.count(), 1)

    def test_uuid_repetido_capturado_a_mano_y_en_minusculas(self):
        self.con_xml()
        with self.assertRaises(ValidationError) as caso:
            self.gasto(uuid=UUID.lower())
        self.assertIn("uuid", caso.exception.message_dict)

    def test_uuid_repetido_al_editar(self):
        self.con_xml()
        g = self.gasto()
        with self.assertRaises(ValidationError):
            servicios.editar(g, self.ana, {"uuid": UUID})

    def test_el_indice_cubre_la_carrera(self):
        original = self.con_xml()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Gasto.objects.filter(pk=self.gasto().pk).update(uuid=original.uuid)

    def test_cancelar_libera_el_uuid_y_rechazar_no(self):
        g = self.con_xml()
        servicios.enviar(g, self.ana)
        servicios.rechazar(g, self.jefa, "Mal")
        with self.assertRaises(ValidationError):
            self.con_xml(usuario=self.beto)
        servicios.cancelar(g, self.ana, "Lo capturó otro")
        self.assertEqual(self.con_xml(usuario=self.beto).uuid, UUID)

    def test_xml_malicioso_con_doctype_rechazado(self):
        for nombre, contenido in (
            ("xxe", xml("malicioso_xxe.xml")),
            ("bomba", b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY a "aaaa">]><a>&a;</a>'),
            ("utf16", '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a><a/>'.encode("utf-16")),
        ):
            with self.subTest(nombre), self.assertRaises(ValidationError) as caso:
                self.con_xml(contenido)
            self.assertIn("xml", caso.exception.message_dict)
        self.assertEqual(Gasto.objects.count(), 0)
        self.assertEqual(Adjunto.objects.count(), 0)

    def test_xml_malicioso_al_editar_no_toca_nada(self):
        g = self.gasto()
        with self.assertRaises(ValidationError):
            servicios.editar(g, self.ana, {}, xml=xml("malicioso_xxe.xml"))
        recargado = Gasto.objects.get(pk=g.pk)
        self.assertEqual((recargado.total, recargado.uuid), (D("116.00"), ""))

    def test_cfdi_de_otra_empresa_rechazado(self):
        with self.assertRaises(ValidationError) as caso:
            self.con_xml(xml(reemplazos={RFC_EMPRESA: "OTR010101AB3"}))
        self.assertIn("RFC de la empresa", caso.exception.message_dict["xml"][0])

    def test_sin_rfc_configurado_avisa(self):
        with override_settings(DJANGOM={k: v for k, v in AJUSTES.items() if k != "GASTOS_RFC_EMPRESA"}):
            g = self.con_xml()
        self.assertIn("no se revisó el receptor", g.avisos[0])

    def test_proveedor_elegido_contra_el_emisor(self):
        otro = contactos.crear(self.jefa, {
            "tipo": "empresa", "nombre": "Otro", "rfc": "OTR010101AB3", "regimen_fiscal": "601", "cp_fiscal": "44100",
            "es_cliente": False, "es_proveedor": True,
        })  # fmt: skip
        with self.assertRaises(ValidationError) as caso:
            self.con_xml(proveedor=otro)
        self.assertIn("xml", caso.exception.message_dict)

    def test_editar_sin_xml_conserva_lo_del_cfdi(self):
        g = self.con_xml()
        g = servicios.editar(g, self.ana, {"importe": D("1.00"), "uuid": "", "concepto": "Otro texto"})
        self.assertEqual((g.total, g.uuid, g.concepto), (D("580.00"), UUID, "Otro texto"))

    def test_otro_xml_reemplaza_al_anterior(self):
        g = self.gasto()
        g = servicios.editar(g, self.ana, {}, xml=xml())
        self.assertEqual((g.uuid, g.total), (UUID, D("580.00")))
        nuevo = "11111111-2222-4333-8444-555555555555"
        g = servicios.editar(g, self.ana, {}, xml=xml(reemplazos={UUID: nuevo}))
        self.assertEqual(g.uuid, nuevo)
        self.assertEqual(consultas.comprobantes_de(g).count(), 1)


class ReembolsoTests(Base):
    def test_registra_la_referencia_y_su_fila_en_pagos(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 123", forma_pago="03")
        self.assertEqual((g.estado, g.reembolso_referencia, g.reembolso_forma_pago, g.reembolsado_por),
                         (Estado.REEMBOLSADO, "SPEI 123", "03", self.jefa))  # fmt: skip
        self.assertEqual(g.reembolso_fecha, timezone.localdate())
        self.assertEqual(Pago.objects.get(), g.pago)

    def test_referencia_obligatoria(self):
        with self.assertRaises(ValidationError) as caso:
            servicios.reembolsar(self.aprobado(), self.jefa, " ")
        self.assertIn("referencia", caso.exception.message_dict)

    def test_lo_de_la_empresa_no_se_reembolsa(self):
        g = self.aprobado(forma_pago=FormaPagoGasto.EMPRESA)
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "SPEI 1")
        self.assertEqual(Gasto.objects.get(pk=g.pk).estado, Estado.APROBADO)

    def test_fecha_futura_y_forma_invalida(self):
        g = self.aprobado()
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "x", fecha=timezone.localdate() + timedelta(days=1))
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "x", forma_pago="ZZ")


class ReporteTests(Base):
    def setUp(self):
        self.aprobado(importe=D("116.00"), fecha=FECHA)
        self.aprobado(self.beto, importe=D("232.00"), fecha=FECHA, categoria=self.papeleria)
        taxi = servicios.crear_categoria(self.jefa, {"nombre": "Taxi", "exige_comprobante": False})
        self.taxi = taxi
        self.aprobado(importe=D("58.00"), fecha=FECHA.replace(month=9), categoria=taxi)
        self.enviado(importe=D("999.00"), fecha=FECHA)
        servicios.cancelar(self.gasto(importe=D("888.00"), fecha=FECHA), self.ana, "x")

    def reporte(self, usuario, agrupar, **params):
        qs, _, _ = consultas.del_reporte(usuario, {"periodo": "rango", "desde": "2026-09-01", "hasta": "2026-10-31", **params})
        return [(f["texto"], f["cuantos"], f["total"]) for f in consultas.por(qs, agrupar)]

    def test_por_categoria_persona_y_mes(self):
        self.assertEqual(self.reporte(self.jefa, "categoria"),
                         [("Papelería", 2, D("348.00")), ("Taxi", 1, D("58.00"))])  # fmt: skip
        self.assertEqual(self.reporte(self.jefa, "persona"),
                         [("Beto Dos", 1, D("232.00")), ("Ana Uno", 2, D("174.00"))])  # fmt: skip
        self.assertEqual(self.reporte(self.jefa, "mes"),
                         [("septiembre 2026", 1, D("58.00")), ("octubre 2026", 2, D("348.00"))])  # fmt: skip

    def test_mes_especifico(self):
        self.assertEqual(self.reporte(self.jefa, "categoria", periodo="mes", mes="2026-09", desde="", hasta=""),
                         [("Taxi", 1, D("58.00"))])  # fmt: skip

    def test_sin_estado_ignora_lo_no_aprobado_y_con_estado_lo_pide(self):
        self.assertEqual(self.reporte(self.jefa, "categoria", estado="enviado"), [("Papelería", 1, D("999.00"))])

    def test_filtra_por_categoria_y_persona(self):
        self.assertEqual(self.reporte(self.jefa, "mes", categoria=str(self.taxi.pk)), [("septiembre 2026", 1, D("58.00"))])
        self.assertEqual(self.reporte(self.jefa, "categoria", persona=str(self.beto.pk)), [("Papelería", 1, D("232.00"))])

    def test_cada_quien_suma_solo_lo_suyo(self):
        self.assertEqual(self.reporte(self.beto, "persona"), [("Beto Dos", 1, D("232.00"))])
        self.assertEqual(self.reporte(self.beto, "persona", persona=str(self.ana.pk)), [])

    def test_agrupar_desconocido(self):
        with self.assertRaises(ValueError):
            consultas.por(Gasto.objects.all(), "color")


class AlcanceTests(Base):
    def test_cada_quien_lo_suyo_y_quien_aprueba_todo(self):
        de_ana, de_beto = self.gasto(), self.gasto(self.beto)
        self.assertEqual(list(permisos.visibles(self.ana, Gasto)), [de_ana])
        self.assertEqual(list(permisos.visibles(self.beto, Gasto)), [de_beto])
        self.assertEqual(permisos.visibles(self.jefa, Gasto).count(), 2)


class DosOrganizacionesTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.norte = Organizacion.objects.create(nombre="Norte", rfc=RFC_EMPRESA, prefijo_folios="NOR")
        cls.sur = Organizacion.objects.create(nombre="Sur", rfc="OTR010101AB3", prefijo_folios="SUR")
        for usuario, org in ((cls.ana, cls.norte), (cls.jefa, cls.norte), (cls.beto, cls.sur), (cls.gerente, cls.sur)):
            Membresia.objects.create(usuario=usuario, organizacion=org)

    def test_el_gasto_queda_en_la_de_quien_captura_con_su_folio(self):
        a, b = self.gasto(), self.gasto(self.beto)
        self.assertEqual((a.organizacion, b.organizacion), (self.norte, self.sur))
        self.assertTrue(a.folio.startswith("NOR-"))
        self.assertTrue(b.folio.startswith("SUR-"))

    def test_quien_aprueba_no_ve_la_otra(self):
        a, b = self.gasto(), self.gasto(self.beto)
        self.assertEqual(list(permisos.visibles(self.jefa, Gasto)), [a])
        self.assertEqual(list(permisos.visibles(self.gerente, Gasto)), [b])

    def test_reporte_de_la_organizacion_activa(self):
        with contexto.usar(organizacion=self.norte.pk):
            servicios.aprobar(self.enviado(), self.jefa)
        with contexto.usar(organizacion=self.sur.pk):
            servicios.aprobar(self.enviado(self.beto), self.gerente)
        params = {"periodo": "mes", "mes": "2026-10"}
        with contexto.usar(organizacion=self.norte.pk):
            qs, _, _ = consultas.del_reporte(self.jefa, params)
            self.assertEqual([f["total"] for f in consultas.por(qs, "persona")], [D("116.00")])

    def test_categoria_de_la_otra_rechazada(self):
        del_sur = servicios.crear_categoria(self.gerente, {"nombre": "Solo Sur", "exige_comprobante": False})
        self.assertEqual(del_sur.organizacion, self.sur)
        with self.assertRaises(ValidationError) as caso:
            self.gasto(categoria=del_sur)
        self.assertIn("categoria", caso.exception.message_dict)
        self.assertNotIn(del_sur, consultas.categorias_de(self.jefa))
        self.assertIn(self.papeleria, consultas.categorias_de(self.jefa))

    def test_mismo_nombre_de_categoria_en_cada_una(self):
        a = servicios.crear_categoria(self.jefa, {"nombre": "Comidas"})
        b = servicios.crear_categoria(self.gerente, {"nombre": "Comidas"})
        self.assertNotEqual(a.organizacion, b.organizacion)

    def test_el_receptor_es_el_de_la_organizacion(self):
        datos = {"categoria": self.papeleria}
        self.assertEqual(servicios.crear(self.ana, datos, xml=xml()).organizacion, self.norte)
        nuevo = "11111111-2222-4333-8444-555555555555"
        with self.assertRaises(ValidationError) as caso:
            servicios.crear(self.beto, datos, xml=xml(reemplazos={UUID: nuevo}))
        self.assertIn("RFC de la empresa", caso.exception.message_dict["xml"][0])

    def test_un_uuid_no_se_cobra_en_las_dos_ni_delata_el_folio(self):
        original = self.gasto(uuid=UUID)
        with self.assertRaises(ValidationError) as caso:
            self.gasto(self.beto, uuid=UUID)
        self.assertNotIn(original.folio, caso.exception.message_dict["uuid"][0])


class CfdiEnOtraMonedaTests(Base):
    """Hallazgo de revisión del 2026-11-04, descartado: se decía que un gasto con XML en otra moneda y tipo de cambio ausente
    o de 1 o menos se creaba y luego no se podía editar. No se crea: `leer` y `_revisar` lo paran en el alta con la misma
    regla, y el tipo de cambio que sí entra se edita sin problema."""

    def alta(self, atributos):
        contenido = xml(reemplazos={'Moneda="MXN"': f'Moneda="USD"{atributos}'})
        return servicios.crear(self.ana, {"categoria": self.papeleria}, xml=contenido)

    def test_sin_tipo_de_cambio_o_en_cero_no_se_crea(self):
        for atributos in ("", ' TipoCambio="0"', ' TipoCambio="-2"'):
            with self.subTest(atributos):
                with self.assertRaises(ValidationError) as caso:
                    self.alta(atributos)
                self.assertIn("xml", caso.exception.message_dict)
        self.assertEqual(Gasto.objects.count(), 0)

    def test_con_tipo_de_cambio_de_uno_no_se_crea(self):
        with self.assertRaises(ValidationError) as caso:
            self.alta(' TipoCambio="1"')
        self.assertIn("tipo_cambio", caso.exception.message_dict)
        self.assertEqual(Gasto.objects.count(), 0)

    def test_menor_que_uno_se_crea_y_se_edita(self):
        g = self.alta(' TipoCambio="0.050000"')
        self.assertEqual((g.moneda, g.tipo_cambio), ("USD", D("0.05")))
        editado = servicios.editar(g, self.ana, {"concepto": "Otro concepto", "tipo_cambio": D("9")})
        self.assertEqual((editado.concepto, editado.tipo_cambio), ("Otro concepto", D("0.05")))
