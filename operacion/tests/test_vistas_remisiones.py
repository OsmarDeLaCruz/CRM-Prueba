"""Pantallas de equipos (actas) y remisiones: permisos por rol, empresa activa, acciones y comando de vencimientos."""

import base64
from datetime import timedelta
from decimal import Decimal as D
from io import BytesIO, StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from djangom.inventario import servicios as inventario

from almacen.models import Apartado, EstadoApartado
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion import servicios_equipos as se
from operacion.models import Equipo, EstadoRemision, Remision

# PNG de 1×1 válido.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()
HOY = timezone.localdate()


def _empresa(client, razon):
    sesion = client.session
    sesion[SESION_EMPRESA] = razon.pk
    sesion.save()


class Datos(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.diafragma = fabrica.producto("00-7001-01", precio="1500", costo="900", existencia=3)
        fabrica.existencia(self.diafragma, self.cdm, 3, "900")
        self.direccion = self.usuario("direccion", "dir@prueba.mx")

    def remision(self, tipo="venta", cantidad=1, razon=None, **extra):
        datos = {"cliente": self.cliente, "tipo": tipo, **extra}
        if tipo in ("prestamo", "prueba"):
            datos.setdefault("fecha_limite_devolucion", HOY + timedelta(days=15))
        return s.guardar_remision(None, self.direccion, razon_social=razon or self.coe, datos=datos,
                                  partidas=[{"producto": self.diafragma, "cantidad": cantidad,
                                             "precio_unitario": "1500"}])  # fmt: skip

    def acta(self, **datos):
        return se.crear_acta(self.direccion, razon_social=self.coe,
                             datos={"cliente": self.cliente, "marca": "Goulds", **datos}, series=[{"bomba": "SB-778"}])


def _post_remision(cliente_pk, razon_pk, filas, **cabecera):
    datos = {"razon_social": razon_pk, "cliente": cliente_pk, "fecha": HOY.isoformat(), "tipo": "venta",
             "moneda": "MXN", "tipo_cambio": "1", "mostrar_precios": "on", "aplica_iva": "on",
             "partidas-TOTAL_FORMS": str(len(filas)), "partidas-INITIAL_FORMS": "0",
             "partidas-MIN_NUM_FORMS": "1", "partidas-MAX_NUM_FORMS": "1000", **cabecera}  # fmt: skip
    for i, fila in enumerate(filas):
        for k, v in fila.items():
            datos[f"partidas-{i}-{k}"] = v
    return datos


class PermisosRemisiones(Datos):
    def test_portal_y_taller_no_entran(self):
        rem = self.remision()
        for rol in ("cliente_portal", "taller", "compras"):
            self.client.force_login(self.usuario(rol))
            self.assertIn(self.client.get(reverse("operacion:remisiones")).status_code, (403, 404))
            self.assertIn(self.client.get(reverse("operacion:remision_detalle", args=[rem.pk])).status_code, (403, 404))

    def test_ventas_ve_y_crea_pero_no_factura_ni_cancela(self):
        vendedor = self.usuario("ventas")
        rem = self.remision(vendedor=vendedor)
        self.client.force_login(vendedor)
        detalle = self.client.get(reverse("operacion:remision_detalle", args=[rem.pk]))
        self.assertEqual(detalle.status_code, 200)
        self.assertNotContains(detalle, reverse("operacion:remision_facturar", args=[rem.pk]))
        self.assertEqual(self.client.get(reverse("operacion:remision_nueva")).status_code, 200)
        r = self.client.post(reverse("operacion:remision_facturar", args=[rem.pk]), {"factura": "F-1"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.post(reverse("operacion:remision_cancelar", args=[rem.pk]),
                                          {"motivo": "x"}).status_code, 404)  # fmt: skip
        self.assertEqual(self.client.get(reverse("operacion:remision_editar", args=[rem.pk])).status_code, 404)

    def test_almacen_confirma_salida(self):
        rem = self.remision()
        self.client.force_login(self.usuario("almacen"))
        self.client.post(reverse("operacion:remision_salida", args=[rem.pk]))
        rem.refresh_from_db()
        self.assertIsNotNone(rem.salida_confirmada_en)
        self.assertEqual(inventario.existencia(self.diafragma, fabrica.almacen()), 2)


class ListadoRemisiones(Datos):
    def test_empresa_activa_filtros_y_pendientes(self):
        a, b = self.remision(), self.remision(razon=self.cdm)
        prestamo = self.remision("prestamo", fecha_limite_devolucion=HOY + timedelta(days=1))
        self.client.force_login(self.direccion)
        url = reverse("operacion:remisiones")
        r = self.client.get(url)
        for rem in (a, b, prestamo):
            self.assertContains(r, reverse("operacion:remision_detalle", args=[rem.pk]))
        self.assertContains(r, "Pendientes de facturar")
        self.assertContains(r, 'data-urgencia="pronto"')
        _empresa(self.client, self.cdm)
        r = self.client.get(url)
        self.assertNotContains(r, a.folio)
        self.assertContains(r, b.folio)
        self.assertContains(self.client.get(url, {"tipo": "prestamo"}), "Sin resultados")
        mes = self.client.get(url, {"periodo": "mes", "mes": HOY.month, "anio": HOY.year - 1})
        self.assertContains(mes, "Sin resultados")

    def test_exportar(self):
        self.remision()
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("operacion:remisiones_exportar"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])


class AltaRemision(Datos):
    def test_manual_y_sin_disponible_muestra_error_por_partida(self):
        self.client.force_login(self.direccion)
        url = reverse("operacion:remision_nueva")
        r = self.client.post(url, _post_remision(self.cliente.pk, self.coe.pk, [
            {"codigo": "00-7001-01", "cantidad": "5", "precio_unitario": "1500"}]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Sin disponible suficiente: hay 3")
        self.assertFalse(Remision.objects.exists())
        r = self.client.post(url, _post_remision(self.cliente.pk, self.coe.pk, [
            {"codigo": "00-7001-01", "cantidad": "2", "precio_unitario": "1500"},
            {"codigo": "", "descripcion": "Flete a planta", "cantidad": "1", "precio_unitario": "500"},
            {"codigo": "", "descripcion": "", "cantidad": ""}]))
        rem = Remision.objects.get()
        self.assertRedirects(r, reverse("operacion:remision_detalle", args=[rem.pk]))
        self.assertEqual((rem.partidas.count(), rem.subtotal), (2, D("3500.00")))
        self.assertTrue(rem.folio.startswith("COE-REM-"))
        self.assertEqual(Apartado.objects.get(remision=rem).cantidad, 2)

    def test_prestamo_sin_limite_toma_15_dias(self):
        self.client.force_login(self.direccion)
        self.client.post(reverse("operacion:remision_nueva"), _post_remision(
            self.cliente.pk, self.coe.pk, [{"codigo": "00-7001-01", "cantidad": "1"}], tipo="prestamo"))
        self.assertEqual(Remision.objects.get().fecha_limite_devolucion, HOY + timedelta(days=15))

    def test_desde_ot_precarga_partida_por_equipo(self):
        ot = s.crear_ot(self.direccion, razon_social=self.cdm, datos={"cliente": self.cliente, "descripcion": "x"},
                        equipos=[{"bomba": "Goulds 3196", "motor": "WEG 10 HP", "cantidad": 2}])  # fmt: skip
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("operacion:remision_nueva"), {"ot": ot.pk})
        self.assertContains(r, "Bomba Goulds 3196\nMotor WEG 10 HP")
        self.assertContains(r, f"OT {ot.folio}")

    def test_corregir(self):
        rem = self.remision(cantidad=1)
        self.client.force_login(self.direccion)
        url = reverse("operacion:remision_editar", args=[rem.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        datos = _post_remision(self.cliente.pk, self.coe.pk, [{"codigo": "00-7001-01", "cantidad": "3",
                                                               "precio_unitario": "1500"}])  # fmt: skip
        self.assertRedirects(self.client.post(url, datos), reverse("operacion:remision_detalle", args=[rem.pk]))
        self.assertEqual(Apartado.objects.get(remision=rem, estado=EstadoApartado.ACTIVO).cantidad, 3)


class AccionesRemision(Datos):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.direccion)

    def test_el_detalle_abre_aunque_la_remision_no_tenga_vendedor(self):
        """Una remisión importada, o la de un vendedor que ya no existe, no trae vendedor: la pantalla muestra «—»."""
        venta = self.remision()
        Remision.objects.filter(pk=venta.pk).update(vendedor=None)
        r = self.client.get(reverse("operacion:remision_detalle", args=[venta.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "<dt>Vendedor</dt><dd>—</dd>", html=False)
        self.assertEqual(self.client.get(reverse("operacion:remision_pdf", args=[venta.pk])).status_code, 200)

    def test_facturar_cancelar_devolver_y_firma(self):
        venta = self.remision()
        self.client.post(reverse("operacion:remision_facturar", args=[venta.pk]), {"factura": "F-100"})
        venta.refresh_from_db()
        self.assertEqual((venta.estado, venta.factura), (EstadoRemision.FACTURADA, "F-100"))
        otra = self.remision()
        self.client.post(reverse("operacion:remision_cancelar", args=[otra.pk]), {"motivo": ""})
        otra.refresh_from_db()
        self.assertEqual(otra.estado, EstadoRemision.ABIERTA)
        self.client.post(reverse("operacion:remision_cancelar", args=[otra.pk]), {"motivo": "Error de captura"})
        otra.refresh_from_db()
        self.assertEqual(otra.estado, EstadoRemision.CANCELADA)
        prestamo = self.remision("prestamo", cantidad=2)
        s.confirmar_salida(prestamo, self.direccion)
        partida = prestamo.partidas.get()
        self.client.post(reverse("operacion:remision_devolver", args=[prestamo.pk]), {f"devuelve_{partida.pk}": "1"})
        partida.refresh_from_db()
        self.assertEqual(partida.cantidad_devuelta, 1)
        self.client.post(reverse("operacion:remision_recibido", args=[prestamo.pk]),
                         {"recibido_por": "Juan Pérez", "firma": PNG_URL})  # fmt: skip
        prestamo.refresh_from_db()
        self.assertEqual(prestamo.recibido_por, "Juan Pérez")
        self.assertTrue(prestamo.firma)
        detalle = self.client.get(reverse("operacion:remision_detalle", args=[prestamo.pk]))
        self.assertContains(detalle, "devoluciones registradas por 1 pieza")

    def test_pdf_con_pagare_solo_en_prestamo(self):
        venta, prestamo = self.remision(), self.remision("prestamo")
        html = self.client.get(reverse("operacion:remision_pdf", args=[venta.pk]), {"html": 1}).content.decode()
        self.assertIn(venta.folio, html)
        self.assertIn(self.coe.nombre, html)
        self.assertNotIn("pagaré(mos)", html)
        # Las clases dm-documento-* solo tienen estilo en pantalla: en el PDF los totales salían apilados a la izquierda.
        self.assertIn('class="dm-doc-totales"', html)
        self.assertNotIn("dm-documento-total", html)
        html = self.client.get(reverse("operacion:remision_pdf", args=[prestamo.pk]), {"html": 1}).content.decode()
        self.assertIn("pagaré(mos)", html)


class Equipos(Datos):
    def test_permisos(self):
        acta = self.acta()
        for rol, codigo in (("cliente_portal", (403, 404)), ("almacen", (200,)), ("taller", (200,))):
            self.client.force_login(self.usuario(rol))
            self.assertIn(self.client.get(reverse("operacion:equipo_detalle", args=[acta.pk])).status_code, codigo)
        self.client.force_login(self.usuario("compras"))
        self.assertEqual(self.client.get(reverse("operacion:equipo_nuevo")).status_code, 404)
        r = self.client.post(reverse("operacion:equipo_servicio", args=[acta.pk]), {"descripcion": "x"})
        self.assertIn(r.status_code, (403, 404))

    def test_listado_serie_y_empresa(self):
        a = self.acta()
        b = se.crear_acta(self.direccion, razon_social=self.cdm, datos={}, series=[{"motor": "MOT-1"}])
        self.client.force_login(self.usuario("ventas"))
        url = reverse("operacion:equipos")
        r = self.client.get(url, {"serie": "778"})
        self.assertContains(r, reverse("operacion:equipo_detalle", args=[a.pk]))
        self.assertContains(r, "Cotizar refacción idéntica")
        _empresa(self.client, self.cdm)
        r = self.client.get(url)
        self.assertNotContains(r, a.folio)
        self.assertContains(r, b.folio)

    def test_alta_edicion_firmas_y_entrega(self):
        self.client.force_login(self.usuario("taller"))
        _empresa(self.client, self.coe)
        r = self.client.post(reverse("operacion:equipo_nuevo"), {
            "cliente": self.cliente.pk, "fecha": HOY.isoformat(), "cantidad_equipos": "1", "marca": "Goulds",
            "contenido_solidos": "no_declarado", "caracteristicas_especiales": ["abrasivo"]})
        acta = Equipo.objects.get()
        self.assertRedirects(r, reverse("operacion:equipo_detalle", args=[acta.pk]))
        self.assertTrue(acta.folio.startswith("COE-EQ-"))
        self.assertEqual(acta.caracteristicas_especiales, ["abrasivo"])
        datos = {"cliente": self.cliente.pk, "fecha": HOY.isoformat(), "cantidad_equipos": "1", "marca": "Goulds",
                 "contenido_solidos": "no_declarado", **{c: "on" for c, _ in se.BANDERAS_VALIDACION}}
        self.client.post(reverse("operacion:equipo_detalle", args=[acta.pk]), datos)
        for lado in se.LADOS:
            self.client.post(reverse("operacion:equipo_firma", args=[acta.pk, lado]),
                             {f"{lado}-nombre": "Ana", f"{lado}-cargo": "Jefa", f"{lado}-firma": PNG_URL})
        self.client.post(reverse("operacion:equipo_servicio", args=[acta.pk]),
                         {"fecha": HOY.isoformat(), "tipo": "revision", "descripcion": "Cambio de sello"})
        self.assertEqual(acta.servicios.count(), 1)
        self.client.post(reverse("operacion:equipo_estado", args=[acta.pk]), {"destino": "entregado"})
        acta.refresh_from_db()
        self.assertEqual(acta.estado, "entregado")
        self.client.post(reverse("operacion:equipo_detalle", args=[acta.pk]), {**datos, "marca": "Otra"})
        acta.refresh_from_db()
        self.assertEqual(acta.marca, "Goulds")
        self.client.post(reverse("operacion:equipo_revision", args=[acta.pk]), {"motivo": "Serie mal capturada"})
        acta.refresh_from_db()
        self.assertEqual((acta.estado, acta.rev, bool(acta.firma_cliente)), ("borrador", 2, False))

    def test_archivos_pdf_y_cotizar(self):
        acta = self.acta()
        self.client.force_login(self.direccion)
        tipo = se.tipos_archivo_equipo().first()
        r = self.client.post(reverse("operacion:equipo_archivo", args=[acta.pk]),
                             {"tipo": tipo.pk, "archivo": SimpleUploadedFile("placa.png", PNG, "image/png")})
        self.assertEqual(r.status_code, 302)
        detalle = self.client.get(reverse("operacion:equipo_detalle", args=[acta.pk]))
        self.assertContains(detalle, "placa.png")
        html = self.client.get(reverse("operacion:equipo_pdf", args=[acta.pk]), {"html": 1}).content.decode()
        self.assertIn("Ficha técnica de entrega y operación", html)
        self.assertIn(self.coe.nombre, html)
        self.assertIn("Anexo fotográfico", html)


class Comando(Datos):
    def test_marcar_vencimientos(self):
        rem = self.remision("prestamo", fecha_limite_devolucion=HOY + timedelta(days=1))
        Remision.objects.filter(pk=rem.pk).update(fecha_limite_devolucion=HOY - timedelta(days=1))
        Apartado.objects.filter(remision=rem).update(fecha_limite=HOY - timedelta(days=1))
        salida = StringIO()
        call_command("marcar_vencimientos", stdout=salida)
        rem.refresh_from_db()
        self.assertEqual(rem.estado, EstadoRemision.VENCIDA)
        self.assertIn("Remisiones vencidas: 1", salida.getvalue())


class VistasYSeleccion(Datos):
    """Pestañas de djangom.vistas y «Exportar las elegidas» en actas y remisiones."""

    def test_contar_coincide_con_las_listas(self):
        from django.http import QueryDict
        from djangom.vistas import lista_de

        self.remision(), self.remision(razon=self.cdm), self.remision("prestamo")
        self.acta(), se.crear_acta(self.direccion, razon_social=self.cdm, datos={}, series=[{"motor": "MOT-1"}])
        self.client.force_login(self.direccion)
        _empresa(self.client, self.coe)
        casos = {"operacion:remisiones": ("", "estado=abierta", "estado=pendiente_facturar", "tipo=prestamo"),
                 "operacion:equipos": ("", "estado=borrador", "estado=entregado")}  # fmt: skip
        for ruta, consultas in casos.items():
            for consulta in consultas:
                r = self.client.get(reverse(ruta) + "?" + consulta)
                numero = lista_de(ruta).contar(r.wsgi_request, QueryDict(consulta))
                self.assertEqual(numero, r.context["pagina"].paginator.count, (ruta, consulta))
        self.assertContains(r, "Quitar filtro Estado")

    def test_exportar_elegidas_respeta_la_empresa(self):
        from openpyxl import load_workbook

        propia, otra, fuera = self.remision(), self.remision(), self.remision(razon=self.cdm)
        self.client.force_login(self.direccion)
        _empresa(self.client, self.coe)
        self.assertContains(self.client.get(reverse("operacion:remisiones")), "Exportar las elegidas")
        r = self.client.post(reverse("operacion:remisiones_exportar"), {"ids": [propia.pk, fuera.pk, "x"]})
        self.assertEqual(r.status_code, 200)
        texto = " ".join(str(c.value) for fila in load_workbook(BytesIO(r.content)).active.iter_rows() for c in fila)
        self.assertIn(propia.folio, texto)
        self.assertNotIn(otra.folio, texto)
        self.assertNotIn(fuera.folio, texto)


class EstiloPdf(SimpleTestCase):
    def test_los_campos_largos_del_acta_usan_columnas_que_weasyprint_resuelve(self):
        css = render_to_string("operacion/_pdf_estilo.html", {"pie": "x"})
        self.assertIn("grid-column: 1 / 4", css)
        self.assertNotIn("grid-column: 1 / -1", css)
