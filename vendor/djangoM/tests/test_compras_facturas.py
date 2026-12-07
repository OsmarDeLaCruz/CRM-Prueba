"""djangom.compras: lector de CFDI 4.0 recibido (válido, con retenciones, malicioso, de más tamaño, de otra versión),
alta de la factura del proveedor por XML y a mano (UUID repetido, RFC ajeno, total que no cuadra contra lo recibido),
pago parcial y total con djangom.pagos (el saldo sale solo de pagos) y el estado que lo refleja.

Hallazgos de origen: ninguno (módulo en incubación, docs/dominio.md). La regla de pagos en una sola tabla es de Chamba
(2romano: cobros que no dejaron fila).
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from djangom.adjuntos.models import Adjunto
from djangom.compras import cfdi_recibido, servicios
from djangom.compras.models import EstadoFactura, FacturaProveedor
from djangom.contactos.models import Contacto
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Direccion, Pago
from tests.busqueda_base import BusquedaNormalizada

from .compras_base import AJUSTES, Base, D, xml

UUID = "6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B"


class LectorTest(Base):
    def test_lee_la_factura(self):
        c = cfdi_recibido.leer(xml())
        self.assertEqual((c.uuid, c.serie, c.folio, c.fecha), (UUID, "A", "1024", date(2026, 10, 1)))
        self.assertEqual(
            (c.emisor_rfc, c.receptor_rfc, c.emisor_nombre), ("PRV020202CD3", "EMP010101AB2", "PROVEEDORA DE EJEMPLO")
        )
        self.assertEqual(
            (c.subtotal, c.total_traslados, c.total_retenciones, c.total),
            (D("500.00"), D("80.00"), D("0"), D("580.00")),
        )
        self.assertEqual((c.moneda, c.metodo_pago, c.forma_pago), ("MXN", "PPD", "99"))
        self.assertEqual(len(c.conceptos), 1)
        self.assertEqual((c.conceptos[0].cantidad, c.conceptos[0].valor_unitario), (D("10"), D("50.00")))
        self.assertEqual((c.traslados[0].nombre, c.traslados[0].tasa), ("IVA", D("0.160000")))
        self.assertEqual(c.avisos, [])

    def test_lee_retenciones(self):
        c = cfdi_recibido.leer(xml("factura_retenciones.xml"))
        self.assertEqual(
            (c.subtotal, c.total_traslados, c.total_retenciones, c.total),
            (D("1000.00"), D("160.00"), D("40.00"), D("1120.00")),
        )
        self.assertEqual([(r.nombre, r.importe) for r in c.retenciones], [("IVA", D("40.00"))])
        self.assertEqual(c.resumen()["retenciones"][0]["importe"], "40.00")

    def test_rechaza_entidad_externa(self):
        with self.assertRaises(cfdi_recibido.CfdiInvalido) as error:
            cfdi_recibido.leer(xml("malicioso_xxe.xml"))
        self.assertIn("DOCTYPE", error.exception.messages[0])

    def test_rechaza_expansion_de_entidades_sin_doctype_visible_en_otra_codificacion(self):
        bomba = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY a "aaaa">]><a>&a;</a>'.encode("utf-16")
        with self.assertRaises(cfdi_recibido.CfdiInvalido) as error:
            cfdi_recibido.leer(bomba)
        self.assertIn("UTF-8", error.exception.messages[0])

    def test_rechaza_utf16_sin_bom_que_esconde_el_doctype(self):
        """Auditoría de seguridad run-1, 2026-11-15, compras.cfdi_recibido.utf16-doctype-guard-bypass: UTF-16 sin BOM
        pasa como UTF-8 válido (los NUL lo son) y la revisión de DOCTYPE no lo ve; expat sí lo lee como UTF-16."""
        bomba = '<!DOCTYPE a [<!ENTITY b "bbbb"><!ENTITY a "&b;&b;&b;">]><a>&a;</a>'
        for codificacion in ("utf-16-le", "utf-16-be", "utf-32-le"):
            with self.subTest(codificacion), self.assertRaises(cfdi_recibido.CfdiInvalido) as error:
                cfdi_recibido.leer(bomba.encode(codificacion))
            self.assertIn("UTF-8", error.exception.messages[0])

    def test_parsea_siempre_con_defusedxml(self):
        """Auditoría de seguridad run-1, 2026-11-15, compras.cfdi_recibido.utf16-doctype-guard-bypass: defusedxml es
        dependencia y el lector lo usa siempre, no solo si está instalado."""
        from unittest import mock

        from defusedxml import ElementTree as seguro

        with mock.patch.object(seguro, "fromstring", wraps=seguro.fromstring) as parsear:
            cfdi_recibido.leer(xml())
        parsear.assert_called_once()
        self.assertTrue(parsear.call_args.kwargs.get("forbid_dtd"))

    def test_rechaza_lo_que_no_es_cfdi_40(self):
        casos = {
            "tamaño": (b"<a>" + b" " * 1024 * 1024 + b"</a>", "pesa más"),
            "vacío": (b"   ", "vacío"),
            "roto": (b"<cfdi:Comprobante", "bien formado"),
            "otra raíz": (b"<factura/>", "no es un CFDI"),
            "versión": (xml(reemplazos={'Version="4.0"': 'Version="3.3"'}), "solo se leen CFDI 4.0"),
            "egreso": (xml(reemplazos={'TipoDeComprobante="I"': 'TipoDeComprobante="E"'}), "de ingreso"),
            "sin timbre": (xml(reemplazos={"tfd:TimbreFiscalDigital": "tfd:OtroComplemento"}), "no está timbrado"),
            "uuid": (xml(reemplazos={UUID: "no-es-uuid"}), "UUID"),
            "monto": (xml(reemplazos={'Total="580.00"': 'Total="mucho"'}), "no es un número"),
            "monto enorme": (xml(reemplazos={'Total="580.00"': 'Total="1E+40"'}), "demasiado grande"),
        }
        for nombre, (contenido, texto) in casos.items():
            with self.subTest(nombre):
                with self.assertRaises(cfdi_recibido.CfdiInvalido) as error:
                    cfdi_recibido.leer(contenido)
                self.assertIn(texto, error.exception.messages[0])

    def test_moneda_extranjera_exige_tipo_de_cambio(self):
        """Consejo 2026-10-16, bloqueo 6: un CFDI en USD sin TipoCambio (o con 0) quedaba con tipo_cambio=1."""
        usd = {'Moneda="MXN"': 'Moneda="USD"'}
        for nombre, extra in {"sin": {}, "cero": {'Moneda="USD"': 'Moneda="USD" TipoCambio="0"'}}.items():
            with self.subTest(nombre):
                contenido = xml(reemplazos=usd)
                for viejo, nuevo in extra.items():
                    contenido = contenido.replace(viejo.encode(), nuevo.encode())
                with self.assertRaisesMessage(cfdi_recibido.CfdiInvalido, "no trae el tipo de cambio"):
                    cfdi_recibido.leer(contenido)
        con = cfdi_recibido.leer(xml(reemplazos={'Moneda="MXN"': 'Moneda="USD" TipoCambio="17.250000"'}))
        self.assertEqual((con.moneda, con.tipo_cambio), ("USD", D("17.250000")))
        self.assertEqual(cfdi_recibido.leer(xml()).tipo_cambio, D("1"))

    def test_total_que_no_suma_es_aviso(self):
        c = cfdi_recibido.leer(xml(reemplazos={'Total="580.00"': 'Total="585.00"'}))
        self.assertEqual(len(c.avisos), 1)


class FacturaXmlTest(Base):
    def subir(self, contenido=None, nombre="factura.xml"):
        return SimpleUploadedFile(nombre, contenido or xml(), content_type="text/xml")

    def test_alta_por_xml_prellena_y_adjunta(self):
        orden = self.recibida("10")
        f = servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=self.subir())
        self.assertEqual((f.proveedor, f.uuid, f.numero, f.total), (self.proveedor, UUID, "A-1024", D("580.00")))
        self.assertEqual((f.fecha, f.metodo_pago, f.forma_pago), (date(2026, 10, 1), "PPD", "99"))
        self.assertEqual(f.estado, EstadoFactura.POR_PAGAR)
        self.assertEqual(f.avisos, [])
        self.assertEqual(f.cfdi["emisor"]["rfc"], "PRV020202CD3")
        self.assertEqual(list(f.ordenes.all()), [orden])
        adjunto = Adjunto.objects.get(object_id=str(f.pk))
        self.assertEqual((adjunto.nombre, adjunto.mime), ("factura.xml", "text/plain"))

    def test_vencimiento_por_dias_de_credito_de_la_orden(self):
        orden = self.recibida("10", condicion="credito", dias_credito=30)
        f = servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=xml())
        self.assertEqual(f.vencimiento, date(2026, 10, 31))

    def test_uuid_repetido(self):
        servicios.registrar_factura(self.comprador, {}, xml=xml())
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, xml=xml())
        self.assertIn("ya está registrado", error.exception.message_dict["uuid"][0])
        self.assertEqual(FacturaProveedor.objects.count(), 1)

    def test_cancelar_libera_el_uuid_para_otra_factura(self):
        """Decisión factura-cancelada-uuid (2026-11-08): como en gastos, la cancelada no retiene su UUID; dos vivas sí chocan,
        también saltándose el servicio."""
        cancelada = servicios.cancelar_factura(servicios.registrar_factura(self.comprador, {}, xml=xml()), self.comprador,
                                               "La canceló el proveedor")  # fmt: skip
        nueva = servicios.registrar_factura(self.comprador, {}, xml=xml())
        self.assertEqual((nueva.uuid, nueva.estado), (cancelada.uuid, EstadoFactura.POR_PAGAR))
        copia = FacturaProveedor.objects.get(pk=nueva.pk)
        copia.pk = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            copia.save()

    def test_receptor_ajeno(self):
        ajeno = xml(reemplazos={'Rfc="EMP010101AB2"': 'Rfc="AJE040404GH5"'})
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, xml=ajeno)
        self.assertIn("no al RFC de la empresa", error.exception.message_dict["xml"][0])

    def test_emisor_distinto_del_proveedor_elegido(self):
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {"proveedor": self.otro_proveedor}, xml=xml())
        self.assertIn("OTR030303EF4", error.exception.message_dict["xml"][0])

    def test_emisor_sin_proveedor_dado_de_alta(self):
        otro = xml(reemplazos={'Rfc="PRV020202CD3"': 'Rfc="NUE050505JK6"'})
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, xml=otro)
        self.assertIn("NUE050505JK6", error.exception.message_dict["proveedor"][0])

    def test_rfc_generico_con_varios_proveedores_no_adivina(self):
        """Consejo 2026-10-16, bloqueo 8: el RFC es único en contactos salvo los genéricos; con dos proveedores XEXX se
        tomaba el primero sin avisar."""
        for nombre in ("Extranjero uno", "Extranjero dos"):
            Contacto.objects.create(nombre=nombre, rfc="XEXX010101000", es_proveedor=True, es_cliente=False)
        generico = xml(reemplazos={'Rfc="PRV020202CD3"': 'Rfc="XEXX010101000"'})
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, xml=generico)
        self.assertIn("más de un proveedor", error.exception.message_dict["proveedor"][0])
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_total_enorme_en_el_xml_es_error_y_no_500(self):
        """Revisión de corrección: Total="1E+40" pasaba el lector y _monto lo redondeaba antes del tope
        (InvalidOperation, 500)."""
        for total in ("1E+40", "1" + "0" * 30):
            with self.subTest(total=total), self.assertRaises(ValidationError) as error:
                servicios.registrar_factura(
                    self.comprador, {}, xml=xml(reemplazos={'Total="580.00"': f'Total="{total}"'})
                )
            self.assertIn("demasiado grande", " ".join(error.exception.messages))
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_tipo_de_cambio_que_no_cabe_es_error_y_no_500(self):
        """Consejo final 2026-10-16, bloqueo 9: un TipoCambio con más de 6 decimales o de 10^8 en adelante pasaba el
        lector y no cabía en FacturaProveedor.tipo_cambio (14, 6): InvalidOperation o DataError al guardar."""
        for tipo_cambio in ("100000000", "1E+20", "17.12345678"):
            contenido = xml(reemplazos={'Moneda="MXN"': f'Moneda="USD" TipoCambio="{tipo_cambio}"'})
            with self.subTest(tipo_cambio=tipo_cambio), self.assertRaises(ValidationError):
                servicios.registrar_factura(self.comprador, {}, xml=contenido)
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_total_que_no_cuadra_con_lo_recibido_avisa(self):
        orden = self.recibida("4")
        f = servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=xml())
        self.assertEqual(len(f.avisos), 1)
        self.assertIn("$348.00 de más", f.avisos[0])

    def test_tolerancia_configurable(self):
        orden = self.recibida("10")
        casi = xml(
            reemplazos={
                'Total="580.00"': 'Total="580.90"',
                'TotalImpuestosTrasladados="80.00"': 'TotalImpuestosTrasladados="80.90"',
            }
        )
        self.assertEqual(servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=casi).avisos, [])
        with self.settings(DJANGOM={**AJUSTES, "COMPRAS_TOLERANCIA": "0.50"}):
            otra = xml(
                reemplazos={
                    UUID: UUID.replace("6F1D", "7F1D"),
                    'Total="580.00"': 'Total="580.90"',
                    'TotalImpuestosTrasladados="80.00"': 'TotalImpuestosTrasladados="80.90"',
                }
            )
            orden2 = self.recibida("10")
            self.assertEqual(len(servicios.registrar_factura(self.comprador, {}, ordenes=[orden2], xml=otra).avisos), 1)

    def test_segunda_factura_de_la_misma_orden_compara_contra_lo_que_falta(self):
        orden = self.recibida("10")
        servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=xml())
        otra = xml(reemplazos={UUID: UUID.replace("6F1D", "8F1D")})
        f = servicios.registrar_factura(self.comprador, {}, ordenes=[orden], xml=otra)
        self.assertIn("$580.00 de más", f.avisos[0])

    def test_orden_de_otro_proveedor_o_en_borrador(self):
        borrador = self.orden()
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, ordenes=[borrador], xml=xml())
        self.assertIn("borrador", error.exception.message_dict["ordenes"][0])
        ajena = self.enviada(proveedor=self.otro_proveedor)
        with self.assertRaises(ValidationError):
            servicios.registrar_factura(self.comprador, {}, ordenes=[ajena], xml=xml())

    def test_xml_malicioso_no_deja_nada(self):
        with self.assertRaises(ValidationError):
            servicios.registrar_factura(self.comprador, {}, xml=xml("malicioso_xxe.xml"))
        self.assertFalse(FacturaProveedor.objects.exists())

    @override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": ["pdf"]})
    def test_sin_xml_en_las_extensiones_de_adjuntos_falla_con_motivo(self):
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, {}, xml=self.subir())
        self.assertIn("xml", error.exception.message_dict)
        self.assertFalse(FacturaProveedor.objects.exists())


class FacturaManualTest(Base):
    def datos(self, **cambios):
        datos = {"proveedor": self.proveedor, "folio": "B-9", "fecha": timezone.localdate(), "total": "1160.00",
                 "traslados": "160.00"}  # fmt: skip
        return {**datos, **cambios}

    def test_sin_xml_completa_el_subtotal(self):
        f = servicios.registrar_factura(self.comprador, self.datos())
        self.assertEqual((f.subtotal, f.total, f.uuid, f.rfc_emisor), (D("1000.00"), D("1160.00"), "", "PRV020202CD3"))
        self.assertEqual(f.vencimiento, f.fecha)

    def test_montos_que_no_suman(self):
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_factura(self.comprador, self.datos(subtotal="900.00"))
        self.assertIn("total", error.exception.message_dict)

    def test_monto_enorme_capturado(self):
        """Revisión de corrección: «1e30» en la captura manual llegaba a quantize antes del tope (500)."""
        for total in ("1e30", "1" + "0" * 30, "1e40"):
            with self.subTest(total=total), self.assertRaises(ValidationError) as error:
                servicios.registrar_factura(self.comprador, self.datos(total=total))
            self.assertIn("demasiado grande", error.exception.message_dict["total"][0])

    def test_tipo_de_cambio_capturado_que_no_cabe(self):
        """Consejo final 2026-10-16, bloqueo 9, en la captura sin XML: «abc» tiraba InvalidOperation (500)."""
        for tipo_cambio in ("17.12345678", "100000000", "abc"):
            with self.subTest(tipo_cambio=tipo_cambio), self.assertRaises(ValidationError) as error:
                servicios.registrar_factura(self.comprador, self.datos(moneda="USD", tipo_cambio=tipo_cambio))
            self.assertIn("tipo_cambio", error.exception.message_dict)
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_validaciones(self):
        casos = {
            "proveedor": {"proveedor": self.cliente},
            "fecha": {"fecha": timezone.localdate() + timedelta(days=1)},
            "uuid": {"uuid": "123"},
            "total": {"total": "0", "traslados": "0"},
            "vencimiento": {"vencimiento": timezone.localdate() - timedelta(days=1)},
        }
        for campo, cambios in casos.items():
            with self.subTest(campo), self.assertRaises(ValidationError) as error:
                servicios.registrar_factura(self.comprador, self.datos(**cambios))
            self.assertIn(campo, error.exception.message_dict)


class PagoTest(Base):
    def factura(self, total="1160.00"):
        datos = {"proveedor": self.proveedor, "folio": "C-1", "fecha": timezone.localdate(), "total": total}
        return servicios.registrar_factura(self.comprador, datos)

    def test_pago_parcial_y_total_con_saldo_desde_pagos(self):
        f = self.factura()
        filas = servicios.pagar_factura(f, self.tesorero, "400.00", forma_pago="03")
        f.refresh_from_db()
        self.assertEqual(len(filas), 1)
        self.assertEqual((filas[0].direccion, filas[0].documento, filas[0].monto), (Direccion.PAGO, f, D("400.00")))
        self.assertEqual((f.estado, pagos.saldo_de(f)), (EstadoFactura.PAGADA_PARCIAL, D("760.00")))
        servicios.pagar_factura(f, self.tesorero, "760.00")
        f.refresh_from_db()
        self.assertEqual((f.estado, pagos.saldo_de(f)), (EstadoFactura.PAGADA, D("0.00")))
        self.assertEqual(Pago.objects.filter(direccion=Direccion.PAGO).count(), 2)

    def test_no_paga_de_mas(self):
        f = self.factura()
        with self.assertRaises(ValidationError):
            servicios.pagar_factura(f, self.tesorero, "1160.01")
        self.assertFalse(Pago.objects.exists())

    def test_reverso_desde_pagos_regresa_el_estado(self):
        f = self.factura()
        fila = servicios.pagar_factura(f, self.tesorero, "1160.00")[0]
        f.refresh_from_db()
        self.assertEqual(f.estado, EstadoFactura.PAGADA)
        pagos.revertir(fila, "Cheque devuelto", self.tesorero)
        f.refresh_from_db()
        self.assertEqual((f.estado, pagos.saldo_de(f)), (EstadoFactura.POR_PAGAR, D("1160.00")))

    def test_cancelar_solo_sin_pagos(self):
        f = self.factura()
        fila = servicios.pagar_factura(f, self.tesorero, "100.00")[0]
        with self.assertRaises(ValidationError):
            servicios.cancelar_factura(f, self.comprador, "La canceló el proveedor")
        pagos.revertir(fila, "Error", self.tesorero)
        f = servicios.cancelar_factura(f, self.comprador, "La canceló el proveedor")
        self.assertEqual(f.estado, EstadoFactura.CANCELADA)
        self.assertEqual(pagos.saldo_de(f), D("0"))
        with self.assertRaises(ValidationError):
            servicios.pagar_factura(f, self.tesorero, "10")

    def test_pagar_con_la_factura_vieja_en_memoria_tras_cancelarla(self):
        """Consejo 2026-10-16, bloqueo 7 (descartado): aunque pagar_factura lea el estado sin candado, pagos vuelve a
        leer la factura con select_for_update y una cancelada no tiene saldo."""
        f = self.factura()
        servicios.cancelar_factura(FacturaProveedor.objects.get(pk=f.pk), self.comprador, "La canceló el proveedor")
        with self.assertRaisesMessage(ValidationError, "no tiene saldo"):
            servicios.pagar_factura(f, self.tesorero, "10")
        self.assertFalse(Pago.objects.exists())

    def test_antiguedad_de_cuentas_por_pagar(self):
        f = self.factura()
        FacturaProveedor.objects.filter(pk=f.pk).update(
            fecha=timezone.localdate() - timedelta(days=50), vencimiento=timezone.localdate() - timedelta(days=20)
        )
        a = pagos.antiguedad(timezone.localdate(), Direccion.PAGO)
        self.assertEqual(a.total, D("1160.00"))
        self.assertEqual(a.totales["1_30"], D("1160.00"))
        self.assertEqual(a.filas[0].contacto, self.proveedor)

    def test_saldo_del_proveedor(self):
        self.factura()
        saldo = pagos.saldo_de_contacto(self.proveedor, Direccion.PAGO)
        self.assertEqual(saldo.por_cobrar, D("1160.00"))


class BusquedaNormalizadaTest(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: el listado de facturas y la bandeja de pagos recalculaban serie, folio, UUID y los
    datos del proveedor sin acentos en cada fila. Ahora buscan en FacturaProveedor.busqueda y
    «proveedor__busqueda_fiscal» (consejo 2026-10-31: «proveedor__busqueda» traía también el correo)."""

    def test_mismos_resultados_y_sin_calculo_por_fila(self):
        from djangom.compras.facturas import fuente
        from djangom.compras.vistas_facturas import CAMPOS_BUSQUEDA, filtrar_facturas

        hoy = timezone.localdate()
        comun = {"fecha": hoy, "vencimiento": hoy + timedelta(days=30), "total": D("116")}
        una = FacturaProveedor.objects.create(
            proveedor=self.proveedor, serie="A", folio="77", uuid="0A1B2C3D-0000-4000-8000-000000000001", **comun
        )
        otra = FacturaProveedor.objects.create(proveedor=self.otro_proveedor, serie="B", folio="78", **comun)
        antes = ["serie", "folio", "uuid", "proveedor__nombre", "proveedor__nombre_comercial", "proveedor__rfc"]
        consultas = ["0a1b2c3d", "a 77", "78 otra", "77 otra", "PROVEEDORA", "otr030303ef4", "zzz"]
        self.assertMismosResultados(FacturaProveedor.objects.all(), antes, CAMPOS_BUSQUEDA, consultas)
        self.assertMismosResultados(FacturaProveedor.objects.all(), antes, list(fuente().busqueda), consultas)
        self.assertEqual(list(filtrar_facturas(self.gerente, {"q": "78 OTRA", "estado": "todas"})[0]), [otra])
        self.assertEqual(list(filtrar_facturas(self.gerente, {"q": "0A1B2C3D", "estado": "todas"})[0]), [una])
        self.assertSinCalculoPorFila(filtrar_facturas(self.gerente, {"q": "otra", "estado": "todas"})[0])

    def test_la_fuente_de_pagos_no_busca_correo_ni_razon_social_del_proveedor(self):
        """Consejo 2026-10-31: la fuente de pagos de las facturas de proveedor buscaba en «proveedor__busqueda», que
        trae correo y razón social; la bandeja dejaba adivinarlos. Ahora «proveedor__busqueda_fiscal»."""
        from djangom.compras.facturas import fuente
        from djangom.texto import buscar

        hoy = timezone.localdate()
        una = FacturaProveedor.objects.create(
            proveedor=self.proveedor, serie="A", folio="77", fecha=hoy, vencimiento=hoy, total=D("116")
        )
        proveedor = Contacto.objects.get(pk=self.proveedor.pk)
        proveedor.razon_social = "Razonada Oculta SA"
        proveedor.save()
        campos = list(fuente().busqueda)
        for q, esperado in (("ventas@proveedora", []), ("Razonada Oculta", []), (proveedor.rfc.lower(), [una])):
            self.assertEqual(list(buscar(FacturaProveedor.objects.all(), q, campos)), esperado, q)
