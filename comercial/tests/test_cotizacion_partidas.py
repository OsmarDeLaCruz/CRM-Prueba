"""Lo que el editor de cotizaciones calcula por partida: importes al abrir, existencia en el almacén de la razón
social, tiempo de entrega automático que no pisa lo capturado, y el contacto que viene de la oportunidad."""

import io
import json
import re

from django.core.management import call_command
from django.urls import reverse
from djangom.contactos.models import PersonaDeContacto
from djangom.embudo.models import Oportunidad

from comercial import servicios as s
from comercial.models import PartidaCotizacion
from nucleo import ajustes
from nucleo.models import TerminosCondiciones
from nucleo.tests import fabrica

from .test_vistas_cotizaciones import Pantallas


def renglon_de(cot, orden=1):
    return PartidaCotizacion.objects.get(partida__venta=cot.venta, partida__orden=orden)


class Base(Pantallas):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def datos(self, **extra):
        return {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "aplica_iva": "on", "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-producto": self.bomba.pk,
            "partidas-0-cantidad": "3", "partidas-0-precio_unitario": "1000", "partidas-0-ORDER": "1", **extra,
        }  # fmt: skip

    def calcular(self, **extra):
        r = self.client.post(reverse("comercial:cotizacion_calcular"), self.datos(**extra))
        self.assertEqual(r.status_code, 200)
        return r.json()

    def quitar_inventario(self, cuenta):
        filas = {f["clave"]: f["vigente"] for f in ajustes.filas(cuenta)}
        ajustes.guardar(cuenta, filas | {"inventario": ""}, {}, self.usuario("direccion", "jefa@prueba.mx"))


class ImportesAlAbrir(Base):
    def test_editar_muestra_importes_y_totales_sin_tocar_nada(self):
        cot = self.cot()
        r = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(r, "$2,000.00")
        self.assertContains(r, "$500.00")
        self.assertContains(r, "$2,900.00")
        self.assertNotContains(r, '<output class="dm-cifra" data-dm-documento-importe for="id_partidas-0-cantidad '
                                  'id_partidas-0-precio_unitario">—')

    def test_calcular_tras_elegir_producto_da_importe_y_totales(self):
        datos = self.calcular()
        self.assertEqual(datos["renglones"]["partidas-0"]["importe"], "$3,000.00")
        self.assertIn("$3,480.00", datos["totales"])


class Existencia(Base):
    def test_alcanza_no_hay_aviso(self):
        r = self.calcular()["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("Disponible: 10", ""))

    def test_parcial_y_sin_existencia(self):
        r = self.calcular(**{"partidas-0-cantidad": "12"})["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("Disponible: 10", "Requiere compra parcial"))
        vacio = fabrica.producto("00-9999-00", precio="50")
        r = self.calcular(**{"partidas-0-producto": vacio.pk})["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("Disponible: 0", "Requiere compra"))

    def test_cambia_con_la_razon_social(self):
        r = self.calcular(razon_social=self.cdm.pk)["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("Disponible: 0", "Requiere compra"))
        fabrica.existencia(self.bomba, self.cdm, 3)
        r = self.calcular(razon_social=self.cdm.pk)["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("Disponible: 3", ""))

    def test_al_editar_usa_la_razon_de_la_cotizacion(self):
        cot = self.cot(razon=self.cdm)
        datos = {k: v for k, v in self.datos(cotizacion=cot.pk).items() if k != "razon_social"}
        r = self.client.post(reverse("comercial:cotizacion_calcular"), datos).json()["renglones"]["partidas-0"]
        self.assertEqual(r["aviso"], "Requiere compra")

    def test_cotizacion_ajena_no_presta_su_razon(self):
        ajena = self.cot(usuario=self.otro, razon=self.cdm)
        datos = {k: v for k, v in self.datos(cotizacion=ajena.pk).items() if k != "razon_social"}
        r = self.client.post(reverse("comercial:cotizacion_calcular"), datos).json()["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"]), ("", ""))

    def test_el_mismo_producto_en_dos_partidas_no_cuenta_doble(self):
        r = self.calcular(**{"partidas-TOTAL_FORMS": "2", "partidas-0-cantidad": "8", "partidas-1-producto": self.bomba.pk,
                             "partidas-1-cantidad": "8", "partidas-1-precio_unitario": "1000", "partidas-1-ORDER": "2"})
        self.assertEqual(r["renglones"]["partidas-0"]["entrega"], "")
        self.assertEqual(r["renglones"]["partidas-1"]["aviso"], "Requiere compra parcial")
        self.assertEqual(r["renglones"]["partidas-1"]["existencia"], "Disponible: 2")

    def test_sin_permiso_de_inventario_no_sale_nada(self):
        self.quitar_inventario(self.vendedor)
        datos = self.calcular(**{"partidas-0-cantidad": "12"})
        r = datos["renglones"]["partidas-0"]
        self.assertEqual((r["existencia"], r["aviso"], r["entrega"]), ("", "", ""))
        self.assertNotIn("Disponible", datos["totales"])
        cot = self.cot()
        pagina = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertNotContains(pagina, "Disponible:")
        self.assertNotContains(pagina, 'value="Inmediato"')

    def test_el_recalculo_viaja_en_los_totales_para_cotizaciones_js(self):
        totales = self.calcular()["totales"]
        crudo = re.search(r'<script id="co-renglones" type="application/json">(.*?)</script>', totales).group(1)
        self.assertEqual(json.loads(crudo)["partidas-0"]["entrega"], "")

    def test_al_abrir_editar_se_ve(self):
        cot = self.cot()
        self.assertContains(self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])), "Disponible: 10")


