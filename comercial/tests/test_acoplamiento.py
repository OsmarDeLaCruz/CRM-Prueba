"""Pantalla de acoplamiento: buscador de inventario, filas sin tope, carga de frecuentes y captura sin JavaScript."""

import io
import shutil
import tempfile
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from djangom.catalogo.models import Producto
from PIL import Image

from almacen.models import FichaProducto, Marca
from comercial import servicios as s
from comercial.forms_cotizaciones import ComponenteForm
from comercial.models import Cotizacion, PaqueteComponentes
from comercial.tests.test_vistas_cotizaciones import Pantallas
from nucleo.tests import fabrica


def png(nombre="foto.png"):
    salida = io.BytesIO()
    Image.new("RGB", (8, 8), "#336699").save(salida, format="PNG")
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type="image/png")


BLANCA = {"producto": "", "buscar": "", "descripcion": "", "cantidad": "", "costo_unitario": "", "moneda": "MXN"}


def post(filas: list[dict], *, iniciales=0, **extra) -> dict:
    datos = {"partidas-TOTAL_FORMS": str(len(filas)), "partidas-INITIAL_FORMS": str(iniciales), **extra}
    for i, fila in enumerate(filas):
        datos.update({f"partidas-{i}-{k}": v for k, v in {**BLANCA, **fila}.items()})
    return datos


