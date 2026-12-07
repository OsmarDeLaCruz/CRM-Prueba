"""Acuerdos de la reunión del 6 de noviembre en los catálogos: ciudad y última cotización en clientes, ciudad en
proveedores, moneda en productos, familias del catálogo de Configuración y la foto del producto que no
borra lo que se estaba editando."""

from datetime import date
from io import BytesIO

from django.urls import reverse
from djangom.contactos.models import Direccion
from openpyxl import load_workbook

from almacen.models import FichaProducto
from catalogos import servicios as s
from comercial import servicios as comercial
from nucleo.models import Familia
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from nucleo.tests.test_reunion_6nov import png


def direccion(contacto, usuario, municipio, **extra):
    return Direccion.objects.create(contacto=contacto, calle="Av. Vallarta 100", cp="44100", municipio=municipio,
                                    **extra)  # fmt: skip


def hoja(respuesta):
    return [list(fila) for fila in load_workbook(BytesIO(respuesta.content)).active.iter_rows(values_only=True)]


class Clientes(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.gdl = s.crear_cliente(self.dir, {"nombre": "Lácteos del Bajío"})
        self.mty = s.crear_cliente(self.dir, {"nombre": "Aceros del Norte"})
        self.sin = s.crear_cliente(self.dir, {"nombre": "Sin Domicilio"})
        direccion(self.gdl, self.dir, "Zapopan")
        direccion(self.gdl, self.dir, "Guadalajara", principal=True)
        direccion(self.mty, self.dir, "Monterrey")
        self.client.force_login(self.dir)

    def test_columna_con_la_ciudad_de_la_direccion_principal(self):
        r = self.client.get(reverse("catalogos:clientes"))
        ciudades = {c.nombre: c.ciudad for c in r.context["clientes"]}
        self.assertEqual(ciudades, {"Lácteos del Bajío": "Guadalajara", "Aceros del Norte": "Monterrey",
                                    "Sin Domicilio": ""})  # fmt: skip
        self.assertContains(r, '<th scope="col">Ciudad</th>')
        self.assertEqual(r.context["ciudades"], ["Guadalajara", "Monterrey"])  # Zapopan no es la principal

    def test_filtro_por_ciudad(self):
        r = self.client.get(reverse("catalogos:clientes"), {"ciudad": "monterrey"})
        self.assertEqual([c.nombre for c in r.context["clientes"]], ["Aceros del Norte"])
        self.assertTrue(r.context["hay_filtros"])

    def test_el_excel_lleva_la_ciudad_y_respeta_el_filtro(self):
        filas = hoja(self.client.get(reverse("catalogos:clientes"), {"exportar": "1", "ciudad": "Guadalajara"}))
        encabezado = next(f for f in filas if "Ciudad" in f)
        columna = encabezado.index("Ciudad")
        datos = [f for f in filas[filas.index(encabezado) + 1:] if f[columna]]
        self.assertEqual([f[columna] for f in datos], ["Guadalajara"])

    def test_ultima_cotizacion_con_fecha_y_total(self):
        bomba = fabrica.producto("00-1030-55", precio="1000")
        vieja = comercial.guardar_cotizacion(None, self.dir, razon_social=self.coe,
                                             datos={"cliente": self.gdl, "fecha": date(2026, 9, 1)},
                                             partidas=[{"producto": bomba, "cantidad": 1}])  # fmt: skip
        nueva = comercial.guardar_cotizacion(None, self.dir, razon_social=self.coe,
                                             datos={"cliente": self.gdl, "fecha": date(2026, 10, 15)},
                                             partidas=[{"producto": bomba, "cantidad": 2}])  # fmt: skip
        r = self.client.get(reverse("catalogos:clientes"))
        ultimas = {c.nombre: c.ultima for c in r.context["clientes"]}
        self.assertEqual(ultimas["Lácteos del Bajío"], nueva)
        self.assertNotEqual(ultimas["Lácteos del Bajío"], vieja)
        self.assertIsNone(ultimas["Aceros del Norte"])
        self.assertContains(r, reverse("comercial:cotizacion_detalle", args=[nueva.pk]))
        self.assertContains(r, "2,320.00")
        self.assertContains(r, "Sin cotizaciones")

    def test_ventas_solo_ve_como_ultima_una_suya(self):
        bomba = fabrica.producto("00-1030-55", precio="1000")
        vendedor = self.usuario("ventas", "vende@prueba.mx")
        mia = comercial.guardar_cotizacion(None, vendedor, razon_social=self.coe,
                                           datos={"cliente": self.gdl, "fecha": date(2026, 9, 1)},
                                           partidas=[{"producto": bomba, "cantidad": 1}])  # fmt: skip
        ajena = comercial.guardar_cotizacion(None, self.dir, razon_social=self.coe,
                                             datos={"cliente": self.gdl, "fecha": date(2026, 10, 15)},
                                             partidas=[{"producto": bomba, "cantidad": 5}])  # fmt: skip
        self.client.force_login(vendedor)
        r = self.client.get(reverse("catalogos:clientes"))
        self.assertEqual({c.nombre: c.ultima for c in r.context["clientes"]}["Lácteos del Bajío"], mia)
        self.assertNotContains(r, reverse("comercial:cotizacion_detalle", args=[ajena.pk]))


class Proveedores(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.leon = s.crear_proveedor(self.dir, {"nombre": "Sellos del Centro"})
        self.cdmx = s.crear_proveedor(self.dir, {"nombre": "Motores Capital"})
        direccion(self.leon, self.dir, "León")
        direccion(self.cdmx, self.dir, "Benito Juárez")
        self.client.force_login(self.usuario("compras"))

    def test_columna_filtro_y_excel(self):
        r = self.client.get(reverse("catalogos:proveedores"))
        self.assertContains(r, '<th scope="col">Ciudad</th>')
        self.assertEqual(r.context["ciudades"], ["Benito Juárez", "León"])
        r = self.client.get(reverse("catalogos:proveedores"), {"ciudad": "León"})
        self.assertEqual([c.nombre for c, _, _ in r.context["filas"]], ["Sellos del Centro"])
        filas = hoja(self.client.get(reverse("catalogos:proveedores"), {"exportar": "1"}))
        encabezado = next(f for f in filas if "Ciudad" in f)
        ciudades = {f[encabezado.index("Ciudad")] for f in filas[filas.index(encabezado) + 1:]}
        self.assertLessEqual({"León", "Benito Juárez"}, ciudades)


class Productos(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.prod = fabrica.producto("SELLO-1", precio="100", costo="60")
        FichaProducto.objects.update_or_create(producto=self.prod, defaults={"familia": "sello"})

    def editar(self, **extra):
        datos = {"codigo": "SELLO-1", "nombre": "Sello mecánico", "unidad_texto": "PZA", "moneda": "MXN",
                 "precio": "100", "activo": "on", "ficha-familia": "sello", "ficha-moneda_costo": "MXN"}  # fmt: skip
        return self.client.post(reverse("catalogos:producto_editar", args=[self.prod.pk]), {**datos, **extra})

    def test_columna_moneda_solo_para_quien_ve_precios(self):
        self.prod.moneda = "USD"
        self.prod.save()
        self.entrar("direccion")
        r = self.client.get(reverse("catalogos:productos"))
        self.assertContains(r, '<th scope="col">Moneda</th>')
        self.assertContains(r, '<td data-etiqueta="Moneda">USD</td>')
        self.client.force_login(self.usuario("taller"))
        self.assertNotContains(self.client.get(reverse("catalogos:productos")), '<th scope="col">Moneda</th>')

    def test_las_familias_salen_del_catalogo(self):
        Familia.objects.create(nombre="Cople flexible")
        Familia.objects.filter(clave="motor").update(activa=False)
        self.entrar("direccion")
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        opciones = dict(r.context["ficha_form"].fields["familia"].choices)
        self.assertEqual(opciones["cople_flexible"], "Cople flexible")
        self.assertNotIn("motor", opciones)
        self.assertEqual(self.editar(**{"ficha-familia": "cople_flexible"}).status_code, 302)
        self.assertEqual(FichaProducto.objects.get(producto=self.prod).familia, "cople_flexible")
        r = self.client.get(reverse("catalogos:productos"), {"familia": "cople_flexible"})
        self.assertEqual([p.codigo for p, *_ in r.context["filas"]], ["SELLO-1"])
        self.assertContains(r, "Cople flexible")

    def test_la_familia_inactiva_del_producto_se_conserva_al_guardar(self):
        Familia.objects.filter(clave="sello").update(activa=False)
        self.entrar("direccion")
        self.assertEqual(self.editar(nombre="Sello doble").status_code, 302)
        self.assertEqual(FichaProducto.objects.get(producto=self.prod).familia, "sello")

    def test_subir_la_foto_no_borra_lo_que_se_estaba_editando(self):
        """Punto de revisión: la foto viaja en el mismo guardado que el resto de la ficha (clave incluida)."""
        self.entrar("direccion")
        r = self.editar(codigo="SELLO-2", nombre="Sello doble", precio="250", **{"ficha-imagen": png(),
                                                                                "ficha-linea": "SELLOS"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.prod.refresh_from_db()
        ficha = FichaProducto.objects.get(producto=self.prod)
        self.assertEqual((self.prod.codigo, self.prod.nombre, str(self.prod.precio.normalize())),
                         ("SELLO-2", "Sello doble", "2.5E+2"))  # fmt: skip
        self.assertEqual(ficha.linea, "SELLOS")
        self.assertTrue(ficha.imagen.name.startswith("productos/"))

    def test_con_un_error_la_pantalla_vuelve_con_lo_escrito(self):
        """Si algo no valida al subir la foto, lo capturado sigue en el formulario: nada regresa a lo guardado."""
        self.entrar("direccion")
        r = self.editar(codigo="SELLO-2", nombre="", precio="250", **{"ficha-imagen": png(), "ficha-linea": "SELLOS"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.context["form"]["codigo"].value(), "SELLO-2")
        self.assertEqual(r.context["form"]["precio"].value(), "250")
        self.assertEqual(r.context["ficha_form"]["linea"].value(), "SELLOS")
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.codigo, "SELLO-1")
