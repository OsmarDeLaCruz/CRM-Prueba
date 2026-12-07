"""Listas de comercial con vistas guardadas, chips y selección: el contador de cada pestaña respeta el alcance del
usuario igual que la lista, y exportar las elegidas no deja salir ids ajenos."""

from io import BytesIO

from django.http import QueryDict
from django.test import RequestFactory
from django.urls import reverse
from djangom import vistas
from openpyxl import load_workbook

from comercial.models import SolicitudPortal
from comercial.tests.test_vistas_cotizaciones import Pantallas
from comercial.tests.test_vistas_crm import Escenario
from comercial.tests.test_vistas_levantamientos import Escenario as LevEscenario
from nucleo.tests import fabrica


def contar_igual_que_la_lista(prueba, ruta, url, usuario, total=lambda r: r.context["pagina"].paginator.count):
    """Para cada predefinida de `ruta`: lo que dice su contador == lo que muestra la lista a `usuario`."""
    lista = vistas.lista_de(ruta)
    request = RequestFactory().get(url)
    request.user, request.session = usuario, {}
    prueba.client.force_login(usuario)
    cuentas = {}
    for predefinida in lista.predefinidas:
        n = lista.contar(request, QueryDict(predefinida.consulta))
        r = prueba.client.get(f"{url}?{predefinida.consulta}")
        prueba.assertEqual(n, total(r), predefinida.nombre)
        cuentas[predefinida.nombre] = n
    return cuentas


def folios_del_excel(respuesta) -> set[str]:
    hoja = load_workbook(BytesIO(respuesta.content)).active
    return {str(c.value) for fila in hoja.iter_rows() for c in fila if c.value}


class Cotizaciones(Pantallas):
    def test_contar_de_cada_vista_coincide_con_la_lista_de_ventas(self):
        self.cot()
        self.cot(usuario=self.otro)
        cuentas = contar_igual_que_la_lista(self, "comercial:cotizaciones", self.url("cotizaciones"), self.vendedor)
        self.assertEqual(cuentas["Todas"], 1)

    def test_la_lista_pinta_pestanas_chips_y_barra_de_seleccion(self):
        cot = self.cot()
        self.entrar("direccion")
        r = self.client.get(self.url("cotizaciones"), {"estado": "borrador", "cliente": self.cliente.pk})
        self.assertContains(r, "Borradores")
        self.assertContains(r, "dm-chip-filtro")
        self.assertContains(r, self.cliente.nombre)
        self.assertContains(r, 'data-dm-resultados="co-cot-filtros"')
        self.assertContains(r, f'name="ids" value="{cot.pk}" form="sel-cotizaciones"')
        self.assertContains(r, "Exportar las elegidas")

    def test_exportar_elegidas_ignora_las_ajenas(self):
        mia, otra_mia, ajena = self.cot(), self.cot(), self.cot(usuario=self.otro)
        self.client.force_login(self.vendedor)
        r = self.client.post(self.url("cotizaciones_exportar"), {"ids": [mia.pk, ajena.pk]})
        self.assertEqual(r.status_code, 200)
        folios = folios_del_excel(r)
        self.assertIn(mia.folio, folios)
        self.assertNotIn(otra_mia.folio, folios)
        self.assertNotIn(ajena.folio, folios)


class Crm(Escenario):
    def test_contar_de_cada_vista_coincide_con_la_tabla_de_ventas(self):
        cuentas = contar_igual_que_la_lista(self, "comercial:crm", self.url("crm"), self.vendedor,
                                            total=lambda r: r.context["total"])
        self.assertEqual(cuentas["Abiertas"], 1)

    def test_tabla_con_pestanas_y_chips_y_el_tablero_sin_pestanas(self):
        self.entrar("direccion")
        r = self.client.get(self.url("crm"), {"estado": "ganada"})
        self.assertContains(r, "Acciones vencidas")
        self.assertContains(r, "dm-chip-filtro")
        self.assertContains(r, 'data-dm-resultados="cr-filtros"')
        self.assertNotContains(self.client.get(self.url("crm"), {"vista": "tablero"}), "Acciones vencidas")


class Levantamientos(LevEscenario):
    def test_contar_de_cada_vista_coincide_con_la_lista_de_ventas(self):
        vende, otro = self.usuario("ventas", "vende@prueba.mx"), self.usuario("ventas", "otro@prueba.mx")
        self.lev(vende)
        self.lev(otro)
        url = reverse("comercial:levantamientos")
        cuentas = contar_igual_que_la_lista(self, "comercial:levantamientos", url, vende)
        self.assertEqual(cuentas["Todos"], 1)
        r = self.client.get(url, {"estado": "pendiente_informacion"})
        self.assertContains(r, 'data-dm-resultados="lv-filtros"')
        self.assertContains(r, "dm-chip-filtro")


class SolicitudesPortal(LevEscenario):
    def test_contar_coincide_y_la_barra_no_atiende_ajenas(self):
        vende = self.usuario("ventas", "vende@prueba.mx")
        self.cliente.responsable = vende
        self.cliente.save()
        bomba = fabrica.producto("00-1030-55", precio="1000", existencia=10)
        mia = SolicitudPortal.objects.create(cliente=self.cliente, producto=bomba, cantidad=1)
        ajena = SolicitudPortal.objects.create(cliente=fabrica.cliente("Otro cliente"), producto=bomba, cantidad=1)
        url = reverse("comercial:solicitudes_portal")
        cuentas = contar_igual_que_la_lista(self, "comercial:solicitudes_portal", url, vende,
                                            total=lambda r: len(r.context["filas"]))
        self.assertEqual(cuentas["Nuevas"], 1)
        r = self.client.get(url)
        self.assertContains(r, f'name="ids" value="{mia.pk}" form="sel-solicitudes"')
        self.client.post(reverse("comercial:solicitudes_portal_accion") + "?estado=nueva",
                         {"accion": "atender", "ids": [mia.pk, ajena.pk]})
        mia.refresh_from_db()
        ajena.refresh_from_db()
        self.assertEqual(mia.estado, "atendida")
        self.assertEqual(ajena.estado, "nueva")
