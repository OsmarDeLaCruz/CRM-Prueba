"""Un almacén por razón social: aislamiento entre empresas, descuento en el almacén del documento, lectura consolidada
con «Todas», sin traspasos entre empresas y la migración que deja las existencias de hoy en COEBSA."""

import importlib
from datetime import timedelta
from decimal import Decimal as D

from django.apps import apps
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen, Conteo
from djangom.inventario.servicios import SinExistencia

from almacen import servicios as s
from almacen.models import Origen
from comercial import servicios as comercial
from nucleo.empresa import SESION_EMPRESA
from nucleo.models import RazonSocial
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion


class Empresas(Base):
    def setUp(self):
        self.u = self.usuario("direccion", "dir@prueba.mx")
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("00-1030-55", existencia=5)
        fabrica.existencia(self.p, self.cdm, 2)
        self.a_coe, self.a_cdm = s.almacen_de(self.coe), s.almacen_de(self.cdm)

    def empresa(self, razon):
        sesion = self.client.session
        if razon is None:
            sesion.pop(SESION_EMPRESA, None)
        else:
            sesion[SESION_EMPRESA] = razon.pk
        sesion.save()

    def test_cada_razon_su_almacen(self):
        self.assertEqual(self.a_coe, fabrica.almacen())
        self.assertNotEqual(self.a_cdm, self.a_coe)
        ifb = fabrica.razon("IFB")
        self.assertEqual(inventario.existencia(self.p, s.almacen_de(ifb)), 0)
        self.assertEqual(s.almacen_de(ifb), s.almacen_de(RazonSocial.objects.get(pk=ifb.pk)))

    def test_documento_aparta_y_saca_de_su_empresa(self):
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.cdm, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.p, "cantidad": 1}])  # fmt: skip
        with self.assertRaises(SinExistencia):  # COEBSA tiene 5, pero CDM Pumps solo 2
            s.apartar(self.p, 3, origen=Origen.COTIZACION, razon_social=self.cdm, cotizacion=cot)
        apartado = s.apartar(self.p, 2, origen=Origen.COTIZACION, razon_social=self.cdm, cotizacion=cot)
        self.assertEqual(apartado.almacen, self.a_cdm)
        s.consumir(apartado, self.u)
        self.assertEqual(inventario.existencia(self.p, self.a_cdm), 0)
        self.assertEqual(inventario.existencia(self.p, self.a_coe), 5)
        self.assertEqual(s.disponible(self.p, self.coe), 5)
        self.assertEqual(s.disponible(self.p), 5)

    def test_remision_y_devolucion_en_su_almacen(self):
        rem = operacion.guardar_remision(
            None, self.u, razon_social=self.cdm,
            datos={"cliente": self.cliente, "tipo": "prestamo",
                   "fecha_limite_devolucion": timezone.localdate() + timedelta(days=5)},
            partidas=[{"producto": self.p, "cantidad": 2, "precio_unitario": "100"}],
        )  # fmt: skip
        operacion.confirmar_salida(rem, self.u)
        self.assertEqual(inventario.existencia(self.p, self.a_cdm), 0)
        operacion.devolver_remision(rem, self.u, {rem.partidas.get().pk: D("1")})
        self.assertEqual(inventario.existencia(self.p, self.a_cdm), 1)
        self.assertEqual(inventario.existencia(self.p, self.a_coe), 5)

    def test_bajo_minimo_por_empresa_solo_lo_que_maneja(self):
        """Revisión 2026-11-03: un almacén recién creado (IFB) veía todo el catálogo bajo mínimo."""
        s.fijar_minimo(self.p, 10)
        ifb = fabrica.razon("IFB")
        self.assertEqual(list(s.bajo_minimo(s.almacen_de(ifb))), [])
        self.assertEqual(list(s.bajo_minimo(self.a_cdm)), [self.p])
        self.assertEqual(list(s.bajo_minimo()), [self.p])

    def test_importar_existencia_en_la_empresa_activa(self):
        from catalogos.importaciones import ImportarProductos

        ImportarProductos(self.u, razon_social=self.cdm).guardar(
            {"codigo": "IMP-1", "nombre": "Sello", "existencia": D("4"), "costo_unitario": D("10")}, None
        )
        from djangom.catalogo.models import Producto

        nuevo = Producto.objects.get(codigo="IMP-1")
        self.assertEqual(inventario.existencia(nuevo, self.a_cdm), 4)
        self.assertEqual(inventario.existencia(nuevo, self.a_coe), 0)

    def test_sin_traspaso_entre_empresas(self):
        with self.assertRaises(ValidationError):
            s.traspasar(self.p, self.a_coe, self.a_cdm, 1, usuario=self.u)
        self.client.force_login(self.u)
        r = self.client.post(reverse("almacen:traspaso"), {"producto": self.p.codigo, "origen": self.a_coe.pk,
                                                           "destino": self.a_cdm.pk, "cantidad": "1"})  # fmt: skip
        self.assertEqual(r.status_code, 422)
        self.assertEqual(inventario.existencia(self.p, self.a_cdm), 2)

    def test_pantallas_con_empresa_activa(self):
        self.client.force_login(self.u)
        self.empresa(self.cdm)
        r = self.client.get(reverse("almacen:inventario"))
        fila = next(p for p in r.context["pagina"] if p.pk == self.p.pk)
        self.assertEqual(fila.existencia, 2)
        self.assertEqual(r.context["empresas"], [])
        r = self.client.get(reverse("almacen:producto_kardex", args=[self.p.pk]))
        self.assertEqual((r.context["total"], r.context["final"]), (2, 2))
        r = self.client.get(reverse("almacen:movimientos"))
        self.assertEqual([m.resultante for m in r.context["pagina"]], [D("2")])
        hoy = timezone.localdate()
        r = self.client.get(reverse("almacen:reporte") + f"?mes={hoy.month}&anio={hoy.year}")
        self.assertEqual([f["existencia"] for f in r.context["filas"]], [2])
        # El ajuste va al almacén de CDM Pumps; otra empresa no se puede elegir.
        url = reverse("almacen:ajuste")
        datos = {"producto": self.p.codigo, "modo": "nueva", "cantidad": "4", "motivo": "Conteo"}
        self.assertEqual(self.client.post(url, {**datos, "empresa": self.coe.pk}).status_code, 422)
        self.client.post(url, {**datos, "empresa": self.cdm.pk})
        self.assertEqual(inventario.existencia(self.p, self.a_cdm), 4)
        self.assertEqual(inventario.existencia(self.p, self.a_coe), 5)
        # Conteo: se abre en el almacén de la empresa activa y la otra no ve el suyo.
        self.client.post(reverse("almacen:conteos"), {"empresa": self.cdm.pk, "notas": "CDM"})
        conteo = Conteo.objects.get()
        self.assertEqual(conteo.almacen, self.a_cdm)
        self.empresa(self.coe)
        self.assertEqual(self.client.get(reverse("almacen:conteo", args=[conteo.pk])).status_code, 404)
        self.assertEqual(len(self.client.get(reverse("almacen:conteos")).context["pagina"].object_list), 0)

    def test_todas_consolida_por_empresa(self):
        self.client.force_login(self.u)
        self.empresa(None)
        r = self.client.get(reverse("almacen:inventario"))
        fila = next(p for p in r.context["pagina"] if p.pk == self.p.pk)
        self.assertEqual(fila.existencia, 7)
        self.assertIn(("CDM", 2), fila.fila["por_empresa"])
        self.assertIn(("COE", 5), fila.fila["por_empresa"])
        self.assertContains(r, "Por empresa")
        hoy = timezone.localdate()
        r = self.client.get(reverse("almacen:reporte") + f"?mes={hoy.month}&anio={hoy.year}")
        self.assertEqual(sorted((f["empresa"], f["existencia"]) for f in r.context["filas"]), [("CDM", 2), ("COE", 5)])
        r = self.client.get(reverse("almacen:inventario") + "?exportar=xlsx")
        self.assertIn("spreadsheet", r["Content-Type"])
        self.assertEqual(self.client.post(reverse("almacen:conteos"), {"notas": "Sin empresa"}).status_code, 422)