class Entrega(Base):
    def guardar(self, cantidad=3, **partida):
        return s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                    partidas=[{"producto": self.bomba, "cantidad": cantidad, **partida}])  # fmt: skip

    def test_con_existencia_el_tiempo_de_entrega_queda_vacio_para_el_vendedor(self):
        ext = renglon_de(self.guardar())
        self.assertEqual((ext.tiempo_entrega, ext.entrega_automatica), ("", True))

    def test_el_editor_avisa_mientras_no_haya_tiempo_de_entrega(self):
        cot = self.guardar()
        pagina = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(pagina, "data-co-sin-entrega data-tono=\"aviso\">Sin tiempo de entrega")
        self.assertNotContains(pagina, "data-co-sin-entrega data-tono=\"aviso\" hidden")
        con_plazo = self.guardar(tiempo_entrega="6 semanas")
        pagina = self.client.get(reverse("comercial:cotizacion_editar", args=[con_plazo.pk]))
        self.assertContains(pagina, "data-co-sin-entrega data-tono=\"aviso\" hidden")

    def test_al_guardar_sin_tiempo_de_entrega_se_avisa_la_partida(self):
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(), follow=True)
        self.assertContains(r, "No se agregó tiempo de entrega en la partida 1.")
        r = self.client.post(reverse("comercial:cotizacion_nueva"),
                             self.datos(**{"partidas-0-tiempo_entrega": "6 semanas"}), follow=True)
        self.assertNotContains(r, "No se agregó tiempo de entrega")

    def test_parcial_lleva_lo_inmediato_y_deja_el_plazo_al_vendedor(self):
        ext = renglon_de(self.guardar(cantidad=12))
        self.assertEqual(ext.tiempo_entrega, "10 inmediatas, el resto por confirmar")

    def test_una_sola_inmediata_en_singular(self):
        uno = fabrica.producto("00-1111-11", existencia=1)
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": uno, "cantidad": 2}])  # fmt: skip
        self.assertEqual(renglon_de(cot).tiempo_entrega, "1 inmediata, el resto por confirmar")

    def test_sin_existencia_queda_vacio_para_el_vendedor(self):
        vacio = fabrica.producto("00-9999-00", precio="50")
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": vacio, "cantidad": 1}])  # fmt: skip
        self.assertEqual(renglon_de(cot).tiempo_entrega, "")

    def test_lo_capturado_a_mano_no_se_pisa(self):
        r = self.client.post(reverse("comercial:cotizacion_nueva"), self.datos(**{"partidas-0-tiempo_entrega": "6 semanas"}))
        self.assertEqual(r.status_code, 302)
        from comercial.models import Cotizacion

        cot = Cotizacion.objects.latest("pk")
        ext = renglon_de(cot)
        self.assertEqual((ext.tiempo_entrega, ext.entrega_automatica), ("6 semanas", False))
        pagina = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(pagina, 'value="6 semanas"')

    def test_el_automatico_se_refresca_al_abrir_y_al_guardar(self):
        cot = self.guardar()
        s.guardar_cotizacion(cot, self.vendedor, partidas=[{"producto": self.bomba, "cantidad": 12, "entrega_automatica": True,
                                                            "tiempo_entrega": "Inmediato"}])  # fmt: skip
        self.assertEqual(renglon_de(cot).tiempo_entrega, "10 inmediatas, el resto por confirmar")

    def test_el_form_distingue_el_texto_precargado_del_escrito(self):
        base = self.datos(**{"partidas-0-tiempo_entrega": "Inmediato", "partidas-0-entrega_auto": "Inmediato",
                             "partidas-0-cantidad": "12"})
        self.client.post(reverse("comercial:cotizacion_nueva"), base)
        from comercial.models import Cotizacion

        ext = renglon_de(Cotizacion.objects.latest("pk"))
        self.assertEqual((ext.tiempo_entrega, ext.entrega_automatica), ("10 inmediatas, el resto por confirmar", True))

    def test_copias_y_versiones_conservan_el_origen(self):
        manual = self.guardar(tiempo_entrega="6 semanas")
        copia = s.duplicar_cotizacion(manual, self.vendedor)
        self.assertEqual(renglon_de(copia).tiempo_entrega, "6 semanas")
        self.assertEqual(renglon_de(s.duplicar_cotizacion(self.guardar(), self.vendedor)).tiempo_entrega, "")

    def test_sale_en_el_pdf(self):
        from comercial.vistas_cotizaciones import html_pdf

        self.assertIn("Entrega: 6 semanas", html_pdf(self.guardar(tiempo_entrega="6 semanas")))
        self.assertNotIn("Entrega:", html_pdf(self.guardar()))

    def test_sin_permiso_al_guardar_tambien_se_calcula(self):
        self.quitar_inventario(self.vendedor)
        self.client.post(reverse("comercial:cotizacion_nueva"), self.datos())
        from comercial.models import Cotizacion

        self.assertEqual(renglon_de(Cotizacion.objects.latest("pk")).tiempo_entrega, "")


