"""djangom.inventario: pantallas, permisos, exportar e importar existencias iniciales.

Los servicios y los casos dorados del costo están en tests/test_inventario.py; la concurrencia, en
tests/test_inventario_hilos.py.
"""

import io
from decimal import Decimal

import openpyxl
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from djangom import permisos
from djangom.catalogo.models import Categoria, Producto
from djangom.inventario import servicios
from djangom.inventario.models import Almacen, Conteo, Existencia, Movimiento
from djangom.permisos import registro
from tests.busqueda_base import BusquedaNormalizada

D = Decimal
User = get_user_model()
FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}


def url(nombre, *args):
    return reverse(f"djangom_inventario:{nombre}", args=args)


def libro(filas, encabezados) -> bytes:
    wb = openpyxl.Workbook()
    hoja = wb.active
    hoja.append(encabezados)
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


def leer_xlsx(respuesta) -> list[tuple]:
    hoja = openpyxl.load_workbook(io.BytesIO(respuesta.content)).active
    return [tuple(c for c in fila) for fila in hoja.iter_rows(values_only=True)]


@override_settings(ROOT_URLCONF="tests.inventario_urls", LOGIN_URL="/entrar/")
class Base(TestCase):
    """Roles: consulta (ver), almacenista (editar) y jefe (administrar)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("inventario", "Inventario")
        permisos.registrar_modulo("catalogo", "Catálogo")
        permisos.registrar_rol("consulta", "Consulta", {"inventario": "ver"})
        permisos.registrar_rol("almacenista", "Almacenista", {"inventario": "editar", "catalogo": "ver"})
        permisos.registrar_rol("jefe", "Jefatura", {"inventario": "administrar", "catalogo": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.consulta = cls.usuario("consulta", "consulta")
        cls.almacenista = cls.usuario("almacenista", "almacenista")
        cls.jefe = cls.usuario("jefe", "jefe")
        cls.central = Almacen.objects.create(nombre="Central", clave="CEN", por_defecto=True)
        cls.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        cls.ferreteria = Categoria.objects.create(nombre="Ferretería")
        cls.tornillo = Producto.objects.create(
            codigo="TOR-1", nombre="Tornillo", categoria=cls.ferreteria, costo=D("2"), extra={"inventario_minimo": 20}
        )
        cls.tuerca = Producto.objects.create(codigo="TUE-1", nombre="Tuerca")
        cls.servicio = Producto.objects.create(
            codigo="SRV-1", nombre="Instalación", tipo="servicio", inventariable=False
        )

    @classmethod
    def usuario(cls, nombre, rol=None):
        u = User.objects.create_user(nombre, first_name=nombre.capitalize())
        if rol:
            permisos.asignar_rol(u, rol)
        return u

    def entrar(self, usuario):
        self.client.force_login(usuario)


class PermisosTests(Base):
    def test_sin_sesion_y_sin_rol(self):
        r = self.client.get(url("existencias"))
        self.assertEqual(r.status_code, 302)
        self.entrar(self.usuario("nadie"))
        self.assertEqual(self.client.get(url("existencias")).status_code, 403)

    def test_consulta_ve_pero_no_mueve(self):
        self.entrar(self.consulta)
        r = self.client.get(url("existencias"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, url("movimiento_nuevo", "entrada"))
        datos = {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": "1", "costo": "1"}
        self.assertEqual(self.client.post(url("movimiento_nuevo", "entrada"), datos).status_code, 403)
        self.assertEqual(self.client.get(url("importar")).status_code, 403)
        self.assertFalse(Movimiento.objects.exists())

    def test_revertir_aplicar_y_almacenes_son_de_administrar(self):
        mov = servicios.entrada(self.tornillo, self.central, 5, 1)
        self.entrar(self.almacenista)
        self.assertEqual(self.client.post(url("movimiento_revertir", mov.pk), {"motivo": "x"}).status_code, 403)
        self.assertEqual(self.client.get(url("almacen_editar", self.central.pk)).status_code, 403)
        self.assertEqual(self.client.post(url("almacenes"), {"nombre": "X", "clave": "X"}).status_code, 403)
        conteo = servicios.crear_conteo(self.central)
        self.assertEqual(self.client.post(url("conteo_aplicar", conteo.pk)).status_code, 403)


class ExistenciasTests(Base):
    def setUp(self):
        servicios.entrada(self.tornillo, self.central, 10, D("2"))
        servicios.entrada(self.tornillo, self.tienda, 5, D("3"))
        servicios.entrada(self.tuerca, self.central, 4, D("1.5"))
        servicios.reservar(self.tuerca, self.central, 1, referencia=self.ferreteria)
        self.entrar(self.consulta)

    def test_todos_los_almacenes(self):
        r = self.client.get(url("existencias"))
        self.assertContains(r, "TOR-1")
        self.assertNotContains(r, "SRV-1")
        filas = {p.codigo: p for p in r.context["pagina"]}
        self.assertEqual(
            (filas["TOR-1"].existencia, filas["TOR-1"].valor, filas["TOR-1"].promedio), (15, D("35.00"), D("2.3333"))
        )
        self.assertEqual((filas["TUE-1"].apartado, filas["TUE-1"].disponible), (1, 3))
        self.assertTrue(filas["TOR-1"].bajo_minimo)
        self.assertEqual(r.context["valor_total"], D("41.00"))
        self.assertEqual(r.context["bajo_minimo"], 1)

    def test_filtros(self):
        r = self.client.get(url("existencias"), {"almacen": self.tienda.pk})
        self.assertEqual([(p.codigo, p.existencia) for p in r.context["pagina"]], [("TOR-1", 5), ("TUE-1", 0)])
        r = self.client.get(url("existencias"), {"estado": "bajo_minimo"})
        self.assertEqual([p.codigo for p in r.context["pagina"]], ["TOR-1"])
        r = self.client.get(url("existencias"), {"estado": "apartados"})
        self.assertEqual([p.codigo for p in r.context["pagina"]], ["TUE-1"])
        r = self.client.get(url("existencias"), {"categoria": self.ferreteria.pk, "q": "tornillo"})
        self.assertEqual([p.codigo for p in r.context["pagina"]], ["TOR-1"])
        r = self.client.get(url("existencias"), {"q": "nada"})
        self.assertContains(r, "Sin resultados")

    def test_archivado_con_existencia_sigue_saliendo(self):
        Producto.objects.filter(pk=self.tuerca.pk).update(activo=False)
        self.assertContains(self.client.get(url("existencias")), "TUE-1")
        servicios.salida(self.tuerca, self.central, 3)
        servicios.liberar(self.ferreteria)
        servicios.salida(self.tuerca, self.central, 1)
        self.assertNotContains(self.client.get(url("existencias")), "TUE-1")

    def test_exportar(self):
        r = self.client.get(url("existencias"), {"almacen": self.central.pk, "exportar": "xlsx"})
        self.assertEqual(r.status_code, 200)
        filas = leer_xlsx(r)
        self.assertTrue(any(f[:2] == ("TOR-1", "Tornillo") and f[4] == 10 for f in filas))


class KardexTests(Base):
    def test_kardex_y_exportar(self):
        servicios.entrada(self.tornillo, self.central, 10, D("2"), motivo="Compra inicial")
        salida = servicios.salida(self.tornillo, self.central, 3)
        servicios.revertir(salida, self.jefe, "Devolución")
        self.entrar(self.consulta)
        r = self.client.get(url("kardex", self.tornillo.pk), {"almacen": self.central.pk})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([m.saldo for m in r.context["renglones"]], [10, 7, 10])
        self.assertEqual(r.context["final"], 10)
        self.assertContains(r, "Revertido")
        self.assertContains(r, "Compra inicial")
        r = self.client.get(url("kardex", self.tornillo.pk), {"exportar": "xlsx"})
        filas = leer_xlsx(r)
        self.assertTrue(any(f[1] == "Saldo inicial" for f in filas))
        self.assertTrue(any(f[1] == salida.folio and f[6] == 3 for f in filas))

    def test_no_inventariable_404(self):
        self.entrar(self.consulta)
        self.assertEqual(self.client.get(url("kardex", self.servicio.pk)).status_code, 404)


class MovimientosTests(Base):
    def test_alta_de_cada_tipo(self):
        self.entrar(self.almacenista)
        r = self.client.post(
            url("movimiento_nuevo", "entrada"),
            {"producto": "tor-1", "almacen": self.central.pk, "cantidad": "10", "costo": "2.5"},
        )
        self.assertRedirects(r, url("kardex", self.tornillo.pk), fetch_redirect_response=False)
        self.client.post(
            url("movimiento_nuevo", "salida"), {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": "2"}
        )
        self.client.post(
            url("movimiento_nuevo", "traspaso"),
            {"producto": "TOR-1", "origen": self.central.pk, "destino": self.tienda.pk, "cantidad": "3"},
        )
        self.client.post(
            url("movimiento_nuevo", "ajuste"),
            {"producto": "TOR-1", "almacen": self.tienda.pk, "cantidad": "-1", "motivo": "Rota"},
        )
        self.assertEqual(
            list(Movimiento.objects.values_list("tipo", flat=True)), ["entrada", "salida", "traspaso", "ajuste"]
        )
        self.assertEqual(servicios.existencia(self.tornillo, self.central), 5)
        self.assertEqual(servicios.existencia(self.tornillo, self.tienda), 2)
        self.assertEqual(Movimiento.objects.first().usuario, self.almacenista)

    def test_errores(self):
        self.entrar(self.almacenista)
        r = self.client.post(
            url("movimiento_nuevo", "salida"), {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": "2"}
        )
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "No alcanza", status_code=422)
        r = self.client.post(
            url("movimiento_nuevo", "entrada"),
            {"producto": "SRV-1", "almacen": self.central.pk, "cantidad": "1", "costo": "1"},
            **FETCH,
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("no es inventariable", r.json()["errores"]["producto"][0])
        r = self.client.post(
            url("movimiento_nuevo", "traspaso"),
            {"producto": "TOR-1", "origen": self.central.pk, "destino": self.central.pk, "cantidad": "1"},
            **FETCH,
        )
        self.assertIn("destino", r.json()["errores"])
        r = self.client.post(
            url("movimiento_nuevo", "ajuste"),
            {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": "1.00001"},
            **FETCH,
        )
        self.assertEqual(set(r.json()["errores"]), {"cantidad", "motivo"})
        for cantidad in ("1e30", "1e40", "Infinity"):
            with self.subTest(cantidad=cantidad):
                r = self.client.post(
                    url("movimiento_nuevo", "entrada"),
                    {"producto": "TOR-1", "almacen": self.central.pk, "cantidad": cantidad, "costo": "1"},
                    **FETCH,
                )
                self.assertEqual(r.status_code, 400)
                self.assertIn("cantidad", r.json()["errores"])
        self.assertEqual(self.client.get(url("movimiento_nuevo", "regalo")).status_code, 404)
        self.assertFalse(Movimiento.objects.exists())

    def test_formulario_con_producto_y_autocompletar(self):
        self.entrar(self.almacenista)
        r = self.client.get(url("movimiento_nuevo", "entrada"), {"producto": "TOR-1"})
        self.assertContains(r, 'value="TOR-1"')
        self.assertContains(r, f'data-dm-inv-buscar="{reverse("djangom_catalogo:buscar")}"')
        self.assertContains(r, "data-dm-inv-producto")

    def test_revertir(self):
        mov = servicios.entrada(self.tornillo, self.central, 5, 1)
        self.entrar(self.jefe)
        r = self.client.get(url("movimiento", mov.pk))
        self.assertContains(r, "data-confirmar")
        r = self.client.post(url("movimiento_revertir", mov.pk), {"motivo": ""}, **FETCH)
        self.assertEqual(r.status_code, 400)
        r = self.client.post(url("movimiento_revertir", mov.pk), {"motivo": "Duplicada"})
        self.assertRedirects(r, url("kardex", self.tornillo.pk), fetch_redirect_response=False)
        self.assertEqual(servicios.existencia(self.tornillo), 0)
        r = self.client.post(url("movimiento_revertir", mov.pk), {"motivo": "Otra"}, **FETCH)
        self.assertIn("ya se revirtió", r.json()["error"])
        self.assertContains(self.client.get(url("movimiento", mov.pk)), "Revertido con")

    def test_lo_de_otro_documento_no_se_revierte_aqui(self):
        """Revisión de corrección: la entrada de una recepción o la salida de una entrega se revertían desde aquí y
        dejaban el documento registrado sin sus piezas. La pantalla no ofrece el botón y el servicio lo rechaza."""
        from unittest import mock

        aviso = "es de la recepción 1: revierte la recepción desde compras."
        mov = servicios.entrada(self.tornillo, self.central, 5, 1, referencia=self.ferreteria)
        self.entrar(self.jefe)
        with mock.patch.dict(servicios.DOCUMENTOS, {"djangom_catalogo.categoria": lambda m: aviso}):
            r = self.client.get(url("movimiento", mov.pk))
            self.assertNotContains(r, "data-confirmar")
            self.assertContains(r, "revierte la recepción desde compras")
            r = self.client.post(url("movimiento_revertir", mov.pk), {"motivo": "Duplicada"}, **FETCH)
            self.assertEqual(r.json()["error"], f"{mov.folio} {aviso}")
        self.assertEqual(servicios.existencia(self.tornillo), 5)


class AlmacenesTests(Base):
    def test_alta_y_edicion(self):
        self.entrar(self.jefe)
        self.assertContains(self.client.get(url("almacenes")), "Central")
        r = self.client.post(
            url("almacenes"), {"nombre": "Bodega", "clave": "bod", "activo": "on", "por_defecto": "on"}
        )
        self.assertEqual(r.status_code, 302)
        bodega = Almacen.objects.get(clave="BOD")
        self.assertTrue(bodega.por_defecto)
        self.assertFalse(Almacen.objects.get(pk=self.central.pk).por_defecto)
        r = self.client.post(url("almacenes"), {"nombre": "Otra", "clave": "BOD", "activo": "on"}, **FETCH)
        self.assertIn("clave", r.json()["errores"])
        servicios.entrada(self.tornillo, self.tienda, 1, 1)
        r = self.client.post(url("almacen_editar", self.tienda.pk), {"nombre": "Tienda", "clave": "T1"}, **FETCH)
        self.assertIn("Tiene existencias", r.json()["errores"]["activo"][0])


class ConteoVistasTests(Base):
    def test_ciclo_completo(self):
        servicios.entrada(self.tornillo, self.central, 10, D("2"))
        self.entrar(self.almacenista)
        r = self.client.post(url("conteos"), {"almacen": self.central.pk, "categoria": "", "notas": ""})
        conteo = Conteo.objects.get()
        self.assertRedirects(r, url("conteo", conteo.pk), fetch_redirect_response=False)
        r = self.client.get(url("conteo", conteo.pk))
        self.assertContains(r, "data-dm-inv-hoja")
        partidas = {p.producto.codigo: p.pk for p in conteo.partidas.select_related("producto")}
        r = self.client.post(
            url("conteo", conteo.pk), {f"contado-{partidas['TOR-1']}": "8", f"contado-{partidas['TUE-1']}": ""}
        )
        self.assertEqual(r.status_code, 302)
        r = self.client.get(url("conteo", conteo.pk), {"ver": "diferencias"})
        self.assertEqual([p.producto.codigo for p in r.context["pagina"]], ["TOR-1"])
        self.assertNotContains(r, url("conteo_aplicar", conteo.pk))
        self.entrar(self.jefe)
        r = self.client.post(url("conteo_aplicar", conteo.pk))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(servicios.existencia(self.tornillo), 8)
        r = self.client.get(url("conteo", conteo.pk))
        self.assertNotContains(r, "data-dm-inv-hoja")
        self.assertContains(r, "Aplicado")

    def test_captura_invalida(self):
        conteo = servicios.crear_conteo(self.central)
        partida = conteo.partidas.first()
        self.entrar(self.almacenista)
        r = self.client.post(url("conteo", conteo.pk), {f"contado-{partida.pk}": "-2"}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("negativo", r.json()["error"])

    def test_cancelar(self):
        conteo = servicios.crear_conteo(self.central)
        self.entrar(self.jefe)
        self.client.post(url("conteo_cancelar", conteo.pk))
        self.assertEqual(Conteo.objects.get().estado, "cancelado")


class ImportarTests(Base):
    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def subir(self, filas, encabezados=("Código", "Almacén", "Cantidad", "Costo unitario")):
        archivo = SimpleUploadedFile("existencias.xlsx", libro(filas, encabezados), content_type=self.XLSX)
        return self.client.post(url("importar"), {"archivo": archivo})

    def test_carga_inicial(self):
        self.entrar(self.almacenista)
        r = self.subir([("tor-1", "CEN", 10, 2.5), ("TUE-1", "", 4, None), ("TOR-1", "Tienda", 3, 4)])
        self.assertEqual(r.status_code, 200)
        token = r.context["token"]
        r = self.client.post(url("importar"), {"token": token, "accion": "confirmar"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Existencia.objects.get(producto=self.tornillo, almacen=self.central).costo_promedio, D("2.5"))
        self.assertEqual(servicios.existencia(self.tuerca, self.central), 4)
        self.assertEqual(set(Movimiento.objects.values_list("motivo", flat=True)), {"Existencia inicial"})
        self.assertEqual(servicios.recalcular_existencias(), [])

    def test_errores_por_fila(self):
        servicios.entrada(self.tuerca, self.central, 1, 1)
        self.entrar(self.almacenista)
        r = self.subir([("NOEXISTE", "", 1, 1), ("SRV-1", "", 1, 1), ("TOR-1", "XX", 1, 1), ("TUE-1", "", 1, 1),
                        ("TOR-1", "", 0, 1), ("TOR-1", "CEN", 1, 1), ("TOR-1", "Central", 2, 1)])  # fmt: skip
        errores = " ".join(r.context["resultado"].lista_de_errores())
        for texto in (
            "NOEXISTE",
            "no lleva inventario",
            "No hay un almacén «XX»",
            "ya tiene movimientos",
            "mayor que cero",
            "ya viene en otra fila",
        ):
            self.assertIn(texto, errores)
        self.assertEqual(Movimiento.objects.count(), 1)


class DelProductoTests(Base):
    def pintar(self, usuario):
        request = RequestFactory().get("/")
        request.user = usuario
        plantilla = Template('{% include "djangom/inventario/del_producto.html" with producto=producto %}')
        return plantilla.render(Context({"request": request, "producto": self.tornillo}))

    @override_settings(ROOT_URLCONF="tests.inventario_urls")
    def test_seccion_de_la_ficha(self):
        servicios.entrada(self.tornillo, self.tienda, 4, 1)
        html = self.pintar(self.consulta)
        self.assertIn("Inventario", html)
        self.assertIn("Tienda", html)
        self.assertIn(url("kardex", self.tornillo.pk), html)
        self.assertEqual(self.pintar(self.usuario("nadie")).strip(), "")


class BusquedaNormalizadaTests(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: existencias y la captura de un conteo recalculaban código y nombre sin acentos en cada
    fila. Ahora buscan en Producto.busqueda, propia o por la FK de la partida («producto__busqueda»)."""

    def test_existencias(self):
        from djangom.inventario.vistas import existencias_filtradas

        def codigos(q):
            return [p.codigo for p in existencias_filtradas({"q": q})]

        self.assertEqual(codigos("TOR-1 tornillo"), ["TOR-1"])
        self.assertEqual(codigos("FERRETERIA"), [])
        self.assertEqual(codigos("tu"), ["TUE-1"])
        self.assertEqual(codigos("tuerca tor"), [])
        self.assertSinCalculoPorFila(existencias_filtradas({"q": "tornillo"}))

    def test_partidas_de_un_conteo(self):
        from djangom.inventario.models import ConteoPartida
        from djangom.inventario.vistas_conteo import _partidas

        conteo = servicios.crear_conteo(self.central, usuario=self.jefe)
        self.assertEqual([p.producto.codigo for p in _partidas(conteo, "", "TÓR tornillo")], ["TOR-1"])
        self.assertMismosResultados(
            ConteoPartida.objects.all(), ["producto__codigo", "producto__nombre"], ["producto__busqueda"],
            ["tor", "TUERCA", "tue-1 tuerca", "tuerca tornillo", "1"],
        )  # fmt: skip
        self.assertSinCalculoPorFila(_partidas(conteo, "", "tornillo"))
