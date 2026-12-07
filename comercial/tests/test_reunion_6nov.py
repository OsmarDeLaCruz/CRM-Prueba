"""Acuerdos de la reunión del 6 de noviembre en cotizaciones: familia por partida, foto que se amplía,
autoguardado del borrador y cada vendedor con solo las suyas."""

from decimal import Decimal as D

from django.urls import reverse

from almacen.models import FichaProducto
from comercial import servicios as s
from comercial.models import Componente, Cotizacion
from nucleo.models import Familia
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from nucleo.tests.test_reunion_6nov import png


class Datos(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"familia": "bomba"})
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.vendedor)

    def url(self, nombre, *args):
        return reverse(f"comercial:{nombre}", args=args)

    def datos(self, **extra):
        base = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.vendedor.pk, "aplica_iva": "on",
            "tasa_iva": "16", "partidas-TOTAL_FORMS": "2", "partidas-INITIAL_FORMS": "0",
            "partidas-0-producto": self.bomba.pk, "partidas-0-cantidad": "3", "partidas-0-precio_unitario": "1000",
            "partidas-0-ORDER": "1", "partidas-1-descripcion": "Instalación", "partidas-1-cantidad": "1",
            "partidas-1-precio_unitario": "250", "partidas-1-ORDER": "2",
        }  # fmt: skip
        return {**base, **extra}

    def familias(self, cot) -> list[str]:
        return [p.coebsa.familia for p in cot.venta.partidas.order_by("orden")]


class FamiliaDeLaPartida(Datos):
    def test_sin_elegirla_toma_la_del_producto(self):
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        self.assertEqual(self.familias(Cotizacion.objects.get()), ["bomba", ""])

    def test_la_elegida_gana_y_la_partida_libre_tambien_lleva(self):
        self.client.post(self.url("cotizacion_nueva"),
                         self.datos(**{"partidas-0-familia": "motor", "partidas-1-familia": "servicio"}))  # fmt: skip
        cot = Cotizacion.objects.get()
        self.assertEqual(self.familias(cot), ["motor", "servicio"])
        r = self.client.get(self.url("cotizacion_detalle", cot.pk))
        self.assertContains(r, "· Motor")
        self.assertContains(r, "· Servicio")
        r = self.client.get(self.url("cotizacion_editar", cot.pk))
        self.assertEqual(r.context["formset"].forms[0]["familia"].value(), "motor")

    def test_una_familia_que_no_existe_no_se_guarda(self):
        r = self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-0-familia": "inventada"}))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Cotizacion.objects.exists())

    def test_la_inactiva_se_conserva_pero_no_se_ofrece_a_otra(self):
        self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-0-familia": "motor"}))
        cot = Cotizacion.objects.get()
        Familia.objects.filter(clave="motor").update(activa=False)
        r = self.client.get(self.url("cotizacion_editar", cot.pk))
        opciones = [dict(f.fields["familia"].choices) for f in r.context["formset"].forms]
        self.assertEqual(opciones[0]["motor"], "Motor (inactiva)")
        self.assertNotIn("motor", opciones[1])

    def test_version_y_duplicado_la_heredan(self):
        self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-1-familia": "servicio"}))
        cot = Cotizacion.objects.get()
        self.assertEqual(self.familias(s.duplicar_cotizacion(cot, self.vendedor)), ["bomba", "servicio"])


class FotoDeLaPartida(Datos):
    def test_sin_fotos_el_detalle_no_pinta_miniatura(self):
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        r = self.client.get(self.url("cotizacion_detalle", Cotizacion.objects.get().pk))
        self.assertNotContains(r, "co-zoom")

    def test_la_foto_del_producto_sale_en_el_detalle_y_en_el_pdf(self):
        FichaProducto.objects.get(producto=self.bomba).imagen.save("bomba.png", png("bomba.png"))
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        foto = FichaProducto.objects.get(producto=self.bomba).imagen
        r = self.client.get(self.url("cotizacion_detalle", cot.pk))
        # Miniatura y, al pasar el cursor, la misma imagen en grande.
        self.assertContains(r, f'<img class="co-mini" src="{foto.url}"')
        self.assertContains(r, f'<img class="co-zoom-grande" src="{foto.url}"')
        html = self.client.get(self.url("cotizacion_pdf", cot.pk) + "?html=1&fotos=1")
        self.assertContains(html, 'class="co-foto" src="data:image/')

    def test_la_foto_de_la_partida_gana_a_la_del_producto(self):
        FichaProducto.objects.get(producto=self.bomba).imagen.save("bomba.png", png("bomba.png"))
        self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-0-imagen": png("propia.png")}))
        cot = Cotizacion.objects.get()
        propia = cot.venta.partidas.get(orden=1).coebsa.imagen
        r = self.client.get(self.url("cotizacion_detalle", cot.pk))
        self.assertContains(r, f'<img class="co-mini" src="{propia.url}"')
        self.assertNotContains(r, FichaProducto.objects.get(producto=self.bomba).imagen.url)