class TerminosSegunIva(Base):
    TEXTO = "Precios en moneda nacional más IVA, salvo que se indique otra moneda.\nGarantía."

    def test_sin_iva_no_dice_mas_iva(self):
        from comercial.vistas_cotizaciones import html_pdf

        sin = self.cot(aplica_iva=False, terminos_texto=self.TEXTO)
        html = html_pdf(sin)
        self.assertNotIn("más IVA", html)
        self.assertIn("moneda nacional sin IVA, salvo", html)
        self.assertEqual(sin.terminos_texto, self.TEXTO)

    def test_con_iva_queda_igual(self):
        from comercial.vistas_cotizaciones import html_pdf

        self.assertIn("moneda nacional más IVA", html_pdf(self.cot(terminos_texto=self.TEXTO)))

    def test_la_siembra_deja_un_machote_borrador_por_tipo(self):
        call_command("sembrar_demo", verbosity=0, stdout=io.StringIO())
        call_command("sembrar_demo", verbosity=0, stdout=io.StringIO())
        nombres = set(TerminosCondiciones.objects.filter(por_defecto=False).values_list("nombre", flat=True))
        self.assertLessEqual({"Venta de equipo (borrador)", "Refacciones (borrador)", "Servicio (borrador)"}, nombres)
        self.assertEqual(TerminosCondiciones.objects.filter(nombre="Refacciones (borrador)").count(), 1)
        self.assertEqual(TerminosCondiciones.de().nombre, "Generales")


class ContactoDeLaOportunidad(Base):
    def oportunidad(self, persona=None):
        etapa = fabrica.etapas()
        return Oportunidad.objects.create(titulo="Planta 2", contacto=self.cliente, persona=persona, etapa=next(iter(etapa.values())))

    def abrir(self, op):
        return self.client.get(reverse("comercial:cotizacion_nueva"), {"cliente": self.cliente.pk, "oportunidad": op.pk})

    def test_persona_de_la_oportunidad(self):
        PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Otra", principal=True)
        ana = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Ana Ruiz")
        form = self.abrir(self.oportunidad(ana)).context["form"]
        self.assertEqual((form["persona"].value(), form["atencion_a"].value()), (ana.pk, "Ana Ruiz"))

    def test_sin_persona_usa_la_unica_del_cliente(self):
        ana = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Ana Ruiz")
        form = self.abrir(self.oportunidad()).context["form"]
        self.assertEqual((form["persona"].value(), form["atencion_a"].value()), (ana.pk, "Ana Ruiz"))

    def test_varias_sin_principal_no_adivina(self):
        PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Ana")
        PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Beto")
        form = self.abrir(self.oportunidad()).context["form"]
        self.assertIsNone(form["persona"].value())

    def test_otro_cliente_elegido_no_hereda_la_persona(self):
        ana = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Ana Ruiz")
        otro = fabrica.cliente("Otro SA")
        r = self.client.get(reverse("comercial:cotizacion_nueva"), {"cliente": otro.pk, "oportunidad": self.oportunidad(ana).pk})
        self.assertIsNone(r.context["form"]["persona"].value())