class Acoplamiento(Pantallas):
    def setUp(self):
        super().setUp()
        self.cotizacion = self.cot()
        self.partida = self.cotizacion.venta.partidas.get(orden=1)
        self.ruta = self.url("cotizacion_acoplamiento", self.cotizacion.pk, self.partida.pk)
        self.client.force_login(self.vendedor)

    def frecuente(self):
        return s.guardar_paquete(self.vendedor, nombre="Base y cople", componentes=[
            {"producto": self.bomba, "descripcion": "Bomba del paquete", "cantidad": D("2"),
             "costo_unitario": D("600"), "moneda": "USD"},
            {"descripcion": "Bomba Durco (no inventariada)", "cantidad": D("1"), "costo_unitario": D("90"),
             "moneda": "MXN", "requiere_compra": True},
        ])  # fmt: skip

    def test_usa_el_buscador_del_editor_de_cotizaciones(self):
        r = self.client.get(self.ruta)
        self.assertContains(r, "djangom/documentos/captura.js")
        self.assertContains(r, "data-dm-documento-captura")
        self.assertContains(r, f'data-buscar="{self.url("cotizacion_productos")}"')
        self.assertContains(r, 'id="partidas-0-opciones"')
        self.assertContains(r, "<template data-dm-documento-vacia>")
        self.assertContains(r, "data-dm-documento-agregar")
        self.assertNotContains(r, "Código exacto")

    def test_el_buscador_responde_desde_la_primera_letra(self):
        fabrica.producto("ZX-77")
        for letra in ("z", "p"):
            r = self.client.get(self.url("cotizacion_productos"), {"q": letra})
            self.assertIn("ZX-77", [p["codigo"] for p in r.json()["resultados"]], letra)

    def test_mas_filas_que_el_tope_anterior_se_guardan_de_una_vez(self):
        filas = [{"descripcion": f"Pieza {i}", "cantidad": "1", "marca": "", "notas": ""} for i in range(150)]
        r = self.client.post(self.ruta, post(filas))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.partida.componentes.count(), 150)

    def test_cargar_frecuente_agrega_filas_editables_sin_perder_lo_capturado_ni_guardar(self):
        paquete = self.frecuente()
        capturada = {"descripcion": "Cople a medida", "cantidad": "3", "costo_unitario": "12.5", "moneda": "USD",
                     "requiere_compra": "on", "notas": "urgente"}  # fmt: skip
        r = self.client.post(self.ruta, post([capturada, {}], accion="cargar", paquete=paquete.pk,
                                             guardar_como="Nombre escrito"))  # fmt: skip
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.partida.componentes.count(), 0, "cargar no guarda: se revisa y se guarda después")
        formas = r.context["formset"].forms
        self.assertEqual(formas[0]["descripcion"].value(), "Cople a medida")
        self.assertEqual(str(formas[0]["cantidad"].value()), "3")
        self.assertTrue(formas[0]["requiere_compra"].value())
        self.assertEqual(formas[0]["notas"].value(), "urgente")
        self.assertEqual(formas[1]["producto"].value(), self.bomba.pk)
        self.assertEqual(formas[1]["moneda"].value(), "USD")
        self.assertEqual(formas[2]["descripcion"].value(), "Bomba Durco (no inventariada)")
        self.assertTrue(formas[2]["requiere_compra"].value())
        self.assertEqual(len(formas), 3 + 1, "tres capturadas o cargadas y una vacía")
        self.assertContains(r, 'value="Nombre escrito"')
        self.assertContains(r, 'value="Cople a medida"')

    def test_las_filas_cargadas_se_editan_y_guardan(self):
        paquete = self.frecuente()
        cargada = self.client.post(self.ruta, post([{}], accion="cargar", paquete=paquete.pk)).context["formset"]
        campos = ("producto", "buscar", "descripcion", "cantidad", "costo_unitario", "moneda", "marca", "notas")
        filas = [{c: f[c].value() or "" for c in campos} for f in cargada.forms[:2]]
        filas[1]["requiere_compra"] = "on"
        filas[0]["cantidad"] = "5"
        r = self.client.post(self.ruta, post(filas, iniciales=2))
        self.assertEqual(r.status_code, 302)
        piezas = list(self.partida.componentes.order_by("orden"))
        self.assertEqual((piezas[0].producto, piezas[0].cantidad), (self.bomba, D("5")))
        self.assertIsNone(piezas[1].producto)
        self.assertTrue(piezas[1].requiere_compra)
        self.assertEqual(PaqueteComponentes.objects.get(pk=paquete.pk).componentes.count(), 2, "el frecuente no cambia")

    def test_el_frecuente_cargado_completa_la_partida_al_guardar(self):
        paquete = self.frecuente()
        paquete.imagen = "paquetes/base.jpg"
        paquete.save()
        libre = self.cotizacion.venta.partidas.get(orden=2)
        libre.descripcion = ""
        libre.save()
        ruta = self.url("cotizacion_acoplamiento", self.cotizacion.pk, libre.pk)
        r = self.client.post(ruta, post([{}], accion="cargar", paquete=paquete.pk))
        self.assertContains(r, f'name="paquete_cargado" value="{paquete.pk}"')
        self.assertContains(r, "Costo interno")
        piezas = [{"descripcion": "Cople", "cantidad": "1", "costo_unitario": "100", "moneda": "MXN"}]
        r = self.client.post(ruta, post(piezas, paquete_cargado=paquete.pk))
        self.assertEqual(r.status_code, 302)
        libre.refresh_from_db()
        self.assertEqual(libre.descripcion, "Base y cople")
        self.assertEqual(libre.coebsa.imagen.name, "paquetes/base.jpg")

    def test_el_frecuente_no_pisa_una_descripcion_propia(self):
        paquete = self.frecuente()
        self.client.post(self.ruta, post([{"descripcion": "Cople", "cantidad": "1"}], paquete_cargado=paquete.pk))
        self.partida.refresh_from_db()
        self.assertNotEqual(self.partida.descripcion, "Base y cople")

    def test_sin_frecuentes_lo_dice(self):
        self.assertContains(self.client.get(self.ruta), "Aún no hay acoplamientos frecuentes")

    def test_cargar_sin_elegir_avisa_y_conserva_lo_capturado(self):
        r = self.client.post(self.ruta, post([{"descripcion": "Cople"}], accion="cargar", paquete=""))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["formset"].forms[0]["descripcion"].value(), "Cople")
        self.assertContains(r, "Elige un acoplamiento frecuente")

    def test_componente_no_inventariado_con_requiere_compra(self):
        r = self.client.post(self.ruta, post([{"descripcion": "Bomba Durco", "cantidad": "1", "requiere_compra": "on"}]))
        self.assertEqual(r.status_code, 302)
        pieza = self.partida.componentes.get()
        self.assertIsNone(pieza.producto)
        self.assertTrue(pieza.requiere_compra)

    def test_codigo_exacto_sin_javascript(self):
        r = self.client.post(self.ruta, post([{"buscar": "00-1030-55", "cantidad": "2"}]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.partida.componentes.get().producto, self.bomba)

    def test_sin_javascript_se_piden_mas_filas_sin_perder_lo_capturado(self):
        r = self.client.get(self.ruta)
        self.assertContains(r, '<noscript><button class="dm-btn dm-btn-chico" type="submit" name="accion" value="filas"')
        r = self.client.post(self.ruta, post([{"descripcion": "Cople", "cantidad": "7"}, {}, {}], accion="filas"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.partida.componentes.count(), 0)
        formas = r.context["formset"].forms
        self.assertEqual(formas[0]["descripcion"].value(), "Cople")
        self.assertEqual(len(formas), 1 + 1)

    def test_error_al_guardar_conserva_lo_capturado(self):
        r = self.client.post(self.ruta, post([{"descripcion": "Cople", "cantidad": "7"},
                                              {"buscar": "NO-EXISTE", "cantidad": "1"}]))  # fmt: skip
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, 'value="Cople"', status_code=422)
        self.assertContains(r, 'value="NO-EXISTE"', status_code=422)
        self.assertContains(r, "NO-EXISTE", status_code=422)
        self.assertEqual(self.partida.componentes.count(), 0)

    def test_valor_invalido_al_cargar_no_rompe_la_pantalla(self):
        r = self.client.post(self.ruta, post([{"descripcion": "Cople", "cantidad": "abc"}], accion="filas"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'value="Cople"')

    def test_enter_en_un_campo_guarda_no_carga(self):
        self.frecuente()
        html = self.client.get(self.ruta).content.decode()
        self.assertLess(html.index("data-co-envio-por-defecto"), html.index('name="accion" value="cargar"'))

    def test_cotizacion_cerrada_no_carga_ni_ofrece_buscador(self):
        paquete = self.frecuente()
        s.cambiar_estado(self.cotizacion, self.vendedor, "enviada")
        r = self.client.get(self.ruta)
        self.assertNotContains(r, "djangom/documentos/captura.js")
        self.assertNotContains(r, 'value="cargar"')
        r = self.client.post(self.ruta, post([{"descripcion": "Otra"}], accion="cargar", paquete=paquete.pk))
        self.assertEqual(self.partida.componentes.count(), 0)
        self.assertEqual(len(r.context["formset"].forms), 1)

    def fila(self, **extra):
        return {"producto": self.bomba.pk, "buscar": f"{self.bomba.codigo} · {self.bomba.nombre}",
                "descripcion": "Cople", "cantidad": "1", "costo_unitario": "5", **extra}  # fmt: skip

    def guardada(self):
        s.guardar_componentes(self.cotizacion, self.vendedor, self.partida, [
            {"producto": self.bomba, "descripcion": "Cople", "cantidad": D("1"), "costo_unitario": D("5"), "moneda": "MXN"},
        ])  # fmt: skip

    def test_pieza_con_producto_inactivo_se_vuelve_a_guardar(self):
        self.guardada()
        Producto.objects.filter(pk=self.bomba.pk).update(activo=False)
        r = self.client.post(self.ruta, post([self.fila(cantidad="3")]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.partida.componentes.get().cantidad, D("3"))

    def test_producto_inactivo_nuevo_se_rechaza_con_un_mensaje_claro(self):
        Producto.objects.filter(pk=self.bomba.pk).update(activo=False)
        r = self.client.post(self.ruta, post([self.fila()]))
        self.assertContains(r, "ya no está activo", status_code=422)

    def test_vaciar_el_buscador_quita_el_producto(self):
        self.guardada()
        r = self.client.post(self.ruta, post([self.fila(buscar="")]))
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.partida.componentes.get().producto)


class ComponentePorCodigo(TestCase):
    def test_sin_javascript_no_acepta_un_producto_inactivo(self):
        fabrica.razon("COE")
        producto = fabrica.producto("00-INA-01", precio="10", existencia=0)
        Producto.objects.filter(pk=producto.pk).update(activo=False)
        datos = {"buscar": "00-INA-01", "cantidad": "1", "moneda": "MXN"}
        self.assertFalse(ComponenteForm(datos).is_valid())
        form = ComponenteForm(datos, conservar=[producto.pk])
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["producto"], producto)


class BotonAcoplamiento(Pantallas):
    """«Agregar acoplamiento» y «Acoplamiento» por renglón del editor: guardan y abren las piezas de la partida."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def test_el_editor_trae_los_botones(self):
        r = self.client.get(self.url("cotizacion_nueva") + f"?cliente={self.cliente.pk}")
        self.assertContains(r, "data-co-agregar-acoplamiento")
        self.assertContains(r, "data-co-acoplamiento")
        self.assertContains(r, 'name="ir_acoplamiento"')

    def test_guardar_desde_el_renglon_abre_su_acoplamiento(self):
        datos = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.vendedor.pk, "aplica_iva": "on",
            "tasa_iva": "16", "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-tipo": "equipo",
            "partidas-0-descripcion": "Acoplamiento bomba-motor", "partidas-0-cantidad": "1",
            "partidas-0-precio_unitario": "5000", "partidas-0-ORDER": "1", "ir_acoplamiento": "partidas-0",
        }  # fmt: skip
        r = self.client.post(self.url("cotizacion_nueva"), datos)
        cot = Cotizacion.objects.get()
        partida = cot.venta.partidas.get()
        self.assertRedirects(r, self.url("cotizacion_acoplamiento", cot.pk, partida.pk), fetch_redirect_response=False)
        self.assertEqual(partida.coebsa.tipo, "equipo")

    def test_renglon_vacio_no_abre_acoplamiento_y_vuelve_al_detalle(self):
        datos = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.vendedor.pk, "aplica_iva": "on",
            "tasa_iva": "16", "partidas-TOTAL_FORMS": "2", "partidas-INITIAL_FORMS": "0",
            "partidas-0-descripcion": "Servicio", "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "10",
            "partidas-0-ORDER": "1", "partidas-1-cantidad": "1", "partidas-1-ORDER": "2",
            "ir_acoplamiento": "partidas-1",
        }  # fmt: skip
        r = self.client.post(self.url("cotizacion_nueva"), datos)
        cot = Cotizacion.objects.get()
        self.assertRedirects(r, self.url("cotizacion_detalle", cot.pk), fetch_redirect_response=False)


MEDIA_ACOP = tempfile.mkdtemp(prefix="coebsa-acop-")


@override_settings(MEDIA_ROOT=MEDIA_ACOP)
class DatosDeLaPieza(Pantallas):
    """Marca, tipo, entrega, foto, importe y lo que el producto ya trae (costo, moneda, marca, foto)."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ACOP, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.cotizacion = self.cot()
        self.partida = self.cotizacion.venta.partidas.get(orden=1)
        self.ruta = self.url("cotizacion_acoplamiento", self.cotizacion.pk, self.partida.pk)
        self.marca = Marca.objects.create(nombre="Goulds")
        self.ficha, _ = FichaProducto.objects.update_or_create(
            producto=self.bomba, defaults={"marca": self.marca, "costo_ultimo": D("45.5"), "moneda_costo": "USD",
                                           "imagen": "productos/bomba.jpg"})  # fmt: skip
        self.bomba.refresh_from_db()
        self.client.force_login(self.vendedor)

    def fila(self, **extra):
        return {"producto": self.bomba.pk, "buscar": "00-1030-55", "cantidad": "2", **extra}

    def test_el_costo_solo_se_adelanta_a_quien_puede_verlo(self):
        datos = self.client.get(self.url("cotizacion_producto_acoplamiento", self.bomba.pk)).json()
        self.assertEqual((datos["marca"], datos["costo"], datos["moneda"]), ("Goulds", "", ""))
        self.client.force_login(self.usuario("direccion"))
        datos = self.client.get(self.url("cotizacion_producto_acoplamiento", self.bomba.pk)).json()
        self.assertEqual((datos["costo"], datos["moneda"]), ("45.50", "USD"))

    def test_el_producto_entrega_marca_costo_moneda_foto_y_tipo(self):
        self.client.force_login(self.usuario("direccion"))
        r = self.client.get(self.url("cotizacion_producto_acoplamiento", self.bomba.pk))
        datos = r.json()
        self.assertEqual((datos["marca"], datos["costo"], datos["moneda"]), ("Goulds", "45.50", "USD"))
        self.assertTrue(datos["foto"].endswith("productos/bomba.jpg"))
        self.assertEqual(datos["tipo"], "pza")
        self.ficha.es_equipo = True
        self.ficha.save()
        self.assertEqual(self.client.get(self.url("cotizacion_producto_acoplamiento", self.bomba.pk)).json()["tipo"], "equipo")

    def test_costo_vacio_toma_el_del_producto_con_su_moneda_y_la_marca(self):
        r = self.client.post(self.ruta, post([self.fila(moneda="MXN")]))
        self.assertEqual(r.status_code, 302)
        pieza = self.partida.componentes.get()
        self.assertEqual((pieza.costo_unitario, pieza.moneda, pieza.marca), (D("45.5"), "USD", "Goulds"))
        self.assertEqual(pieza.tipo, "pza")

    def test_lo_escrito_a_mano_manda_sobre_el_producto(self):
        extra = {"costo_unitario": "10", "moneda": "MXN", "marca": "Otra", "tipo": "parte"}
        self.client.post(self.ruta, post([self.fila(**extra)]))
        pieza = self.partida.componentes.get()
        self.assertEqual((pieza.costo_unitario, pieza.moneda, pieza.marca), (D("10"), "MXN", "Otra"))
        self.assertEqual((pieza.tipo, pieza.tiempo_entrega), ("parte", ""))  # la entrega es la de la partida

    def test_la_foto_nueva_es_de_la_pieza_y_no_toca_la_del_producto(self):
        r = self.client.post(self.ruta, {**post([self.fila()]), "partidas-0-imagen": png()})
        self.assertEqual(r.status_code, 302)
        pieza = self.partida.componentes.get()
        self.assertTrue(pieza.imagen.name.startswith("componentes/"))
        self.ficha.refresh_from_db()
        self.assertEqual(self.ficha.imagen.name, "productos/bomba.jpg")
        pantalla = self.client.get(self.ruta)
        self.assertContains(pantalla, pieza.imagen.url)
        self.assertContains(pantalla, 'class="co-zoom-grande"')
        self.assertEqual(self.client.get(pieza.imagen.url).status_code, 200)

    def test_la_foto_guardada_se_conserva_y_se_puede_volver_a_la_del_producto(self):
        self.client.post(self.ruta, {**post([self.fila()]), "partidas-0-imagen": png()})
        guardada = self.partida.componentes.get().imagen.name
        self.client.post(self.ruta, post([self.fila(imagen_actual=guardada)], iniciales=1))
        self.assertEqual(self.partida.componentes.get().imagen.name, guardada)
        self.client.post(self.ruta, post([self.fila(imagen_actual=guardada, quitar_imagen="on")], iniciales=1))
        self.assertFalse(self.partida.componentes.get().imagen)

    def test_imagen_actual_no_puede_apuntar_a_otro_archivo(self):
        self.client.post(self.ruta, post([self.fila(imagen_actual="firmas/equipos/secreto.png")]))
        self.assertFalse(self.partida.componentes.get().imagen)

    def test_una_foto_que_no_es_imagen_se_rechaza(self):
        falsa = SimpleUploadedFile("nota.png", b"no soy imagen", content_type="image/png")
        r = self.client.post(self.ruta, {**post([self.fila()]), "partidas-0-imagen": falsa})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.partida.componentes.count(), 0)

    def test_la_pantalla_muestra_importe_foto_y_campos_nuevos(self):
        self.client.post(self.ruta, post([self.fila(costo_unitario="10", moneda="MXN")]))
        r = self.client.get(self.ruta)
        self.assertContains(r, "$20.00")
        for texto in ("Importe", "Marca", 'name="partidas-0-tipo"', "acoplamiento.js",
                      'enctype="multipart/form-data"', "productos/bomba.jpg"):
            self.assertContains(r, texto)

    def test_el_frecuente_guarda_tipo_y_entrega(self):
        s.guardar_paquete(self.vendedor, nombre="Con entrega", componentes=[
            {"descripcion": "Cople", "tipo": "parte", "tiempo_entrega": "2 semanas", "cantidad": D("1")}])  # fmt: skip
        pieza = PaqueteComponentes.objects.get(nombre="Con entrega").componentes.get()
        self.assertEqual((pieza.tipo, pieza.tiempo_entrega), ("parte", "2 semanas"))
