"""djangom.produccion, pantallas de referencia: ciclo por formularios, 404 de lo ajeno, tablero, Excel y sección en la venta."""

import io
from datetime import timedelta
from decimal import Decimal as D

import openpyxl
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from djangom.contactos import servicios as contactos
from djangom.organizacion.models import Membresia, Organizacion
from djangom.produccion import servicios
from djangom.produccion.models import EstadoOrden, Etapa, ListaMateriales, OrdenProduccion
from djangom.ventas import servicios as ventas
from djangom.ventas.servicios import DatosPartida
from tests.produccion_base import AJUSTES, Base

FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}


def url(nombre, *args):
    return reverse(f"djangom_produccion:{nombre}", args=args)


def hoja(respuesta):
    return list(openpyxl.load_workbook(io.BytesIO(respuesta.content)).active.iter_rows(values_only=True))


class PantallasTests(Base):
    def test_lista_filtra_por_texto_estado_y_periodo(self):
        self.client.force_login(self.jefa)
        orden = self.liberada()
        borrador = self.orden()
        r = self.client.get(url("lista"), {"q": orden.folio})
        self.assertContains(r, orden.folio)
        self.assertNotContains(r, borrador.folio)
        self.assertContains(self.client.get(url("lista"), {"estado": "borrador"}), borrador.folio)
        self.assertContains(self.client.get(url("lista"), {"periodo": "este_mes"}), orden.folio)
        self.assertNotContains(
            self.client.get(url("lista"), {"periodo": "rango", "desde": "2020-01-01", "hasta": "2020-01-31"}), orden.folio
        )

    def test_ciclo_por_formularios(self):
        self.client.force_login(self.jefa)
        r = self.client.post(url("nueva"), {
            "producto": self.mesa.pk, "cantidad": "10", "almacen_materiales": self.bodega.pk,
            "almacen_destino": self.terminado.pk, "notas": "Urge",
        })  # fmt: skip
        orden = OrdenProduccion.objects.get()
        self.assertRedirects(r, url("detalle", orden.pk), fetch_redirect_response=False)
        self.assertContains(self.client.get(url("detalle", orden.pk)), "Se fija al liberar")
        self.client.post(url("liberar", orden.pk))
        self.client.post(url("reservar", orden.pk))
        material = self.material(orden, self.tabla)
        self.client.post(url("consumir", orden.pk), {"material": material.pk, "cantidad": "20"})
        self.client.post(url("avance", orden.pk), {"cantidad": "4"})
        orden.refresh_from_db()
        self.assertEqual((orden.estado, orden.producido), (EstadoOrden.EN_PROCESO, D("4")))
        pagina = self.client.get(url("detalle", orden.pk))
        self.assertContains(pagina, "Registrar avance")
        avance = orden.avances.get()
        self.client.post(url("revertir_avance", orden.pk), {"avance": avance.pk, "motivo": "Mal"})
        consumo = material.consumos.get()
        self.client.post(url("revertir_consumo", orden.pk), {"consumo": consumo.pk, "motivo": "Mal"})
        self.client.post(url("soltar", orden.pk))
        self.client.post(url("cancelar", orden.pk), {"motivo": "Ya no"})
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.CANCELADA)
        self.assertLibroCuadra()

    def test_terminar_y_editar(self):
        self.client.force_login(self.jefa)
        orden = self.liberada()
        self.assertNotContains(self.client.get(url("editar", orden.pk)), 'name="cantidad"')
        self.client.post(url("editar", orden.pk), {"notas": "Otra"})
        orden.refresh_from_db()
        self.assertEqual(orden.notas, "Otra")
        self.consumir(orden, self.tabla, "20")
        servicios.registrar_avance(orden, self.jefa, D("2"))
        self.client.post(url("terminar", orden.pk))
        orden.refresh_from_db()
        self.assertEqual(orden.estado, EstadoOrden.TERMINADA)

    def test_error_de_negocio_por_fetch(self):
        self.client.force_login(self.jefa)
        orden = self.liberada("60")
        r = self.client.post(url("reservar", orden.pk), **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("No alcanza", r.json()["error"])

    def test_alta_invalida_vuelve_al_formulario(self):
        self.client.force_login(self.jefa)
        r = self.client.post(url("nueva"), {"producto": self.flete.pk, "cantidad": "1"})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(OrdenProduccion.objects.exists())


class ListasTests(Base):
    def test_alta_edicion_version_publicar(self):
        self.client.force_login(self.jefa)
        r = self.client.post(url("lista_nueva"), {
            "producto": self.tabla.pk, "codigo": ["r-1", ""], "cantidad": ["8", ""], "merma": ["", ""], "notas": "Base",
        })  # fmt: skip
        lista = ListaMateriales.objects.get(producto=self.tabla)
        self.assertRedirects(r, url("lista_materiales", lista.pk), fetch_redirect_response=False)
        self.assertEqual(lista.componentes.get().cantidad, D("8"))
        self.assertContains(self.client.get(url("lista_editar", lista.pk)), 'value="R-1"')
        self.client.post(url("lista_editar", lista.pk), {"codigo": ["R-1"], "cantidad": ["9"], "merma": ["5"], "notas": ""})
        self.assertEqual(lista.componentes.get().merma, D("5"))
        self.client.post(url("lista_publicar", lista.pk))
        lista.refresh_from_db()
        self.assertEqual(lista.estado, "vigente")
        self.client.post(url("lista_version", lista.pk))
        nueva = ListaMateriales.objects.get(producto=self.tabla, version=2)
        self.assertContains(self.client.get(url("lista_materiales", nueva.pk)), "Publicar")
        self.client.post(url("lista_retirar", lista.pk))
        lista.refresh_from_db()
        self.assertEqual(lista.estado, "retirada")
        self.assertContains(self.client.get(url("listas")), "T-1")

    def test_codigo_desconocido_avisa(self):
        self.client.force_login(self.jefa)
        r = self.client.post(url("lista_nueva"), {
            "producto": self.tabla.pk, "codigo": ["NO-EXISTE"], "cantidad": ["1"], "merma": [""],
        })  # fmt: skip
        self.assertContains(r, "NO-EXISTE", status_code=400)

    def test_lista_usada_no_ofrece_editar_y_se_niega(self):
        self.client.force_login(self.jefa)
        self.liberada()
        pagina = self.client.get(url("lista_materiales", self.lista.pk))
        self.assertNotContains(pagina, url("lista_editar", self.lista.pk))
        r = self.client.post(url("lista_editar", self.lista.pk), {"codigo": ["T-1"], "cantidad": ["1"], "merma": [""]})
        self.assertContains(r, "saca una versión nueva", status_code=400)


class ReportesTests(Base):
    def terminada(self, **campos):
        orden = self.liberada(**campos)
        self.consumir(orden, self.tabla, "20")
        self.consumir(orden, self.tornillo, "44")
        servicios.registrar_avance(orden, self.jefa, D("10"))
        return orden

    def test_exportar_ordenes(self):
        self.client.force_login(self.lector)
        orden = self.liberada()
        filas = hoja(self.client.get(url("exportar")))
        self.assertTrue(any(orden.folio in fila for fila in filas))

    def test_retrasos_pantalla_y_excel(self):
        self.client.force_login(self.lector)
        tarde = self.liberada(fecha_compromiso=timezone.localdate() - timedelta(days=2))
        self.assertContains(self.client.get(url("retrasos")), tarde.folio)
        filas = hoja(self.client.get(url("retrasos_exportar")))
        fila = next(f for f in filas if tarde.folio in f)
        self.assertIn(2, fila)

    def test_variacion_pantalla_y_excel(self):
        self.client.force_login(self.lector)
        orden = self.terminada()
        self.assertContains(self.client.get(url("variacion")), orden.folio)
        filas = hoja(self.client.get(url("variacion_exportar")))
        fila = next(f for f in filas if orden.folio in f)
        self.assertIn(1088, fila)
        self.assertIn(1332, fila)
        vacio = self.client.get(url("variacion"), {"periodo": "rango", "desde": "2020-01-01", "hasta": "2020-01-31"})
        self.assertContains(vacio, "Sin órdenes terminadas")


class TableroTests(Base):
    def test_columnas_por_etapa_y_solo_ordenes_en_piso(self):
        self.client.force_login(self.jefa)
        viva, borrador = self.liberada(), self.orden()
        r = self.client.get(url("tablero"))
        self.assertContains(r, viva.folio)
        self.assertNotContains(r, borrador.folio)
        for etapa in Etapa.objects.filter(activa=True):
            self.assertContains(r, etapa.nombre)

    def test_mover_por_la_accion(self):
        self.client.force_login(self.operador)
        orden = self.liberada()
        destino = Etapa.objects.exclude(pk=orden.etapa_id).first()
        r = self.client.post(url("tablero_mover"), {
            "objeto": orden.pk, "columna": str(destino.pk), "desde": str(orden.etapa_id),
        }, **FETCH)  # fmt: skip
        self.assertEqual(r.status_code, 200)
        orden.refresh_from_db()
        self.assertEqual(orden.etapa, destino)

    def test_el_lector_no_mueve(self):
        self.client.force_login(self.lector)
        orden = self.liberada()
        destino = Etapa.objects.exclude(pk=orden.etapa_id).first()
        r = self.client.post(url("tablero_mover"), {"objeto": orden.pk, "columna": str(destino.pk)}, **FETCH)
        self.assertEqual(r.status_code, 403)

    def test_etapas_alta_solo_administra(self):
        self.client.force_login(self.jefa)
        self.client.post(url("etapas"), {"nombre": "Empaque", "orden": "50", "tono": "bien"})
        self.assertTrue(Etapa.objects.filter(nombre="Empaque").exists())
        self.client.force_login(self.lector)
        self.assertEqual(self.client.post(url("etapas"), {"nombre": "Otra", "orden": "1", "tono": "bien"}).status_code, 404)


@override_settings(DJANGOM={**AJUSTES, "PRODUCCION_ALCANCE_POR_RESPONSABLE": True})
class AlcanceTests(Base):
    def test_lo_ajeno_da_404_en_lectura_y_escritura(self):
        self.client.force_login(self.operador)
        ajena = self.liberada(responsable=self.otro)
        self.assertEqual(self.client.get(url("detalle", ajena.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("editar", ajena.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("reservar", ajena.pk)).status_code, 404)
        r = self.client.post(url("tablero_mover"), {"objeto": ajena.pk, "columna": str(ajena.etapa_id + 1)}, **FETCH)
        self.assertEqual(r.status_code, 404)
        self.assertNotContains(self.client.get(url("lista")), ajena.folio)
        self.assertNotContains(self.client.get(url("tablero")), ajena.folio)
        self.assertNotIn(ajena.folio, str(hoja(self.client.get(url("exportar")))))


class OrganizacionVistasTests(Base):
    def test_otra_organizacion_da_404(self):
        norte = Organizacion.objects.create(nombre="Norte")
        sur = Organizacion.objects.create(nombre="Sur")
        Membresia.objects.create(usuario=self.operador, organizacion=norte)
        ajena = self.orden(organizacion=sur)
        self.client.force_login(self.operador)
        self.assertEqual(self.client.get(url("detalle", ajena.pk)).status_code, 404)
        self.assertNotContains(self.client.get(url("lista")), ajena.folio)


class VentaDeOrigenTests(Base):
    def setUp(self):
        cliente = contactos.crear(self.jefa, {"tipo": "empresa", "nombre": "Cliente"})
        partida = DatosPartida(producto=self.mesa, cantidad=D("1"), precio_unitario=D("900"))
        self.venta = ventas.guardar_borrador(None, self.jefa, {"cliente": cliente}, [partida])
        self.ruta = reverse("djangom_ventas:detalle", args=[self.venta.pk])

    def test_seccion_solo_con_ordenes_y_con_permiso(self):
        self.client.force_login(self.jefa)
        self.assertNotContains(self.client.get(self.ruta), "djangom_produccion")
        orden = self.orden(venta=self.venta)
        self.assertContains(self.client.get(self.ruta), orden.folio)

    def test_sin_permiso_de_produccion_no_aparece(self):
        orden = self.orden(venta=self.venta)
        self.client.force_login(self.sin_produccion())
        self.assertNotContains(self.client.get(self.ruta), orden.folio)

    def sin_produccion(self):
        from djangom import permisos

        permisos.registrar_rol("solo_ventas", "Solo ventas", {"ventas": "ver", "contactos": "ver", "catalogo": "ver"})
        permisos.sincronizar()
        return self.usuario("vendedora", "solo_ventas")

    def test_filtrar_por_venta(self):
        self.client.force_login(self.jefa)
        orden, otra = self.orden(venta=self.venta), self.orden()
        r = self.client.get(url("lista"), {"venta": self.venta.pk})
        self.assertContains(r, orden.folio)
        self.assertNotContains(r, otra.folio)
