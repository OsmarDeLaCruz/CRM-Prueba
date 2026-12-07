"""Varias ubicaciones por producto (anaquel y nivel) con una nota libre: alta desde la ficha, lo que se ve en el
inventario, el Excel y la bandeja de surtido, y la migración que conserva la ubicación única de antes."""

from io import BytesIO

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook

from almacen import servicios as s
from almacen.models import FichaProducto, UbicacionProducto
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion


class Ubicaciones(Base):
    def setUp(self):
        self.u = self.usuario("direccion", "dir@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.p = fabrica.producto("00-1030-55", existencia=5)
        self.a1 = s.guardar_ubicacion({"almacen": fabrica.almacen(), "clave": "A1"})
        self.a3 = s.guardar_ubicacion({"almacen": fabrica.almacen(), "clave": "A3"})
        self.client.force_login(self.u)

    def editar(self, **extra):
        datos = {"codigo": self.p.codigo, "nombre": "Bomba grande", "unidad_texto": "PZA", "moneda": "MXN", "precio": "10", "activo": "on",
                 "ficha-moneda_costo": "MXN", **extra}  # fmt: skip
        return self.client.post(reverse("catalogos:producto_editar", args=[self.p.pk]), datos)

    def test_ficha_con_varias_ubicaciones_y_nota(self):
        r = self.editar(**{"ficha-ubicacion_0": self.a1.pk, "ficha-nivel_0": "2", "ficha-ubicacion_1": self.a3.pk,
                           "ficha-nota_ubicacion": "Motor en patio"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        ficha = FichaProducto.objects.get(producto=self.p)
        self.assertEqual(ficha.ubicaciones_texto(), "CEN-A1 nivel 2 · CEN-A3 · Motor en patio")
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.p.pk]))
        self.assertContains(r, "CEN-A1 nivel 2")
        self.assertContains(r, "Motor en patio")
        # La edición muestra las que tiene más un renglón libre, y quitar una la quita.
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.p.pk]))
        self.assertEqual(r.context["ficha_form"].n_visibles, 3)
        self.editar(**{"ficha-ubicacion_0": self.a3.pk})
        self.assertEqual([str(u) for u in ficha.ubicaciones.all()], ["CEN-A3"])

    def test_nivel_sin_ubicacion_o_repetida_no_se_guarda(self):
        r = self.editar(**{"ficha-nivel_0": "2"})
        self.assertEqual(r.status_code, 422)
        r = self.editar(**{"ficha-ubicacion_0": self.a1.pk, "ficha-ubicacion_1": self.a1.pk})
        self.assertEqual(r.status_code, 422)

    def test_inventario_filtra_sin_duplicar_y_exporta(self):
        ficha = FichaProducto.objects.create(producto=self.p, nota_ubicacion="Base en patio")
        s.fijar_ubicaciones(ficha, [(self.a1, "1"), (self.a3, "")], self.u)
        r = self.client.get(reverse("almacen:inventario") + f"?ubicacion={self.a3.pk}")
        fila = r.context["pagina"][0]
        self.assertEqual((fila.codigo, fila.existencia), ("00-1030-55", 5))  # dos ubicaciones, sin sumar doble
        self.assertIn("CEN-A1 nivel 1 · CEN-A3", fila.fila["ubicacion"])
        r = self.client.get(reverse("almacen:inventario") + "?exportar=xlsx")
        texto = " ".join(str(c.value) for f in load_workbook(BytesIO(r.content)).active.iter_rows() for c in f)
        self.assertIn("CEN-A1 nivel 1 · CEN-A3 · Base en patio", texto)

    def test_bandeja_muestra_donde_surtir(self):
        ficha = FichaProducto.objects.create(producto=self.p)
        s.fijar_ubicaciones(ficha, [(self.a1, "3")], self.u)
        ot = operacion.crear_ot(self.u, razon_social=self.coe, datos={"cliente": fabrica.cliente(), "descripcion": "x"})
        operacion.agregar_material(ot, self.u, cantidad=1, producto=self.p, solicitado_almacen=True)
        r = self.client.get(reverse("almacen:inventario") + "?pestana=material")
        self.assertEqual(r.context["materiales"][0].ubicacion, "CEN-A1 nivel 3")
        self.assertContains(r, "CEN-A1 nivel 3")


class Migracion(TransactionTestCase):
    """La ubicación única de antes queda como la primera (principal) de cada producto."""

    antes = [("almacen", "0003_initial")]
    despues = [("almacen", "0004_varias_ubicaciones_por_producto")]

    def tearDown(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_conserva_la_ubicacion(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.antes)
        viejas = executor.loader.project_state(self.antes).apps
        Almacen = viejas.get_model("djangom_inventario", "Almacen")
        almacen = Almacen.objects.create(nombre="Central", clave="CEN")
        ubicacion = viejas.get_model("almacen", "Ubicacion").objects.create(almacen=almacen, clave="A2")
        producto = viejas.get_model("djangom_catalogo", "Producto").objects.create(codigo="X-1", nombre="X")
        viejas.get_model("almacen", "FichaProducto").objects.create(producto_id=producto.pk, ubicacion=ubicacion)
        executor = MigrationExecutor(connection)
        executor.migrate(self.despues)
        nuevas = executor.loader.project_state(self.despues).apps
        fila = nuevas.get_model("almacen", "UbicacionProducto").objects.get()
        self.assertEqual((fila.ficha_id, fila.ubicacion_id, fila.orden), (producto.pk, ubicacion.pk, 0))
        self.assertEqual(UbicacionProducto.objects.count(), 1)
