"""PDF de la cotización con equipo, como la de Bocoflusa que el cliente pidió de modelo (2026-11-13): primera hoja con
facturar a, entregar a, número de cliente, solicitante, gerente y vendedor; segunda hoja con los componentes y su
descripción extendida, observaciones, foto y las tablas de fluido y operación."""

import io
import shutil
import tempfile
from decimal import Decimal as D

from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from djangom.contactos.models import Direccion, PersonaDeContacto
from PIL import Image

from almacen.models import FichaProducto
from comercial import ficha_tecnica
from comercial import servicios as s
from comercial.ficha_tecnica import SIN_INFORMACION
from comercial.models import Cotizacion, FichaCliente, Levantamiento
from comercial.vistas_cotizaciones import html_pdf
from nucleo.models import Familia, FichaUsuario
from nucleo.tests import fabrica

from .test_vistas_cotizaciones import Pantallas

MEDIA = tempfile.mkdtemp(prefix="coebsa-pdf-")


def jpeg() -> bytes:
    salida = io.BytesIO()
    Image.new("RGB", (60, 40), "#3366aa").save(salida, format="JPEG")
    return salida.getvalue()


@override_settings(MEDIA_ROOT=MEDIA)
class PdfConFicha(Pantallas):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        super().setUp()
        # Las familias de producto ya vienen sembradas por la migración; aquí se toman por su nombre.
        self.f_bomba = Familia.objects.get_or_create(nombre="Bomba", defaults={"clave": "bomba"})[0].clave
        self.f_motor = Familia.objects.get_or_create(nombre="Motor", defaults={"clave": "motor"})[0].clave
        self.bomba.descripcion = "Bomba centrífuga horizontal ANSI B73.1, succión de 6 y descarga de 4."
        self.bomba.save()
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"familia": self.f_bomba})
        self.bomba.refresh_from_db()
        self.bomba.ficha.imagen.save("bomba.jpg", ContentFile(jpeg()))
        self.motor = fabrica.producto("MTR-75HP", precio="900", costo="500", existencia=3)
        self.motor.descripcion = "Motor Nema trifásico 75 HP @ 1750 rpm, TEFC."
        self.motor.save()
        FichaProducto.objects.update_or_create(producto=self.motor, defaults={"familia": self.f_motor})
        self.cliente.razon_social = "CONAGRA FOODS MEXICO SA DE CV"
        self.cliente.rfc = "CFM600506V82"
        self.cliente.save()
        Direccion.objects.create(contacto=self.cliente, tipo="fiscal", calle="Av. Fiscal", numero_exterior="10", cp="44100",
                                 municipio="Guadalajara", estado="JAL", principal=True)
        self.entrega = Direccion.objects.create(contacto=self.cliente, tipo="entrega", calle="Blvd. Solidaridad",
                                                numero_exterior="11251", cp="36680", municipio="Irapuato", principal=True)
        FichaCliente.objects.update_or_create(contacto=self.cliente, defaults={"codigo": "489"})
        self.persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Julio Balderas",
                                                        correo="julio@conagra.mx", telefono="3312345678")
        self.gerente = self.usuario("direccion", "gerente@prueba.mx")
        self.gerente.first_name = "Gunther Espinosa"
        self.gerente.save()
        FichaUsuario.objects.update_or_create(usuario=self.gerente, defaults={"telefono": "5565800686"})
        FichaUsuario.objects.update_or_create(usuario=self.vendedor, defaults={"telefono": "5531495327"})
        self.coe.gerente = self.gerente  # un gerente por empresa
        self.coe.save()
        self.vendedor.first_name = "Mario Ramírez"
        self.vendedor.save()

    def equipo(self, **datos):
        cot = self.cot(persona=None) if False else s.guardar_cotizacion(
            None, self.vendedor, razon_social=self.coe,
            datos={"cliente": self.cliente, "vendedor": self.vendedor, "persona": self.persona,
                   "direccion_entrega": self.entrega, "lugar_entrega": "LAB Irapuato", **datos},
            partidas=[{"descripcion": "Equipo de bombeo 3L 6X4-16", "cantidad": 1, "precio_unitario": D("17412.82"),
                       "tipo": "equipo", "producto": self.bomba}])  # fmt: skip
        partida = cot.venta.partidas.get()
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"producto": self.bomba, "descripcion": self.bomba.nombre, "cantidad": D("1"), "costo_unitario": D("100")},
            {"producto": self.motor, "descripcion": self.motor.nombre, "cantidad": D("1"), "costo_unitario": D("50")},
            {"descripcion": "Cople marca Falk serie Steelflex T10", "cantidad": D("1"), "costo_unitario": D("10")},
        ])  # fmt: skip
        return cot, partida

    def test_primera_hoja_con_facturar_a_entregar_a_y_los_contactos(self):
        cot, _ = self.equipo()
        html = html_pdf(cot)
        for texto in ("Facturar a", "CONAGRA FOODS MEXICO SA DE CV", "RFC CFM600506V82", "Av. Fiscal 10", "Entregar a",
                      "Blvd. Solidaridad 11251", "No. de cliente", "489", "Solicitada por", "Julio Balderas",
                      "julio@conagra.mx", "Gerente", "Gunther Espinosa", "Vendedor", "Mario Ramírez",
                      "gerente@prueba.mx", self.vendedor.email):
            self.assertIn(texto, html)

    def test_sin_gerente_no_sale_el_renglon(self):
        self.coe.gerente = None
        self.coe.save()
        cot, _ = self.equipo()
        self.assertNotIn("Gerente", html_pdf(cot))

    def test_segunda_hoja_con_componentes_observaciones_foto_y_tablas(self):
        cot, partida = self.equipo()
        s.guardar_ficha_tecnica(cot, self.vendedor, partida, "El cliente no menciona consideraciones especiales.",
                                {"fluido": "Agua", "flujo_diseno": "1,000 GPM*", "observaciones_fluido": "* Valores por confirmar"})
        html = html_pdf(cot)
        self.assertIn("co-ficha", html)
        self.assertIn("Descripción extendida", html)
        # Componente = familia del producto; descripción = la del catálogo; la pieza sin producto, la suya.
        self.assertIn("<td class=\"co-etq\">Bomba</td><td>Bomba centrífuga horizontal ANSI B73.1", html)
        self.assertIn("<td class=\"co-etq\">Motor</td><td>Motor Nema trifásico 75 HP", html)
        self.assertIn('<td class="co-etq">Cople</td><td>Cople marca Falk serie Steelflex T10', html)
        self.assertIn("El cliente no menciona consideraciones especiales.", html)
        self.assertIn('<img src="data:image/jpeg;base64,', html)
        for texto in ("Datos del fluido", "Datos de operación", "Agua", "1,000 GPM*", "Observaciones del fluido",
                      "* Valores por confirmar", SIN_INFORMACION):
            self.assertIn(texto, html)
        self.assertNotIn("Costo", html.split("co-ficha\">")[1])

    def test_el_levantamiento_precarga_el_fluido_y_el_flujo_editables(self):
        lev = Levantamiento.objects.create(razon_social=self.coe, cliente=self.cliente, fluido="Agua", flujo_valor=D("1000"),
                                           flujo_unidad="GPM", temperatura_normal=D("25"), contiene_solidos=False)
        cot, partida = self.equipo(levantamiento=lev)
        self.client.force_login(self.vendedor)
        pantalla = self.client.get(self.url("cotizacion_acoplamiento", cot.pk, partida.pk))
        form = pantalla.context["ficha_form"]
        self.assertEqual((form["fluido"].value(), form["flujo_diseno"].value(), form["temperatura"].value()),
                         ("Agua", "1,000 GPM", "25 °C"))
        self.assertContains(pantalla, 'name="ficha-fluido"')
        self.assertContains(pantalla, 'value="Agua"')
        html = html_pdf(cot)
        self.assertIn("1,000 GPM", html)

    def test_los_datos_del_fluido_del_producto_ya_no_llegan_a_la_cotizacion(self):
        """Tarea 14: el producto ya no aporta fluido ni operación (son del cliente); el levantamiento sí, y lo escrito manda."""
        FichaProducto.objects.filter(producto=self.bomba).update(
            datos_tecnicos={"fluido": "Jarabe", "npshd": "12 ft", "carga": "40 m", "b_rpm": "3600"})
        lev = Levantamiento.objects.create(razon_social=self.coe, cliente=self.cliente, fluido="Agua", flujo_valor=D("1000"),
                                           flujo_unidad="GPM")
        cot, partida = self.equipo(levantamiento=lev)
        self.client.force_login(self.vendedor)
        form = self.client.get(self.url("cotizacion_acoplamiento", cot.pk, partida.pk)).context["ficha_form"]
        self.assertEqual((form["fluido"].value(), form["npshd"].value(), form["flujo_diseno"].value()),
                         ("Agua", None, "1,000 GPM"))
        html = html_pdf(cot)
        for texto in ("Agua", "1,000 GPM", "3600"):  # lo propio de la bomba (RPM) sí sale por componente
            self.assertIn(texto, html)
        for texto in ("Jarabe", "12 ft", "40 m"):
            self.assertNotIn(texto, html)

    def test_la_pantalla_de_acoplamiento_captura_la_aplicacion_del_cliente_sin_levantamiento(self):
        """Tarea 15: sin levantamiento los datos se escriben a mano en la partida."""
        self.client.force_login(self.vendedor)
        cot, partida = self.equipo()
        pantalla = self.client.get(self.url("cotizacion_acoplamiento", cot.pk, partida.pk))
        campos = list(pantalla.context["ficha_form"].fields)
        for dato in ("observaciones", "fluido", "presion_vapor", "ph", "temperatura", "gravedad", "viscosidad",
                     "corrosivo", "abrasivo", "flujo_diseno", "carga", "npsh_req", "observaciones_fluido"):
            self.assertIn(dato, campos)
            self.assertContains(pantalla, f'name="ficha-{dato}"')
        ruta = self.url("cotizacion_acoplamiento", cot.pk, partida.pk)
        datos = {"partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Base",
                 "partidas-0-cantidad": "1", "partidas-0-moneda": "MXN", "ficha-observaciones": "",
                 "ficha-fluido": " Jarabe ", "ficha-ph": "7", "ficha-flujo_diseno": "500 GPM"}  # fmt: skip
        self.assertEqual(self.client.post(ruta, datos).status_code, 302)
        ext = Cotizacion.objects.get(pk=cot.pk).venta.partidas.get().coebsa
        self.assertEqual(ext.datos_tecnicos, {"fluido": "Jarabe", "ph": "7", "flujo_diseno": "500 GPM"})
        html = html_pdf(cot)
        for texto in ("Jarabe", "500 GPM", SIN_INFORMACION):
            self.assertIn(texto, html)

    def test_lo_escrito_manda_sobre_el_levantamiento_y_vaciar_un_dato_lo_quita(self):
        lev = Levantamiento.objects.create(razon_social=self.coe, cliente=self.cliente, fluido="Agua")
        self.client.force_login(self.vendedor)
        cot, partida = self.equipo(levantamiento=lev)
        ruta = self.url("cotizacion_acoplamiento", cot.pk, partida.pk)
        base = {"partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Base",
                "partidas-0-cantidad": "1", "partidas-0-moneda": "MXN", "ficha-observaciones": ""}  # fmt: skip
        self.client.post(ruta, {**base, "ficha-fluido": "Vino"})
        self.assertEqual(Cotizacion.objects.get(pk=cot.pk).venta.partidas.get().coebsa.datos_tecnicos, {"fluido": "Vino"})
        self.assertIn("Vino", html_pdf(Cotizacion.objects.get(pk=cot.pk)))

    def test_las_observaciones_y_los_datos_sobreviven_al_guardar_el_editor_y_no_se_pierde_lo_ajeno(self):
        self.client.force_login(self.vendedor)
        cot, partida = self.equipo()
        # Una clave que no es de la aplicación (p. ej. un dato añadido de antes) no la toca esta pantalla.
        s.guardar_ficha_tecnica(cot, self.vendedor, partida, "", {"fluido": "Agua", "extras": [["Norma", "API"]]})
        ruta = self.url("cotizacion_acoplamiento", cot.pk, partida.pk)
        datos = {"partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Base", "partidas-0-cantidad": "1",
                 "partidas-0-moneda": "MXN", "ficha-observaciones": "Con base galvanizada", "ficha-fluido": "Vino",
                 "ficha-npshd": "12 ft"}  # fmt: skip
        self.assertEqual(self.client.post(ruta, datos).status_code, 302)
        ext = Cotizacion.objects.get(pk=cot.pk).venta.partidas.get().coebsa
        esperado = {"fluido": "Vino", "npshd": "12 ft", "extras": [["Norma", "API"]]}
        self.assertEqual((ext.observaciones, ext.datos_tecnicos), ("Con base galvanizada", esperado))
        # Guardar el editor vuelve a crear las partidas: la ficha no se pierde.
        post = {"cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
                "moneda": "MXN", "lugar_entrega": "LAB", "tasa_iva": "16", "vendedor": self.vendedor.pk,
                "cotizacion": cot.pk, "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1",
                "partidas-0-id": partida.pk, "partidas-0-descripcion": "Equipo de bombeo", "partidas-0-cantidad": "1",
                "partidas-0-precio_unitario": "100", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo"}  # fmt: skip
        self.assertEqual(self.client.post(self.url("cotizacion_editar", cot.pk), post).status_code, 302)
        nueva = Cotizacion.objects.get(pk=cot.pk).venta.partidas.get().coebsa
        self.assertEqual((nueva.observaciones, nueva.datos_tecnicos), ("Con base galvanizada", esperado))

    def test_una_partida_sin_equipo_ni_ficha_ni_foto_no_agrega_hoja(self):
        FichaProducto.objects.filter(producto=self.bomba).update(imagen="")
        cot = self.cot()
        self.assertNotIn('<section class="co-ficha">', html_pdf(cot))

    def test_una_partida_con_solo_foto_agrega_hoja_con_la_foto_y_sin_tablas_vacias(self):
        html = html_pdf(self.cot())
        self.assertIn('<section class="co-ficha">', html)
        self.assertIn("data:image/jpeg;base64,", html)
        self.assertNotIn("Datos del fluido", html)

    def test_ficha_tecnica_vacia_dice_sin_informacion(self):
        fluido, operacion, nota = ficha_tecnica.tablas(None, None)
        self.assertTrue(all(valor == SIN_INFORMACION for _, valor in fluido + operacion))
        self.assertEqual(nota, "")

    def test_el_gerente_se_asigna_a_la_empresa_en_configuracion(self):
        from django.urls import reverse

        self.client.force_login(self.gerente)
        r = self.client.get(reverse("configuracion:razon_editar", args=[self.coe.pk]))
        self.assertContains(r, 'name="gerente"')
        self.assertContains(r, "Gunther Espinosa")
        # La cuenta del vendedor ya no lo pide: es de la empresa, no de la persona.
        self.assertNotContains(self.client.get(reverse("configuracion:usuario_editar", args=[self.vendedor.pk])),
                               'name="gerente"')

    def test_el_gerente_es_el_de_la_empresa_de_la_cotizacion_no_el_del_vendedor(self):
        otro = self.usuario("compras", "otro-gerente@prueba.mx")
        otro.first_name = "Otra Gerente"
        otro.save()
        cdm = fabrica.razon("CDM")
        cdm.gerente = otro
        cdm.save()
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=cdm, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "precio_unitario": D("10")}])
        html = html_pdf(cot)
        self.assertIn("Otra Gerente", html)
        self.assertNotIn("Gunther Espinosa", html)

    def test_las_especificaciones_de_cada_componente_salen_en_el_pdf(self):
        FichaProducto.objects.filter(producto=self.motor).update(datos_tecnicos={
            "m_potencia": "75 HP", "m_voltaje": "440 V", "b_rpm": "3600", "extras": [["Certificado", "ATEX"]]})
        FichaProducto.objects.filter(producto=self.bomba).update(datos_tecnicos={
            "fluido": "Agua", "b_rpm": "1750", "b_material_cuerpo": "Hierro fundido"})
        cot, _ = self.equipo()
        html = html_pdf(cot)
        self.assertIn("Especificaciones técnicas", html)
        for texto in ("Potencia (HP): 75 HP", "Voltaje: 440 V", "Certificado: ATEX", "Velocidad (RPM): 1750",
                      "Material del cuerpo: Hierro fundido"):
            self.assertIn(texto, html)
        # Lo que no es de la familia del componente no sale (el motor no lleva las RPM de la bomba).
        self.assertNotIn("Velocidad (RPM): 3600", html)
        # El fluido va en su tabla de siempre, no repetido entre las especificaciones del componente.
        self.assertNotIn("Nombre del fluido: Agua", html)

    def test_sin_especificaciones_no_sale_la_tabla(self):
        cot, _ = self.equipo()
        self.assertNotIn("Especificaciones técnicas", html_pdf(cot))

    def test_la_pantalla_de_acoplamiento_tambien_las_muestra(self):
        FichaProducto.objects.filter(producto=self.motor).update(datos_tecnicos={"m_potencia": "75 HP"})
        cot, partida = self.equipo()
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk]))
        datos = dict(fila for _, filas in r.context["datos_tecnicos"] for fila in filas)
        self.assertEqual(datos.get("Potencia (HP)"), "75 HP")

    def test_sin_observaciones_dice_sin_observaciones_especiales(self):
        cot, _ = self.equipo()
        self.assertIn("Sin observaciones especiales.", html_pdf(cot))

    def test_con_observaciones_no_sale_el_texto_por_defecto(self):
        cot, partida = self.equipo()
        s.guardar_ficha_tecnica(cot, self.vendedor, partida, "Revisar el sello", {})
        html = html_pdf(cot)
        self.assertIn("Revisar el sello", html)
        self.assertNotIn("Sin observaciones especiales.", html)
