"""Pantallas de compras: permisos por rol, empresa activa y camino feliz de solicitudes, órdenes, recepción y PDF."""

from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone
from djangom.compras.models import OrdenCompra
from djangom.inventario import servicios as inventario

from abasto import servicios as s
from abasto.models import Autorizador, EstadoSolicitud, FichaOrdenCompra, FichaRecepcion, SolicitudCompra
from almacen.servicios import fijar_minimo
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Compras(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.jefe = self.usuario("direccion", "jefe@prueba.mx")
        Autorizador.objects.create(usuario=self.jefe, monto_maximo=D("100000"))
        self.proveedor = fabrica.proveedor()
        self.motor = fabrica.producto("00-5010-20", costo="3000")
        fabrica.almacen()
        self.sol = s.crear_solicitud(self.compras, razon_social=self.coe,
                                     partidas=[{"producto": self.motor, "cantidad": 2}])  # fmt: skip
        self.sol_cdm = s.crear_solicitud(self.compras, razon_social=self.cdm,
                                         partidas=[{"descripcion": "Sello mecánico", "cantidad": 1}])  # fmt: skip
        self.client.force_login(self.compras)

    def autorizar(self, solicitud):
        return s.cambiar_estado_solicitud(solicitud, self.jefe, EstadoSolicitud.AUTORIZADA)

    def orden(self):
        self.sol = self.autorizar(self.sol)
        return s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor,
                                      solicitudes=[self.sol])  # fmt: skip

    def test_permisos_por_rol(self):
        # Almacén ya no ve Compras (pedido de COEBSA, 2026-11-06).
        for rol, codigo in (("ventas", 200), ("almacen", 403), ("taller", 403), ("cliente_portal", 403)):
            self.client.force_login(self.usuario(rol))
            self.assertEqual(self.client.get(reverse("compras:solicitudes")).status_code, codigo, rol)
            self.assertEqual(self.client.get(reverse("compras:ordenes")).status_code, codigo, rol)
        self.client.force_login(self.usuario("ventas", "v2@prueba.mx"))
        self.assertEqual(self.client.get(reverse("compras:orden_nueva")).status_code, 403)
        self.assertEqual(self.client.get(reverse("compras:generar_oc")).status_code, 403)
        self.assertEqual(self.client.get(reverse("compras:solicitud_nueva")).status_code, 200)
        url = reverse("compras:solicitud_estado", args=[self.sol.pk])
        self.client.post(url, {"destino": "autorizada"})
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.estado, EstadoSolicitud.PENDIENTE)

    def test_listados_por_empresa_activa(self):
        self.orden()
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        respuesta = self.client.get(reverse("compras:solicitudes"))
        self.assertContains(respuesta, self.sol_cdm.folio)
        self.assertNotContains(respuesta, self.sol.folio)
        self.assertNotContains(self.client.get(reverse("compras:ordenes")), self.proveedor.nombre + "</td>")

    def test_solicitud_acciones(self):
        detalle = reverse("compras:solicitud_detalle", args=[self.sol.pk])
        self.assertContains(self.client.get(detalle), "Autorizar")
        self.client.post(reverse("compras:solicitud_urgente", args=[self.sol.pk]), {"urgente": "1"})
        self.client.post(reverse("compras:solicitud_estado", args=[self.sol.pk]), {"destino": "autorizada"})
        self.sol.refresh_from_db()
        self.assertEqual((self.sol.estado, self.sol.urgencia), ("autorizada", "urgente"))
        url = reverse("compras:solicitud_estado", args=[self.sol_cdm.pk])
        self.client.post(url, {"destino": "rechazada", "motivo": ""})
        self.sol_cdm.refresh_from_db()
        self.assertEqual(self.sol_cdm.estado, "pendiente")
        self.client.post(url, {"destino": "rechazada", "motivo": "Ya hay"})
        self.sol_cdm.refresh_from_db()
        self.assertEqual((self.sol_cdm.estado, self.sol_cdm.motivo_rechazo), ("rechazada", "Ya hay"))

    def test_alta_manual_y_minimos(self):
        datos = {"razon_social": self.coe.pk, "urgencia": "normal", "codigo_0": "00-5010-20", "cantidad_0": "3",
                 "descripcion_1": "Empaque especial", "cantidad_1": "1"}  # fmt: skip
        respuesta = self.client.post(reverse("compras:solicitud_nueva"), datos)
        nueva = SolicitudCompra.objects.latest("pk")
        self.assertRedirects(respuesta, reverse("compras:solicitud_detalle", args=[nueva.pk]))
        self.assertEqual(nueva.partidas.count(), 2)
        bajo = fabrica.producto("BAJO-1")
        fijar_minimo(bajo, D("5"), self.compras)
        self.client.post(reverse("compras:solicitar_minimos"))
        minimos = SolicitudCompra.objects.latest("pk")
        self.assertEqual(minimos.origen, "inventario_minimo")
        self.assertEqual(minimos.partidas.get().cantidad, D("5"))

    def test_generar_por_proveedor(self):
        otro = fabrica.proveedor("Bombas del Norte")
        SolicitudCompra.objects.filter(pk=self.sol_cdm.pk).update(proveedor_sugerido=otro)
        self.autorizar(self.sol)
        self.autorizar(self.sol_cdm)
        respuesta = self.client.post(reverse("compras:generar_oc"), {"solicitudes": [self.sol.pk]})
        self.assertEqual(respuesta.status_code, 422)
        respuesta = self.client.post(
            reverse("compras:generar_oc"),
            {"solicitudes": [self.sol.pk, self.sol_cdm.pk], "proveedor": self.proveedor.pk},
        )
        self.assertRedirects(respuesta, reverse("compras:ordenes"))
        self.assertEqual(FichaOrdenCompra.objects.count(), 2)

    def test_orden_nueva_y_edicion_borra_firmas(self):
        datos = {"razon_social": self.coe.pk, "proveedor": self.proveedor.pk, "fecha": "2026-10-20",
                 "condicion": "contado", "moneda": "MXN", "tipo_cambio": "1", "partidas-TOTAL_FORMS": "1",
                 "partidas-INITIAL_FORMS": "0", "partidas-0-buscar": "00-5010-20", "partidas-0-cantidad": "2",
                 "partidas-0-precio_unitario": "100", "partidas-0-ORDER": "1", "tiempo_entrega": "2 semanas"}  # fmt: skip
        respuesta = self.client.post(reverse("compras:orden_nueva"), datos)
        orden = OrdenCompra.objects.get()
        self.assertRedirects(respuesta, reverse("compras:orden_detalle", args=[orden.pk]))
        self.assertEqual(orden.coebsa.tiempo_entrega, "2 semanas")
        self.assertEqual(orden.total, D("232.00"))
        s.autorizar_oc(orden, self.compras)
        partida = orden.partidas.get()
        datos.update({"partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk, "partidas-0-cantidad": "3"})
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), datos)
        orden.coebsa.refresh_from_db()
        self.assertIsNone(orden.coebsa.primera_firma_id)
        self.assertEqual(orden.coebsa.razon_social, self.coe)

    def test_firma_envio_recepcion_y_pdf(self):
        orden = self.orden()
        detalle = reverse("compras:orden_detalle", args=[orden.pk])
        self.client.post(reverse("compras:orden_autorizar", args=[orden.pk]))
        self.assertContains(self.client.get(detalle), "falta la firma de un autorizador")
        self.client.force_login(self.jefe)
        self.client.post(reverse("compras:orden_autorizar", args=[orden.pk]))
        self.client.force_login(self.compras)
        self.client.post(reverse("compras:orden_enviar", args=[orden.pk]))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, "enviada")
        partida = orden.partidas.get()
        datos = {"fecha": timezone.localdate().isoformat(), f"cantidad_{partida.pk}": "2", "factura": "A-1",
                 "folio_guia": "G-9", "medio": "entrega_directa"}  # fmt: skip
        respuesta = self.client.post(reverse("compras:orden_recibir", args=[orden.pk]), datos)
        self.assertRedirects(respuesta, detalle + "#recepciones", fetch_redirect_response=False)
        self.assertEqual(inventario.existencia(self.motor), 2)
        self.assertEqual(FichaRecepcion.objects.get().folio_guia, "G-9")
        self.assertContains(self.client.get(detalle), "G-9")
        html = self.client.get(reverse("compras:orden_pdf", args=[orden.pk]), {"html": 1})
        self.assertContains(html, orden.folio)
        self.assertContains(html, "Segunda firma")

    def test_cancelar_con_motivo(self):
        orden = self.orden()
        url = reverse("compras:orden_cancelar", args=[orden.pk])
        self.client.post(url, {"motivo": "Ya no se necesita"})
        orden.refresh_from_db()
        self.assertEqual(orden.estado, "cancelada")
        self.sol.refresh_from_db()
        self.assertEqual(self.sol.estado, "autorizada")

    def test_exportar_y_filtros(self):
        self.orden()
        respuesta = self.client.get(reverse("compras:ordenes_exportar"), {"estado": "borrador"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            self.client.get(reverse("compras:ordenes"), {"periodo": "mes", "mes": "1", "anio": "2026"}).status_code, 200
        )

    def test_autorizadores_desde_configuracion(self):
        self.client.force_login(self.jefe)
        self.assertContains(self.client.get(reverse("configuracion:inicio")), reverse("compras:autorizadores"))
        respuesta = self.client.post(
            reverse("compras:autorizador_nuevo"), {"usuario": self.compras.pk, "monto_maximo": "5000", "activo": "on"}
        )
        self.assertRedirects(respuesta, reverse("compras:autorizadores"))
        self.assertEqual(Autorizador.objects.get(usuario=self.compras).monto_maximo, D("5000"))
        self.client.force_login(self.compras)
        self.assertEqual(self.client.get(reverse("compras:autorizadores")).status_code, 403)


class VistasYSeleccion(Compras):
    """Pestañas de djangom.vistas (número = lista) y «Exportar las elegidas» de órdenes (solo dentro del alcance)."""

    def test_contar_coincide_con_las_listas(self):
        from django.http import QueryDict
        from djangom.vistas import lista_de

        self.orden()
        self.client.force_login(self.jefe)
        casos = {"compras:ordenes": ("", "estado=borrador", "estado=enviada", f"proveedor={self.proveedor.pk}"),
                 "compras:solicitudes": ("", "estado=pendiente", "urgencia=urgente", "q=Sello")}  # fmt: skip
        for empresa in (None, self.cdm):
            if empresa:
                sesion = self.client.session
                sesion[SESION_EMPRESA] = empresa.pk
                sesion.save()
            for ruta, consultas in casos.items():
                for consulta in consultas:
                    r = self.client.get(reverse(ruta) + "?" + consulta)
                    numero = lista_de(ruta).contar(r.wsgi_request, QueryDict(consulta))
                    self.assertEqual(numero, r.context["pagina"].paginator.count, (empresa, ruta, consulta))
        self.assertContains(r, "Quitar filtro Buscar")

    def test_exportar_elegidas_respeta_la_empresa(self):
        from io import BytesIO

        from openpyxl import load_workbook

        propia = self.orden()
        fuera = s.oc_desde_solicitudes(self.compras, razon_social=self.cdm, proveedor=self.proveedor,
                                       solicitudes=[self.autorizar(self.sol_cdm)])  # fmt: skip
        self.assertContains(self.client.get(reverse("compras:ordenes")), "Exportar las elegidas")
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.coe.pk
        sesion.save()
        r = self.client.post(reverse("compras:ordenes_exportar"), {"ids": [propia.pk, fuera.pk]})
        self.assertEqual(r.status_code, 200)
        texto = " ".join(str(c.value) for fila in load_workbook(BytesIO(r.content)).active.iter_rows() for c in fila)
        self.assertIn(propia.folio, texto)
        self.assertNotIn(fuera.folio, texto)
