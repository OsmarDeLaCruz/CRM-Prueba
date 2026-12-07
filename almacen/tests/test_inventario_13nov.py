"""Acuerdos de la reunión del 13 de noviembre en inventario y productos: ubicaciones (anaquel por defecto, nivel libre),
ajuste manual sin costo, alerta de existencia mínima y alta de productos por el almacenista."""

from decimal import Decimal as D

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse
from djangom.inventario import servicios as inventario

from almacen import servicios as s
from almacen.models import FichaProducto, Ubicacion
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class UbicacionDelProducto(Base):
    """Decisión del 16 nov: la ubicación es «Anaquel» por defecto (con opción de añadir otra) y el nivel es texto libre."""

    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.almacen = s.almacen_de(self.coe)
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.client.force_login(self.dir)
        self.p = fabrica.producto("00-1030-55", precio="100", costo="60")

    def editar(self, **extra):
        datos = {"codigo": "00-1030-55", "nombre": self.p.nombre, "unidad_texto": "PZA", "moneda": "MXN", "precio": "100",
                 "activo": "on", "ficha-moneda_costo": "MXN"}  # fmt: skip
        return self.client.post(reverse("catalogos:producto_editar", args=[self.p.pk]), {**datos, **extra})

    def ubicaciones(self):
        return [(str(u.ubicacion), u.nivel) for u in FichaProducto.objects.get(producto=self.p).ubicaciones.all()]

    def test_la_pantalla_ofrece_anaquel_por_defecto_y_la_opcion_de_anadir(self):
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.p.pk]))
        campo = r.context["ficha_form"]["ubicacion_0"]
        self.assertEqual(campo.value(), "anaquel")
        valores = [v for v, _ in campo.field.choices]
        self.assertEqual((valores[0], valores[-2:]), ("anaquel", ["nueva", ""]))
        self.assertContains(r, "Añadir ubicación…")
        self.assertContains(r, "data-co-anadir-ubicacion")
        self.assertEqual(r.context["ficha_form"]["nivel_0"].field.widget.input_type, "text")

    def test_el_nivel_es_texto_libre(self):
        self.assertEqual(self.editar(**{"ficha-ubicacion_0": "anaquel", "ficha-nivel_0": "A-3, nivel alto"}).status_code, 302)
        self.assertEqual(self.ubicaciones(), [("Anaquel", "A-3, nivel alto")])
        self.assertEqual(Ubicacion.objects.get().clave, "ANAQUEL")

    def test_un_renglon_con_solo_anaquel_y_sin_nivel_no_se_guarda(self):
        self.assertEqual(self.editar(**{"ficha-ubicacion_0": "anaquel", "ficha-nivel_0": ""}).status_code, 302)
        self.assertEqual(self.ubicaciones(), [])
        self.assertFalse(Ubicacion.objects.exists())

    def test_una_ubicacion_nueva_se_crea_en_el_almacen_de_la_empresa(self):
        r = self.editar(**{"ficha-ubicacion_0": "nueva", "ficha-ubicacion_nueva_0": "Pasillo2", "ficha-nivel_0": "bajo"})
        self.assertEqual(r.status_code, 302)
        nueva = Ubicacion.objects.get(clave="PASILLO2")
        self.assertEqual((nueva.almacen, nueva.activa), (self.almacen, True))
        self.assertEqual(self.ubicaciones(), [("CEN-PASILLO2", "bajo")])
        # Ya existe: la ofrece la lista de los demás productos.
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.p.pk]))
        self.assertIn("CEN-PASILLO2", [e for _, e in r.context["ficha_form"]["ubicacion_1"].field.choices])

    def test_una_ubicacion_nueva_pide_su_nombre(self):
        r = self.editar(**{"ficha-ubicacion_0": "nueva", "ficha-ubicacion_nueva_0": "", "ficha-nivel_0": "2"})
        self.assertContains(r, "Escribe cómo se llama la ubicación nueva.", status_code=422)

    def test_se_pueden_anadir_varias_ubicaciones(self):
        self.editar(**{"ficha-ubicacion_0": "anaquel", "ficha-nivel_0": "1", "ficha-ubicacion_1": "nueva",
                       "ficha-ubicacion_nueva_1": "Bodega", "ficha-nivel_1": "patio"})  # fmt: skip
        self.assertEqual(self.ubicaciones(), [("Anaquel", "1"), ("CEN-BODEGA", "patio")])
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.p.pk]))
        self.assertEqual(r.context["ficha_form"].n_visibles, 3)
        self.assertEqual(r.context["ficha_form"]["ubicacion_0"].value(), "anaquel")

    def test_un_nivel_sin_ubicacion_o_repetido_no_entra(self):
        r = self.editar(**{"ficha-ubicacion_0": "", "ficha-nivel_0": "2"})
        self.assertContains(r, "Elige la ubicación de ese nivel.", status_code=422)
        r = self.editar(**{"ficha-ubicacion_0": "anaquel", "ficha-nivel_0": "2", "ficha-ubicacion_1": "anaquel",
                           "ficha-nivel_1": "2"})  # fmt: skip
        self.assertContains(r, "Esa ubicación y nivel ya están arriba.", status_code=422)

    def test_el_catalogo_de_ubicaciones_ya_no_pide_niveles(self):
        r = self.client.post(reverse("almacen:ubicaciones"), {"almacen": self.almacen.pk, "clave": "c2", "activa": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertNotContains(self.client.get(reverse("almacen:ubicaciones")), 'data-etiqueta="Niveles"')

    def test_el_detalle_y_el_inventario_muestran_la_ubicacion(self):
        self.editar(**{"ficha-ubicacion_0": "anaquel", "ficha-nivel_0": "A-3 alto"})
        self.assertContains(self.client.get(reverse("catalogos:producto_detalle", args=[self.p.pk])), "Anaquel nivel A-3 alto")


class AjusteSinCosto(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.almacenista = self.entrar("almacen")
        self.p = fabrica.producto("00-1030-55", precio="100", costo="60", existencia=5)

    def datos(self, **extra):
        return {"producto": "00-1030-55", "empresa": self.coe.pk, "modo": "diferencia", "cantidad": "3",
                "motivo": "Conteo cíclico", **extra}  # fmt: skip

    def test_el_formulario_ya_no_pide_costo(self):
        r = self.client.get(reverse("almacen:ajuste"))
        self.assertNotIn("costo", r.context["form"].fields)
        self.assertNotContains(r, "Costo unitario")

    def test_una_entrada_toma_el_costo_conocido_del_producto(self):
        r = self.client.post(reverse("almacen:ajuste"), self.datos())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(inventario.existencia(self.p), D("8"))

    def test_sin_costo_conocido_avisa_con_un_texto_que_el_almacenista_entiende(self):
        sin_costo = fabrica.producto("00-2000-01", precio="100", costo="0", existencia=0)
        r = self.client.post(reverse("almacen:ajuste"), self.datos(producto=sin_costo.codigo))
        self.assertContains(r, "no tiene costo conocido: pide que lo capturen en su ficha", status_code=422)

    def test_restar_nunca_pidio_costo(self):
        self.assertEqual(self.client.post(reverse("almacen:ajuste"), self.datos(cantidad="-2")).status_code, 302)
        self.assertEqual(inventario.existencia(self.p), D("3"))


class ExistenciaMinima(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.entrar("almacen")
        self.p = fabrica.producto("00-1030-55", precio="100", costo="60", existencia=50)

    def test_con_menos_del_minimo_se_marca_para_comprar(self):
        s.fijar_minimo(self.p, 100)
        r = self.client.get(reverse("almacen:inventario"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-tono="aviso">Bajo mínimo</span>')
        self.assertEqual(r.context["cifras"]["bajo_minimo"], 1)
        filtrada = self.client.get(reverse("almacen:inventario"), {"modo": "bajo_minimo"})
        self.assertContains(filtrada, "00-1030-55")

    def test_con_el_minimo_cubierto_no_se_marca(self):
        s.fijar_minimo(self.p, 50)
        self.assertNotContains(self.client.get(reverse("almacen:inventario")), 'data-tono="aviso">Bajo mínimo</span>')

    def test_sin_minimo_nunca_se_marca(self):
        self.assertNotContains(self.client.get(reverse("almacen:inventario")), 'data-tono="aviso">Bajo mínimo</span>')


class AltaDeProductoPorAlmacen(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.entrar("almacen")

    def test_el_almacenista_da_de_alta_un_producto_con_su_clave_y_foto(self):
        from nucleo.tests.test_reunion_6nov import png

        r = self.client.post(reverse("catalogos:producto_nuevo"), {
            "codigo": "NP-1001", "nombre": "Sello mecánico", "unidad_texto": "PZA", "moneda": "MXN", "precio": "0",
            "activo": "on", "ficha-moneda_costo": "MXN", "ficha-imagen": png("sello.png"),
            "ficha-ubicacion_0": "", "ficha-nivel_0": ""})  # fmt: skip
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        ficha = FichaProducto.objects.get(producto__codigo="NP-1001")
        self.assertTrue(ficha.imagen.name.startswith("productos/"))


class QuitarUbicacionesViejas(TransactionTestCase):
    """Decisión del 16 nov: las ubicaciones de antes (CEN-A1…) ya no se usan; lo que estaba en ellas pasa a «Anaquel»."""

    antes = [("almacen", "0009_sin_niveles_de_ubicacion")]
    despues = [("almacen", "0010_quita_ubicaciones_viejas")]

    def tearDown(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_pasan_a_anaquel_con_su_nivel_sin_duplicar_y_se_borran(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.antes)
        viejas = executor.loader.project_state(self.antes).apps
        almacen = viejas.get_model("djangom_inventario", "Almacen").objects.create(nombre="Central", clave="CEN")
        Ubicacion_ = viejas.get_model("almacen", "Ubicacion")
        a1 = Ubicacion_.objects.create(almacen=almacen, clave="A1")
        a3 = Ubicacion_.objects.create(almacen=almacen, clave="A3")
        anaquel = Ubicacion_.objects.create(almacen=almacen, clave="ANAQUEL")
        Producto_ = viejas.get_model("djangom_catalogo", "Producto")
        Ficha_ = viejas.get_model("almacen", "FichaProducto")
        Fila_ = viejas.get_model("almacen", "UbicacionProducto")
        uno, dos = Producto_.objects.create(codigo="X-1", nombre="X"), Producto_.objects.create(codigo="X-2", nombre="Y")
        f1, f2 = Ficha_.objects.create(producto_id=uno.pk), Ficha_.objects.create(producto_id=dos.pk)
        Fila_.objects.create(ficha=f1, ubicacion=a1, nivel="2", orden=0)
        Fila_.objects.create(ficha=f1, ubicacion=a3, nivel="2", orden=1)  # mismo anaquel y nivel: no se duplica
        Fila_.objects.create(ficha=f2, ubicacion=a3, nivel="4", orden=0)
        Fila_.objects.create(ficha=f2, ubicacion=anaquel, nivel="1", orden=1)
        executor = MigrationExecutor(connection)
        executor.migrate(self.despues)
        nuevas = executor.loader.project_state(self.despues).apps
        self.assertEqual(list(nuevas.get_model("almacen", "Ubicacion").objects.values_list("clave", flat=True)), ["ANAQUEL"])
        filas = nuevas.get_model("almacen", "UbicacionProducto").objects.order_by("ficha_id", "orden")
        self.assertEqual([(f.ficha_id, f.nivel) for f in filas], [(f1.pk, "2"), (f2.pk, "4"), (f2.pk, "1")])

    def test_la_demo_ya_no_crea_ubicaciones_aparte_de_anaquel(self):
        from pathlib import Path

        import nucleo.demo as demo

        fuente = Path(demo.__file__).read_text(encoding="utf-8")
        self.assertNotIn('clave=f"A{n}"', fuente)
        self.assertIn("ubicacion_anaquel(central)", fuente)
