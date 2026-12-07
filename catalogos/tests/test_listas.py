"""Listas de catálogos con vistas guardadas, chips y «Exportar los elegidos»."""

from django.urls import reverse

from comercial.tests.test_listas import contar_igual_que_la_lista, folios_del_excel
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Clientes(Base):
    def test_contar_de_cada_vista_coincide_con_la_lista(self):
        vende = self.usuario("ventas", "vende@prueba.mx")
        mio = fabrica.cliente("Lácteos del Bajío")
        mio.responsable = vende
        mio.save()
        fabrica.cliente("Sin dueño")
        cuentas = contar_igual_que_la_lista(self, "catalogos:clientes", reverse("catalogos:clientes"), vende)
        self.assertEqual(cuentas["Mis clientes"], 1)
        self.assertEqual(cuentas["Activos"], 2)

    def test_exportar_los_elegidos_y_nada_mas(self):
        a, b = fabrica.cliente("Uno elegido"), fabrica.cliente("Otro sin elegir")
        inactivo = fabrica.cliente("Inactivo elegido")
        inactivo.activo = False
        inactivo.save()
        self.entrar("direccion")
        url = reverse("catalogos:clientes")
        r = self.client.post(url + "?exportar=1", {"ids": [a.pk, inactivo.pk]})
        self.assertEqual(r.status_code, 200)
        nombres = folios_del_excel(r)
        self.assertIn(a.nombre, nombres)
        self.assertNotIn(b.nombre, nombres)
        self.assertNotIn(inactivo.nombre, nombres, "fuera de la consulta (activos), aunque se mande su id")
        self.assertEqual(self.client.post(url, {"ids": [a.pk]}).status_code, 405)
        r = self.client.get(url, {"vendedor": "sin"})
        self.assertContains(r, "Sin vendedor")
        self.assertContains(r, "dm-chip-filtro")
        self.assertContains(r, f'name="ids" value="{a.pk}" form="sel-clientes"')


class Proveedores(Base):
    def test_contar_y_exportar_los_elegidos(self):
        a, b = fabrica.proveedor("Hidráulica Uno"), fabrica.proveedor("Hidráulica Dos")
        compras = self.usuario("compras")
        url = reverse("catalogos:proveedores")
        cuentas = contar_igual_que_la_lista(self, "catalogos:proveedores", url, compras)
        self.assertEqual(cuentas["Activos"], 2)
        r = self.client.post(url + "?exportar=1", {"ids": [a.pk]})
        nombres = folios_del_excel(r)
        self.assertIn(a.nombre, nombres)
        self.assertNotIn(b.nombre, nombres)


class Productos(Base):
    def test_contar_y_exportar_los_elegidos(self):
        con, sin = fabrica.producto("CON-1", existencia=3), fabrica.producto("SIN-1")
        almacen = self.usuario("almacen")
        url = reverse("catalogos:productos")
        cuentas = contar_igual_que_la_lista(self, "catalogos:productos", url, almacen)
        self.assertEqual((cuentas["Con existencia"], cuentas["Sin existencia"]), (1, 1))
        r = self.client.post(url + "?exportar=1&existencia=con", {"ids": [con.pk, sin.pk]})
        claves = folios_del_excel(r)
        self.assertIn(con.codigo, claves)
        self.assertNotIn(sin.codigo, claves, "fuera de la consulta (con existencia), aunque se mande su id")
        r = self.client.get(url, {"existencia": "con"})
        self.assertContains(r, "dm-chip-filtro")
        self.assertContains(r, 'data-dm-resultados="cat-pro-filtros"')


class ProductosPorEmpresa(Base):
    """Cada razón social tiene su almacén: la lista, su exportación, la ficha y las vistas guardadas leen el de la
    empresa activa; con «Todas», el consolidado con su desglose."""

    def setUp(self):
        from almacen import servicios as almacen

        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.solo_coe = fabrica.producto("SOLO-COE", existencia=5)
        self.solo_cdm = fabrica.producto("SOLO-CDM")
        fabrica.existencia(self.solo_cdm, self.cdm, 2)
        self.a_cdm = almacen.almacen_de(self.cdm)
        self.u = self.usuario("almacen", "alm@prueba.mx")
        self.client.force_login(self.u)

    def empresa(self, razon):
        from nucleo.empresa import SESION_EMPRESA

        sesion = self.client.session
        if razon is None:
            sesion.pop(SESION_EMPRESA, None)
        else:
            sesion[SESION_EMPRESA] = razon.pk
        sesion.save()

    def disponibles(self, **params):
        r = self.client.get(reverse("catalogos:productos"), params)
        return {p.codigo: d for p, _f, d, _t, _fa in r.context["filas"]}, r

    def test_empresa_activa_lee_su_almacen(self):
        self.empresa(self.cdm)
        disp, r = self.disponibles()
        self.assertEqual((disp["SOLO-CDM"], disp["SOLO-COE"]), (2, 0))
        self.assertNotContains(r, "cat-por-empresa")
        self.assertEqual(set(self.disponibles(existencia="con")[0]), {"SOLO-CDM"})
        self.assertEqual(set(self.disponibles(existencia="sin")[0]), {"SOLO-COE"})
        # El contador de las vistas guardadas lee la misma empresa activa que la lista.
        from django.http import QueryDict
        from django.test import RequestFactory

        from catalogos.vistas_productos import contar
        from nucleo.empresa import SESION_EMPRESA

        request = RequestFactory().get("/")
        request.user, request.session = self.u, {SESION_EMPRESA: self.cdm.pk}
        self.assertEqual(contar(request, QueryDict("existencia=con")), 1)
        self.assertEqual(contar(request, QueryDict("existencia=sin")), 1)
        claves = folios_del_excel(self.client.get(reverse("catalogos:productos") + "?exportar=1&existencia=con"))
        self.assertIn("SOLO-CDM", claves)
        self.assertNotIn("SOLO-COE", claves)

    def test_todas_consolida_con_desglose(self):
        self.empresa(None)
        disp, r = self.disponibles(existencia="con")
        self.assertEqual((disp["SOLO-CDM"], disp["SOLO-COE"]), (2, 5))
        fila = next(p for p, *_ in r.context["filas"] if p.codigo == "SOLO-CDM")
        self.assertIn(("CDM", 2), fila.por_empresa)
        self.assertIn(("COE", 0), fila.por_empresa)
        self.assertContains(r, "cat-por-empresa")
        r = self.client.get(reverse("catalogos:productos") + "?exportar=1")
        self.assertIn("spreadsheet", r["Content-Type"])

    def test_ficha_existencias_por_empresa(self):
        url = reverse("catalogos:producto_detalle", args=[self.solo_cdm.pk]) + "?pestana=existencias"
        self.empresa(self.coe)
        r = self.client.get(url)
        self.assertEqual(r.context["disponible"], 0)
        self.assertEqual(list(r.context["existencias_almacen"]), [])
        self.empresa(self.cdm)
        r = self.client.get(url)
        self.assertEqual(r.context["disponible"], 2)
        self.assertEqual([e.almacen for e in r.context["existencias_almacen"]], [self.a_cdm])
        self.assertFalse(r.context["por_empresa"])
        self.empresa(None)
        r = self.client.get(url)
        self.assertTrue(r.context["por_empresa"])
        self.assertContains(r, '<th scope="col">Empresa</th>', html=False)
        self.assertEqual([e.empresa for e in r.context["existencias_almacen"]], ["CDM"])