class Autoguardado(Datos):
    AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}

    def auto(self, url, **extra):
        return self.client.post(url, self.datos(autoguardado="1", **extra), **self.AJAX)

    def test_el_editor_lo_trae_encendido(self):
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertContains(r, 'data-co-autoguardado="60"')
        self.assertContains(r, "comercial/autoguardado.js")

    def test_la_nueva_queda_en_borrador_y_dice_a_donde_seguir(self):
        r = self.auto(self.url("cotizacion_nueva"))
        self.assertEqual(r.status_code, 200)
        cot = Cotizacion.objects.get()
        d = r.json()
        self.assertEqual((d["id"], d["folio"]), (cot.pk, cot.folio))
        self.assertEqual(d["url_editar"], self.url("cotizacion_editar", cot.pk))
        self.assertEqual(cot.estado, "borrador")
        ids = list(cot.venta.partidas.order_by("orden").values_list("pk", flat=True))
        self.assertEqual(d["partidas"], {"partidas-0": ids[0], "partidas-1": ids[1]})

    def test_seguir_guardando_no_duplica_ni_pierde_el_acoplamiento(self):
        d = self.auto(self.url("cotizacion_nueva")).json()
        cot = Cotizacion.objects.get()
        Componente.objects.create(partida_id=d["partidas"]["partidas-0"], descripcion="Base", cantidad=1,
                                  costo_unitario=D("800"))  # fmt: skip
        # El navegador ya puso los id que le tocaron a cada renglón y manda a «Editar».
        for _ in range(2):
            extra = {f"{prefijo}-id": pk for prefijo, pk in d["partidas"].items()}
            r = self.auto(d["url_editar"], cotizacion=cot.pk, **{"partidas-0-cantidad": "4"}, **extra)
            self.assertEqual(r.status_code, 200)
            d = r.json()
        self.assertEqual(Cotizacion.objects.count(), 1)
        primera = cot.venta.partidas.get(orden=1)
        self.assertEqual(primera.pk, d["partidas"]["partidas-0"])
        self.assertEqual(primera.cantidad, D("4"))
        self.assertEqual([c.descripcion for c in primera.componentes.all()], ["Base"])

    def test_la_foto_subida_se_conserva_en_el_siguiente_guardado(self):
        d = self.auto(self.url("cotizacion_nueva"), **{"partidas-0-imagen": png()}).json()
        cot = Cotizacion.objects.get()
        foto = cot.venta.partidas.get(orden=1).coebsa.imagen.name
        self.assertTrue(foto)
        extra = {f"{prefijo}-id": pk for prefijo, pk in d["partidas"].items()}
        self.auto(d["url_editar"], cotizacion=cot.pk, **extra)
        self.assertEqual(cot.venta.partidas.get(orden=1).coebsa.imagen.name, foto)

    def test_con_un_dato_invalido_no_guarda_ni_repinta(self):
        r = self.auto(self.url("cotizacion_nueva"), **{"partidas-0-cantidad": ""})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(r.json()["ok"])
        self.assertIn("Sin guardar", r.json()["error"])
        self.assertFalse(Cotizacion.objects.exists())

    def test_el_boton_guardar_sigue_igual(self):
        r = self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        self.assertRedirects(r, self.url("cotizacion_detalle", cot.pk), fetch_redirect_response=False)

    def test_no_guarda_sobre_una_cotizacion_ya_enviada(self):
        d = self.auto(self.url("cotizacion_nueva")).json()
        cot = Cotizacion.objects.get()
        s.cambiar_estado(cot, self.vendedor, "enviada")
        r = self.auto(d["url_editar"], cotizacion=cot.pk, **{"partidas-0-cantidad": "9"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(cot.venta.partidas.get(orden=1).cantidad, D("3"))


class SoloLasDeSuVendedor(Datos):
    """Punto de revisión: cada vendedor ve únicamente sus cotizaciones; Dirección ve todas."""

    def test_listado_detalle_pdf_y_excel(self):
        otro = self.usuario("ventas", "otro@prueba.mx")
        partidas = [{"producto": self.bomba, "cantidad": 1}]
        mia = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=partidas)  # fmt: skip
        ajena = s.guardar_cotizacion(None, otro, razon_social=self.coe, datos={"cliente": self.cliente},
                                     partidas=partidas)  # fmt: skip
        r = self.client.get(self.url("cotizaciones"))
        self.assertEqual([c.pk for c in r.context["pagina"].object_list], [mia.pk])
        for nombre in ("cotizacion_detalle", "cotizacion_editar", "cotizacion_pdf"):
            self.assertEqual(self.client.get(self.url(nombre, ajena.pk)).status_code, 404, nombre)
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        r = self.client.get(self.url("cotizaciones"))
        self.assertEqual({c.pk for c in r.context["pagina"].object_list}, {mia.pk, ajena.pk})
        self.assertEqual(self.client.get(self.url("cotizacion_detalle", ajena.pk)).status_code, 200)