class Migracion(Base):
    def test_existencias_de_hoy_quedan_en_coebsa(self):
        central = fabrica.almacen()
        p = fabrica.producto("X-1", existencia=3)
        cdm = RazonSocial.objects.create(nombre="CDM Pumps", nombre_corto="CDM Pumps", prefijo_folios="CDM")
        coebsa = RazonSocial.objects.create(nombre="COEBSA", nombre_corto="COEBSA", prefijo_folios="COE")
        ifb = RazonSocial.objects.create(nombre="IFB", nombre_corto="IFB", prefijo_folios="IFB")
        migracion = importlib.import_module("nucleo.migrations.0002_almacen_por_razon_social")
        migracion.un_almacen_por_razon(apps, None)
        coebsa.refresh_from_db(), cdm.refresh_from_db(), ifb.refresh_from_db()
        self.assertEqual(coebsa.almacen, central)
        self.assertEqual(inventario.existencia(p, coebsa.almacen), 3)
        for otra in (cdm, ifb):
            self.assertNotIn(otra.almacen, (None, central))
            self.assertEqual(inventario.existencia(p, otra.almacen), 0)
        self.assertEqual(Almacen.objects.count(), 3)
        migracion.un_almacen_por_razon(apps, None)  # idempotente
        self.assertEqual(Almacen.objects.count(), 3)
