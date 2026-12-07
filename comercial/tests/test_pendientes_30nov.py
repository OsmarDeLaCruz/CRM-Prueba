"""Cambios del 30 de noviembre (docs: Cambios_Coebsa-30nov), por bloque."""

import json
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.contactos import servicios as contactos
from djangom.contactos.models import PersonaDeContacto

from comercial import servicios as s
from comercial.models import Cotizacion
from nucleo.tests import fabrica

from .test_vistas_cotizaciones import Pantallas


class EdicionDeClientes(Pantallas):
    """Tarea 2: un dato agregado después al cliente o a su persona sale en el PDF y en la copia."""

    def pdf(self, cot):
        return self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1").content.decode()

    def assertEnPdf(self, texto, cot):
        self.assertIn(texto, self.pdf(cot).split("<body", 1)[1], f"«{texto}» no sale en el PDF de {cot.folio}")

    def test_correo_de_la_persona_agregado_despues(self):
        persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Rosa Pérez")
        cot = self.cot(persona=persona)
        self.client.force_login(self.vendedor)
        self.assertNotIn("rosa@cliente.mx", self.pdf(cot).split("<body", 1)[1])
        r = self.client.post(reverse("catalogos:persona_editar", args=[persona.pk]),
                             {"per-nombre": "Rosa Pérez", "per-correo": "rosa@cliente.mx", "per-telefono": "33 1234 5678"})
        self.assertIn(r.status_code, (200, 302), r.content)
        persona.refresh_from_db()
        self.assertEqual(persona.correo, "rosa@cliente.mx", r.content[:300])
        self.assertEnPdf("rosa@cliente.mx", cot)
        copia = s.duplicar_cotizacion(cot, self.vendedor)
        self.assertEnPdf("rosa@cliente.mx", copia)

    def test_correo_del_cliente_agregado_despues(self):
        cot = self.cot()
        contactos.actualizar(self.cliente, self.vendedor, {"correo": "compras@cliente.mx"})
        self.client.force_login(self.vendedor)
        self.assertEnPdf("compras@cliente.mx", cot)
        self.assertEnPdf("compras@cliente.mx", s.duplicar_cotizacion(cot, self.vendedor))

    def test_se_edita_el_cliente_por_la_pantalla_y_sale_en_pdf_y_copia(self):
        cot = self.cot()
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        url = reverse("catalogos:cliente_editar", args=[self.cliente.pk])
        datos = {"tipo": "empresa", "nombre": self.cliente.nombre, "es_cliente": "on", "correo": "nuevo@cliente.mx",
                 "telefono": "33 4444 5555", "ficha-moneda": "MXN", "ficha-codigo": "C9999",
                 "ficha-dias_credito": "30"}  # fmt: skip
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.correo, "nuevo@cliente.mx")
        self.assertEnPdf("nuevo@cliente.mx", cot)
        self.assertEnPdf("33 4444 5555", cot)
        self.assertEnPdf("nuevo@cliente.mx", s.duplicar_cotizacion(cot, self.vendedor))

    def test_con_persona_manda_la_persona_no_el_cliente(self):
        contactos.actualizar(self.cliente, self.vendedor, {"correo": "general@cliente.mx"})
        persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Rosa", correo="rosa@cliente.mx")
        cot = self.cot(persona=persona)
        self.client.force_login(self.vendedor)
        self.assertEnPdf("rosa@cliente.mx", cot)
        self.assertNotIn("general@cliente.mx", self.pdf(cot))


class PrecioDeLaPartida(Pantallas):
    """Tarea 3: el precio de la partida no es obligatorio; con acoplamiento se precarga con la suma de sus piezas y se
    puede editar. Mientras nadie lo escriba, sigue a las piezas."""

    PIEZAS = [{"descripcion": "Base", "cantidad": D("2"), "costo_unitario": D("100"), "moneda": "MXN"},
              {"descripcion": "Cople", "cantidad": D("1"), "costo_unitario": D("50.5"), "moneda": "MXN"}]  # fmt: skip

    def guardar(self, **partida):
        return s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                    partidas=[{"descripcion": "Equipo armado", "cantidad": 2, **partida}])  # fmt: skip

    def test_sin_precio_toma_la_suma_de_las_piezas(self):
        cot = self.guardar(componentes=self.PIEZAS)
        p = cot.venta.partidas.get()
        self.assertEqual(p.precio_unitario, D("250.50"))
        self.assertEqual(cot.venta.subtotal, D("501.00"))
        self.assertTrue(p.coebsa.precio_automatico)

    def test_precio_escrito_se_respeta(self):
        cot = self.guardar(componentes=self.PIEZAS, precio_unitario=D("900"))
        p = cot.venta.partidas.get()
        self.assertEqual(p.precio_unitario, D("900"))
        self.assertFalse(p.coebsa.precio_automatico)

    def test_descripcion_libre_sin_piezas_ni_precio_se_guarda_en_cero_y_espera_su_acoplamiento(self):
        cot = self.guardar()
        p = cot.venta.partidas.get()
        self.assertEqual(p.precio_unitario, D("0"))
        self.assertTrue(p.coebsa.precio_automatico)
        s.guardar_componentes(cot, self.vendedor, p, self.PIEZAS)
        p.refresh_from_db()
        self.assertEqual(p.precio_unitario, D("250.50"))

    def test_al_cambiar_las_piezas_el_precio_automatico_las_sigue(self):
        cot = self.guardar(componentes=self.PIEZAS)
        partida = cot.venta.partidas.get()
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "Base", "cantidad": D("3"), "costo_unitario": D("100"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        cot.venta.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("300.00"))
        self.assertEqual(cot.venta.subtotal, D("600.00"))

    def test_al_cambiar_las_piezas_el_precio_escrito_no_se_mueve(self):
        cot = self.guardar(componentes=self.PIEZAS, precio_unitario=D("900"))
        partida = cot.venta.partidas.get()
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "Base", "cantidad": D("3"), "costo_unitario": D("100"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("900"))

    def test_acoplamiento_en_dolares_se_convierte_a_la_moneda_de_la_cotizacion(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, partidas=[
            {"descripcion": "Equipo", "cantidad": 1, "componentes": [
                {"descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D("10"), "moneda": "USD"}]}],
            datos={"cliente": self.cliente, "moneda": "MXN"})  # fmt: skip
        self.assertGreater(cot.venta.partidas.get().precio_unitario, D("10"))


class PrecioEnElEditor(Pantallas):
    def editar(self, cot, partida, **renglon):
        datos = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
            "partidas-0-descripcion": "Instalación", "partidas-0-cantidad": "1", "partidas-0-ORDER": "1",
            **{f"partidas-0-{k}": v for k, v in renglon.items()},
        }  # fmt: skip
        return self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), datos)

    def preparar(self):
        self.client.force_login(self.vendedor)
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Instalación", "cantidad": 1, "precio_unitario": D("250")}])  # fmt: skip
        partida = cot.venta.partidas.get()
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "Mano de obra", "cantidad": D("2"), "costo_unitario": D("75"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("250"))  # escrito a mano: las piezas no lo mueven
        return cot, partida

    def test_vaciar_el_precio_lo_vuelve_la_suma_de_las_piezas(self):
        cot, partida = self.preparar()
        self.assertEqual(self.editar(cot, partida, precio_unitario="").status_code, 302)
        partida = cot.venta.partidas.get()  # el editor vuelve a crear las partidas
        self.assertEqual(partida.precio_unitario, D("150.00"))
        self.assertTrue(partida.coebsa.precio_automatico)
        self.assertEqual(partida.componentes.count(), 1)  # el acoplamiento se conserva al editar

    def test_el_precio_automatico_se_ve_en_el_renglon_y_se_conserva(self):
        cot, partida = self.preparar()
        self.editar(cot, partida, precio_unitario="")
        partida = cot.venta.partidas.get()
        r = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(r, 'name="partidas-0-precio_auto"')
        self.assertContains(r, 'value="150.00"')
        # Reenviar el renglón tal cual lo pintó (precio = precio_auto) lo deja automático.
        self.editar(cot, partida, precio_unitario="150.00", precio_auto="150.0000")
        self.assertTrue(cot.venta.partidas.get().coebsa.precio_automatico)

    def test_escribir_otro_precio_lo_deja_manual_y_ya_no_sigue_a_las_piezas(self):
        cot, partida = self.preparar()
        self.editar(cot, partida, precio_unitario="")
        self.editar(cot, cot.venta.partidas.get(), precio_unitario="400", precio_auto="150.0000")
        partida = cot.venta.partidas.get()
        self.assertEqual(partida.precio_unitario, D("400"))
        self.assertFalse(partida.coebsa.precio_automatico)
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "Mano de obra", "cantidad": D("4"), "costo_unitario": D("75"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("400"))

    def test_renglon_libre_sin_precio_se_guarda_sin_error(self):
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("comercial:cotizacion_nueva"), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Algo",
            "partidas-0-cantidad": "1", "partidas-0-ORDER": "1"})  # fmt: skip
        self.assertEqual(r.status_code, 302)  # el precio no es obligatorio: se llena con el acoplamiento


class AcoplamientoSinPrecio(Pantallas):
    """Tarea 4: un acoplamiento no pide precio (es el total de sus piezas) y el precio no se queda con un valor viejo."""

    def test_acoplamiento_nuevo_se_guarda_sin_precio_y_toma_la_suma_al_capturar_las_piezas(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "tipo": "equipo"}])  # fmt: skip
        partida = cot.venta.partidas.get()
        self.assertEqual(partida.precio_unitario, D("0"))
        self.assertTrue(partida.coebsa.precio_automatico)
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "A", "cantidad": D("1"), "costo_unitario": D("7500"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("7500.00"))
        # Se cambian las piezas: el precio no se queda con el valor de antes.
        s.guardar_componentes(cot, self.vendedor, partida, [
            {"descripcion": "A", "cantidad": D("1"), "costo_unitario": D("3200"), "moneda": "MXN"}])  # fmt: skip
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("3200.00"))
        self.assertEqual(s.partidas_bajo_costo(cot), [])

    def test_producto_de_catalogo_sin_precio_ni_piezas_sigue_pidiendo_el_precio(self):
        from djangom.catalogo.models import Producto

        sin_precio = Producto.objects.create(codigo="SIN-P", nombre="Sin precio", precio=0)
        with self.assertRaises(ValidationError):
            s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                 partidas=[{"producto": sin_precio, "cantidad": 1}])  # fmt: skip

    def test_el_editor_deja_guardar_un_acoplamiento_sin_precio(self):
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("comercial:cotizacion_nueva"), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Equipo armado",
            "partidas-0-cantidad": "1", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo"})  # fmt: skip
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["formset"].errors)


class MarcaDelAcoplamiento(Pantallas):
    """Tarea 5: el acoplamiento no captura marca (va en cada producto); la partida toma la de sus piezas."""

    def test_la_marca_capturada_en_un_acoplamiento_se_ignora_y_sale_de_las_piezas(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "tipo": "equipo", "marca": "Inventada",
                                              "componentes": [{"descripcion": "Bomba", "cantidad": D("1"),
                                                               "costo_unitario": D("10"), "moneda": "MXN", "marca": "KSB"}]}])  # fmt: skip
        self.assertEqual(cot.venta.partidas.get().coebsa.marca, "KSB")

    def test_una_partida_normal_conserva_su_marca(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Flete", "cantidad": 1, "precio_unitario": D("5"), "marca": "DHL"}])  # fmt: skip
        self.assertEqual(cot.venta.partidas.get().coebsa.marca, "DHL")

    def test_el_renglon_de_un_acoplamiento_no_pinta_el_campo_marca(self):
        self.client.force_login(self.vendedor)
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "tipo": "equipo"},
                                             {"descripcion": "Flete", "cantidad": 1, "precio_unitario": D("5")}])  # fmt: skip
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        marcas = [m for m in html.split('data-co-marca-partida')[1:]]
        self.assertEqual(len(marcas), 3)  # dos renglones y la plantilla vacía
        self.assertTrue(marcas[0].lstrip().startswith("hidden"))
        self.assertFalse(marcas[1].lstrip().startswith("hidden"))


class DesplegableDeMarcasEnElAcoplamiento(Pantallas):
    """Tarea 6: la pieza del acoplamiento ofrece las marcas del catálogo, también en las filas que se agregan."""

    def test_el_campo_marca_de_cada_pieza_lleva_el_desplegable(self):
        from almacen.models import Marca

        Marca.objects.create(nombre="Goulds")
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_acoplamiento",
                                       args=[cot.pk, cot.venta.partidas.first().pk])).content.decode()
        self.assertIn('<datalist id="co-marcas"><option value="Goulds"></datalist>', html)
        # La fila de la plantilla («Agregar producto/componente») y las existentes apuntan al mismo desplegable.
        self.assertGreaterEqual(html.count('list="co-marcas"'), 2)


class BotonesRenombrados(Pantallas):
    """Tarea 7: «Agregar producto/componente» y el botón del acoplamiento vacío dicen qué hacer."""

    def test_pantalla_de_acoplamiento(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_acoplamiento",
                                       args=[cot.pk, cot.venta.partidas.first().pk])).content.decode()
        self.assertIn("Agregar producto/componente</button>", html)
        self.assertNotIn("Agregar fila", html)

    def test_el_boton_de_un_acoplamiento_vacio_y_uno_con_piezas(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        self.assertIn("Agrega aquí los productos de este acoplamiento", html)
        s.guardar_componentes(cot, self.vendedor, cot.venta.partidas.first(), [
            {"descripcion": "A", "cantidad": D("1"), "costo_unitario": D("5"), "moneda": "MXN"}])  # fmt: skip
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        renglon = html.split("data-co-acoplamiento>", 1)[1].split("</button>", 1)[0]
        self.assertIn('data-co-acople-vacio hidden', renglon)
        self.assertIn("Acoplamiento (<span data-co-acople-n>1</span>)", renglon)


class UnTiempoDeEntrega(Pantallas):
    """Tarea 8: en un acoplamiento solo hay un tiempo de entrega, el de la partida; las piezas ya no lo piden."""

    def abrir(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        partida = cot.venta.partidas.first()
        return cot, partida, reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk])

    def test_la_pantalla_del_acoplamiento_no_pide_entrega_por_pieza(self):
        _, _, url = self.abrir()
        html = self.client.get(url).content.decode()
        self.assertNotIn("tiempo_entrega", html)
        self.assertNotIn("Tiempo de entrega", html.split("co-ficha-tecnica")[0])

    def test_guardar_piezas_no_toca_la_entrega_de_la_partida(self):
        cot, partida, url = self.abrir()
        s.guardar_cotizacion(cot, self.vendedor, partidas=[
            {"producto": self.bomba, "cantidad": 2, "precio_unitario": D("1000"), "tiempo_entrega": "3 semanas"},
            {"descripcion": "Flete", "cantidad": 1, "precio_unitario": D("500")}], datos={})  # fmt: skip
        partida = cot.venta.partidas.first()
        r = self.client.post(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk]), {
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Cople",
            "partidas-0-cantidad": "1", "partidas-0-costo_unitario": "5", "partidas-0-moneda": "MXN",
            "partidas-0-tipo": "pza", "ficha-observaciones": ""})  # fmt: skip
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["formset"].errors)
        partida.refresh_from_db()
        self.assertEqual(partida.coebsa.tiempo_entrega, "3 semanas")
        self.assertEqual(partida.componentes.get().tiempo_entrega, "")


class TipoDeCambioAlCambiarDeMoneda(Pantallas):
    """Tarea 9: al cambiar de moneda el editor convierte los precios y llena el tipo de cambio de la moneda nueva."""

    def corre_node(self, codigo: str) -> str:
        import shutil
        import subprocess
        from pathlib import Path

        if shutil.which("node") is None:
            self.skipTest("sin node")
        js = Path(__file__).resolve().parents[1] / "static" / "comercial" / "conversion_moneda.js"
        r = subprocess.run(["node", "-e", f"const m=require({json.dumps(js.as_posix())});{codigo}"],
                           capture_output=True, text=True, check=True)  # fmt: skip
        return r.stdout.strip()

    def test_conversion_entre_monedas(self):
        salida = self.corre_node(
            "const c=m.convertir;console.log([c('1000','MXN','1','USD','20'),c('50','USD','20','MXN','1'),"
            "c('100','USD','20','EUR','22'),c('10','USD','20','USD','20'),c('10','MXN','1','USD',''),"
            "c('x','MXN','1','USD','20'),c('0.01','MXN','1','USD','18.5')].join('|'))")
        self.assertEqual(salida, "50.00|1000.00|90.91|10.00|||0.00")

    def test_el_editor_trae_los_tipos_de_cambio_y_el_script(self):
        from nucleo.montos import tipo_cambio_de

        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_nueva")).content.decode()
        self.assertIn("comercial/conversion_moneda.js", html)
        self.assertLess(html.index("conversion_moneda.js"), html.index("comercial/cotizaciones.js"))
        self.assertIn("data-co-tcs=", html)
        self.assertIn(f"&quot;USD&quot;: &quot;{tipo_cambio_de('USD')}&quot;", html)

    def test_guardar_en_dolares_con_precios_ya_convertidos(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, partidas=[
            {"descripcion": "Equipo", "cantidad": 1, "precio_unitario": D("50.00")}],
            datos={"cliente": self.cliente, "moneda": "USD", "tipo_cambio": D("20")})  # fmt: skip
        self.assertEqual((cot.venta.moneda, cot.venta.partidas.get().precio_unitario), ("USD", D("50.0000")))


class TipoDeLaPartida(Pantallas):
    """Tarea 10: el tipo que se guarda se vuelve a ver y el PDF pone «Acoplamiento» en lugar del código (nunca
    «Descripción libre»)."""

    def armar(self):
        return s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente}, partidas=[
            {"producto": self.bomba, "cantidad": 1},
            {"descripcion": "Equipo armado", "cantidad": 1, "tipo": "equipo", "precio_unitario": D("900")},
            {"descripcion": "Flete", "cantidad": 1, "precio_unitario": D("50")}])  # fmt: skip

    def test_el_pdf_etiqueta_el_acoplamiento_y_no_dice_descripcion_libre(self):
        cot = self.armar()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1").content.decode()
        cuerpo = html.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        self.assertIn("<td>00-1030-55</td>", cuerpo)
        self.assertIn("<td>Acoplamiento</td>", cuerpo)
        self.assertNotIn("Descripción libre", html)
        self.assertEqual(cuerpo.count("<td></td>"), 1)  # el flete, sin código ni etiqueta

    def test_lo_guardado_se_vuelve_a_ver_en_el_editor_y_en_el_detalle(self):
        cot = self.armar()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        elegidas = [m.split("</option>")[0] for m in html.split('<option value="equipo" selected>')[1:]]
        self.assertEqual(len(elegidas), 1)
        self.assertIn('<option value="libre" selected>', html)
        self.assertIn('<option value="catalogo" selected>', html)
        detalle = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode()
        self.assertIn("Acoplamiento", detalle)

    def test_cambiar_el_tipo_en_el_editor_se_guarda(self):
        cot = self.armar()
        self.client.force_login(self.vendedor)
        partida = cot.venta.partidas.get(descripcion="Flete")
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
            "partidas-0-descripcion": "Flete", "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "50",
            "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertEqual(cot.venta.partidas.get().coebsa.tipo, "equipo")
        html = self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1").content.decode()
        self.assertIn("<td>Acoplamiento</td>", html)


class MargenDeLaCotizacion(Pantallas):
    """Tarea 11: tablita con costo, % de margen sugerido y precio de venta sugerido; el margen del producto se aplica."""

    def setUp(self):
        super().setUp()
        from almacen.models import FichaProducto

        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"margen_sugerido": D("15")})
        self.direccion = self.usuario("direccion", "dir@prueba.mx")

    def equipo(self, **partida):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "tipo": "equipo", **partida}])  # fmt: skip
        return cot, cot.venta.partidas.get()

    def piezas(self, costo="200"):
        return [{"producto": self.bomba, "descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D(costo),
                 "moneda": "MXN"}]  # fmt: skip

    def test_el_margen_del_producto_se_aplica_al_precio_sugerido_del_acoplamiento(self):
        cot, partida = self.equipo()
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("230.00"))  # 200 + 15 %
        self.assertIsNone(partida.coebsa.margen_porcentaje)  # sin margen propio: el del producto, al momento

    def test_un_margen_propio_manda_sobre_el_del_producto(self):
        cot, partida = self.equipo(margen_porcentaje=D("40"))
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("280.00"))
        self.assertEqual(partida.coebsa.margen_porcentaje, D("40"))

    def test_un_precio_escrito_no_lo_mueve_el_margen(self):
        cot, partida = self.equipo(precio_unitario=D("900"), margen_porcentaje=D("40"))
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        partida.refresh_from_db()
        self.assertEqual(partida.precio_unitario, D("900"))

    def test_sin_margen_conocido_el_precio_es_la_suma(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "componentes": [
                                       {"descripcion": "Pieza", "cantidad": D("1"), "costo_unitario": D("200"),
                                        "moneda": "MXN"}]}])  # fmt: skip
        self.assertEqual(cot.venta.partidas.get().precio_unitario, D("200.00"))

    def test_la_tablita_se_ve_solo_con_permiso_de_costos_y_el_margen_no_se_pierde(self):
        cot, partida = self.equipo(margen_porcentaje=D("40"))
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        ruta = reverse("comercial:cotizacion_editar", args=[cot.pk])
        self.client.force_login(self.direccion)
        html = self.client.get(ruta).content.decode()
        self.assertIn("data-co-margen-pct", html)
        self.assertIn("Precio de venta sugerido", html)
        self.assertIn('value="40.00"', html)
        self.client.force_login(self.vendedor)
        html = self.client.get(ruta).content.decode()
        self.assertNotIn("Precio de venta sugerido", html)
        self.assertNotIn("margen_porcentaje", html)  # ni oculto: con el precio dejaría sacar el costo

    def test_quien_no_ve_costos_no_cambia_ni_borra_el_margen(self):
        cot, partida = self.equipo(margen_porcentaje=D("40"))
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
            "partidas-0-descripcion": "Equipo", "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "280",
            "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo", "partidas-0-margen_porcentaje": "1"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertEqual(cot.venta.partidas.get().coebsa.margen_porcentaje, D("40.00"))

    def test_el_editor_guarda_el_margen_escrito(self):
        cot, partida = self.equipo()
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        self.client.force_login(self.direccion)
        partida = cot.venta.partidas.get()
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
            "partidas-0-descripcion": "Equipo", "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "",
            "partidas-0-precio_auto": "230.0000", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo",
            "partidas-0-margen_porcentaje": "50"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        partida = cot.venta.partidas.get()
        self.assertEqual((partida.coebsa.margen_porcentaje, partida.precio_unitario), (D("50.00"), D("300.00")))

    def test_la_vista_previa_trae_costo_y_margen_sugerido_solo_con_costos(self):
        cot, partida = self.equipo()
        s.guardar_componentes(cot, self.vendedor, partida, self.piezas())
        datos = {"cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
                 "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
                 "cotizacion": cot.pk, "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1",
                 "partidas-0-id": cot.venta.partidas.get().pk, "partidas-0-descripcion": "Equipo",
                 "partidas-0-cantidad": "1", "partidas-0-ORDER": "1", "partidas-0-tipo": "equipo"}  # fmt: skip
        self.client.force_login(self.direccion)
        r = self.client.post(reverse("comercial:cotizacion_calcular"), datos)
        self.assertIn('"costo_base": "200.00"', r.json()["totales"])
        self.assertIn('"margen_sug": "15.00"', r.json()["totales"])
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("comercial:cotizacion_calcular"), datos)
        self.assertIn('"costo_base": ""', r.json()["totales"])


class ScriptsDeComercial(Pantallas):
    def test_los_scripts_del_editor_no_tienen_errores_de_sintaxis(self):
        import shutil
        import subprocess
        from pathlib import Path

        if shutil.which("node") is None:
            self.skipTest("sin node")
        carpeta = Path(__file__).resolve().parents[1] / "static" / "comercial"
        for js in sorted(carpeta.glob("*.js")):
            r = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{js.name}: {r.stderr[:300]}")


class EdicionSinPaginaVieja(Pantallas):
    """Tarea 12: lo que se edita se ve al volver, sin refrescar: el editor, el acoplamiento y el detalle no se guardan
    en la caché del navegador y, si vuelven de la de ida y vuelta, se recargan."""

    def test_las_pantallas_de_la_cotizacion_no_se_cachean_y_se_recargan_al_volver(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        partida = cot.venta.partidas.first()
        for destino in (reverse("comercial:cotizacion_nueva"), reverse("comercial:cotizacion_editar", args=[cot.pk]),
                        reverse("comercial:cotizacion_detalle", args=[cot.pk]),
                        reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk])):
            r = self.client.get(destino)
            self.assertIn("no-store", r.headers["Cache-Control"], destino)
            self.assertContains(r, "comercial/al_volver.js")

    def test_el_cambio_guardado_se_ve_en_la_siguiente_carga(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        partida = cot.venta.partidas.first()
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk,
            "partidas-0-producto": self.bomba.pk, "partidas-0-descripcion": "Descripción nueva del producto",
            "partidas-0-cantidad": "2", "partidas-0-precio_unitario": "1000", "partidas-0-ORDER": "1"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        for destino in (reverse("comercial:cotizacion_editar", args=[cot.pk]),
                        reverse("comercial:cotizacion_detalle", args=[cot.pk])):
            self.assertContains(self.client.get(destino), "Descripción nueva del producto")


class DosPdf(Pantallas):
    """Tarea 13: PDF de borrador (con marca de agua) y PDF final (sin marca), sin marcar la cotización como enviada."""

    def html(self, cot, **consulta):
        extra = "".join(f"&{k}={v}" for k, v in consulta.items())
        return self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1" + extra).content.decode()

    def test_borrador_con_marca_y_final_sin_marca_con_la_cotizacion_en_borrador(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        self.assertIn('<div class="dm-doc-sello"', self.html(cot, version="borrador"))
        final = self.html(cot, version="final")
        self.assertNotIn('<div class="dm-doc-sello"', final)
        self.assertNotIn('<body class="dm-doc dm-doc-cancelada"', final)
        cot.refresh_from_db()
        self.assertEqual(cot.estado, "borrador")  # pedir el final no la marca como enviada

    def test_sin_version_se_comporta_como_antes(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        self.assertIn('<div class="dm-doc-sello"', self.html(cot))
        s.cambiar_estado(cot, self.vendedor, "enviada")
        self.assertNotIn('<div class="dm-doc-sello"', self.html(cot))

    def test_el_borrador_tambien_se_puede_pedir_de_una_cotizacion_enviada(self):
        cot = self.cot()
        s.cambiar_estado(cot, self.vendedor, "enviada")
        self.client.force_login(self.vendedor)
        self.assertIn('<div class="dm-doc-sello"', self.html(cot, version="borrador"))

    def test_el_pdf_real_se_descarga_con_el_nombre_de_cada_version(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        base = reverse("comercial:cotizacion_pdf", args=[cot.pk])
        borrador = self.client.get(base + "?descargar=1&version=borrador")
        final = self.client.get(base + "?descargar=1&version=final")
        if borrador.status_code != 200:
            self.skipTest("sin WeasyPrint en este equipo")
        self.assertIn("(borrador)", borrador["Content-Disposition"])
        self.assertNotIn("(borrador)", final["Content-Disposition"])
        self.assertTrue(final.content.startswith(b"%PDF"))

    def test_el_detalle_ofrece_las_dos_opciones(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode()
        for texto in ("Borrador (con marca de agua)", "Final (sin marca)", "version=borrador", "version=final"):
            self.assertIn(texto, html)


class LevantamientoYCotizacion(Pantallas):
    """Tarea 16: crear la cotización desde un levantamiento o ligarla a uno, y que herede sus datos."""

    def setUp(self):
        super().setUp()
        self.persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Rosa Pérez", correo="r@c.mx")
        self.lev = s.crear_levantamiento(self.vendedor, razon_social=self.coe, datos={
            "cliente": self.cliente, "persona": self.persona, "aplicacion": "Transferencia de leche", "fluido": "Leche",
            "flujo_valor": D("120"), "flujo_unidad": "m3/h", "planta": "Planta Lagos"})  # fmt: skip
        self.client.force_login(self.vendedor)

    def test_la_cotizacion_nace_del_levantamiento_con_sus_datos(self):
        r = self.client.get(reverse("comercial:cotizacion_nueva") + f"?levantamiento={self.lev.pk}")
        self.assertEqual(r.status_code, 200)
        inicial = r.context["form"].initial
        self.assertEqual((inicial["cliente"], inicial["persona"], inicial["levantamiento"], inicial["atencion_a"]),
                         (self.cliente.pk, self.persona.pk, self.lev.pk, "Rosa Pérez"))
        self.assertIn(self.lev.folio, inicial["notas_internas"])
        self.assertIn("Transferencia de leche", inicial["notas_internas"])
        renglon = r.context["formset"].initial[0]
        self.assertEqual((renglon["descripcion"], renglon["tipo"]), ("Equipo de bombeo para Transferencia de leche", "equipo"))
        self.assertContains(r, f'<option value="{self.lev.pk}" data-cliente="{self.cliente.pk}"')
        self.assertRegex(r.content.decode(), rf'<option value="{self.lev.pk}" data-cliente="{self.cliente.pk}"[^>]*selected')

    def test_sin_levantamiento_la_cotizacion_nueva_sigue_igual(self):
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        self.assertEqual(r.context["formset"].initial, [{"cantidad": 1, "ORDER": 1}])
        self.assertNotRegex(r.content.decode(), rf'<option value="{self.lev.pk}" data-cliente="{self.cliente.pk}"[^>]*selected')

    def test_ligar_uno_existente_desde_el_editor_y_la_ficha_hereda_sus_datos_tecnicos(self):
        cot = self.cot(persona=self.persona)
        self.assertIsNone(cot.levantamiento)
        datos = {"cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
                 "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
                 "levantamiento": self.lev.pk, "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "1",
                 "partidas-0-id": cot.venta.partidas.first().pk, "partidas-0-producto": self.bomba.pk,
                 "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "100", "partidas-0-ORDER": "1"}  # fmt: skip
        r = self.client.post(reverse("comercial:cotizacion_editar", args=[cot.pk]), datos)
        self.assertEqual(r.status_code, 302)
        cot.refresh_from_db()
        self.assertEqual(cot.levantamiento_id, self.lev.pk)
        partida = cot.venta.partidas.get()
        form = self.client.get(reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, partida.pk])).context["ficha_form"]
        self.assertEqual((form["fluido"].value(), form["flujo_diseno"].value()), ("Leche", "120 m3/h"))
        self.assertContains(self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])),
                            f'<option value="{self.lev.pk}"')

    def test_un_levantamiento_de_otro_cliente_no_se_liga(self):
        otro = fabrica.cliente("Otro Cliente SA")
        self.cot()
        datos = {"cliente": otro.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
                 "moneda": "MXN", "lugar_entrega": "LAB", "vendedor": self.vendedor.pk, "tasa_iva": "16",
                 "levantamiento": self.lev.pk, "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0",
                 "partidas-0-descripcion": "X", "partidas-0-cantidad": "1", "partidas-0-precio_unitario": "1",
                 "partidas-0-ORDER": "1"}  # fmt: skip
        r = self.client.post(reverse("comercial:cotizacion_nueva"), datos)
        self.assertEqual(r.status_code, 422)
        self.assertIn("levantamiento", r.context["form"].errors)
        self.assertEqual(Cotizacion.objects.count(), 1)


class CuestionarioRemoto(Pantallas):
    """Tarea 17: el cliente llena el levantamiento a distancia con un enlace, que se pide desde la cotización."""

    def pedir(self, cot, usuario=None):
        self.client.force_login(usuario or self.vendedor)
        return self.client.post(reverse("comercial:cotizacion_levantamiento", args=[cot.pk]))

    def test_se_crea_el_levantamiento_con_los_datos_de_la_cotizacion_y_su_enlace(self):
        persona = PersonaDeContacto.objects.create(contacto=self.cliente, nombre="Rosa", correo="r@c.mx")
        cot = self.cot(persona=persona)
        r = self.pedir(cot)
        cot.refresh_from_db()
        lev = cot.levantamiento
        self.assertIsNotNone(lev)
        self.assertRedirects(r, reverse("comercial:levantamiento_detalle", args=[lev.pk]) + "#enlace",
                             fetch_redirect_response=False)
        self.assertEqual((lev.cliente, lev.persona, lev.vendedor, lev.razon_social),
                         (self.cliente, persona, self.vendedor, self.coe))
        self.assertTrue(lev.enlace_vigente)
        detalle = self.client.get(reverse("comercial:levantamiento_detalle", args=[lev.pk]))
        self.assertContains(detalle, reverse("levantamiento_publico", args=[lev.token]))
        self.assertContains(detalle, "data-co-copiar")

    def test_el_enlace_abre_sin_cuenta_y_el_cliente_lo_llena_y_lo_envia(self):
        cot = self.cot()
        self.pedir(cot)
        lev = Cotizacion.objects.get(pk=cot.pk).levantamiento
        anonimo = self.client_class()
        publica = reverse("levantamiento_publico", args=[lev.token])
        self.assertEqual(anonimo.get(publica).status_code, 200)
        r = anonimo.post(publica, {"accion": "enviar", "aplicacion": "Transferencia de crema", "fluido": "Crema"})
        self.assertContains(r, "Solicitud enviada")
        lev.refresh_from_db()
        self.assertEqual((lev.aplicacion, lev.fluido, lev.estado), ("Transferencia de crema", "Crema", "en_revision_tecnica"))
        self.assertEqual(anonimo.get(publica).status_code, 404)  # enviado: el enlace deja de servir

    def test_pedirlo_otra_vez_retoma_el_mismo_levantamiento(self):
        cot = self.cot()
        self.pedir(cot)
        primero = Cotizacion.objects.get(pk=cot.pk).levantamiento
        self.pedir(cot)
        self.assertEqual(Cotizacion.objects.get(pk=cot.pk).levantamiento, primero)
        self.assertEqual(type(primero).objects.count(), 1)

    def test_el_boton_sale_en_el_detalle_solo_con_permiso(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode()
        self.assertIn("Pedir el levantamiento al cliente", html)
        self.client.force_login(self.usuario("compras", "c9@prueba.mx"))
        self.assertNotIn("Pedir el levantamiento al cliente",
                         self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode())

    def test_una_cotizacion_ya_enviada_no_crea_un_levantamiento_nuevo(self):
        cot = self.cot()
        s.cambiar_estado(cot, self.vendedor, "enviada")
        self.pedir(cot)
        self.assertIsNone(Cotizacion.objects.get(pk=cot.pk).levantamiento)

    def test_ajena_da_404(self):
        cot = self.cot(usuario=self.otro)
        r = self.pedir(cot)
        self.assertEqual(r.status_code, 404)


class ListaDeProductosVisible(Pantallas):
    """Tarea 20 del 30 de noviembre: el desplegable de productos se ve completo aunque el renglón esté abajo."""

    def test_el_editor_y_el_acoplamiento_cargan_el_script_que_la_deja_a_la_vista(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        for destino in (reverse("comercial:cotizacion_nueva"), reverse("comercial:cotizacion_editar", args=[cot.pk]),
                        reverse("comercial:cotizacion_acoplamiento", args=[cot.pk, cot.venta.partidas.first().pk])):
            self.assertContains(self.client.get(destino), "comercial/lista_visible.js")

    def test_el_script_vigila_la_lista_del_buscador(self):
        from pathlib import Path

        js = (Path(__file__).resolve().parents[1] / "static" / "comercial" / "lista_visible.js").read_text(encoding="utf-8")
        self.assertIn('.dm-documento-combo [role="listbox"]', js)
        self.assertIn("window.scrollBy", js)


class PrecioCostoYMargenJuntos(Pantallas):
    """Costo por unidad, margen y precio sugerido van en una pila bajo el precio unitario; la cotización avisa de lo que
    sigue en $0 y el costo interno del acoplamiento se actualiza al agregar productos."""

    def test_la_pila_esta_dentro_de_la_columna_del_precio_en_el_orden_costo_margen_sugerido(self):
        cot = self.cot()
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        html = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk])).content.decode()
        renglon = html.split('data-dm-documento-renglon data-prefijo="partidas-0"')[1].split("co-cot-extra", 1)[0]
        precio, pila = renglon.index('name="partidas-0-precio_unitario"'), renglon.index("data-co-margen")
        self.assertLess(precio, pila)
        self.assertNotIn("<table", renglon[pila - 40:])
        costo = renglon.index("data-co-margen-costo")
        margen = renglon.index("data-co-margen-pct")
        sugerido = renglon.index("data-co-margen-precio")
        self.assertLess(costo, margen)
        self.assertLess(margen, sugerido)
        # Antes de la columna del importe: la pila va al lado del precio, no abajo del renglón.
        self.assertLess(pila, renglon.index("data-dm-documento-importe"))

    def test_el_detalle_avisa_de_las_partidas_en_cero(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1},
                                             {"descripcion": "Flete", "cantidad": 1, "precio_unitario": D("5")}])  # fmt: skip
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode()
        self.assertIn("Partida sin precio.", html)
        self.assertIn("La partida 1 está en $0", html)
        s.guardar_componentes(cot, self.vendedor, cot.venta.partidas.first(), [
            {"descripcion": "A", "cantidad": D("1"), "costo_unitario": D("9"), "moneda": "MXN"}])  # fmt: skip
        self.assertNotIn("sin precio.", self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])).content.decode())

    def test_el_acoplamiento_trae_lo_que_el_script_necesita_para_el_costo_en_vivo(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        html = self.client.get(reverse("comercial:cotizacion_acoplamiento",
                                       args=[cot.pk, cot.venta.partidas.first().pk])).content.decode()
        for texto in ("data-co-costo-interno", 'data-co-moneda="MXN"', "data-co-tcs=", "data-co-tc="):
            self.assertIn(texto, html)


class CostoInternoDesdeLaPrimeraPieza(Pantallas):
    """La primera fila del acoplamiento llega sin cantidad (solo las agregadas traen 1): cuenta como 1, igual que al guardar."""

    def test_el_script_cuenta_la_cantidad_vacia_como_uno(self):
        from pathlib import Path

        js = (Path(__file__).resolve().parents[1] / "static" / "comercial" / "acoplamiento.js").read_text(encoding="utf-8")
        self.assertIn("function cantidadDe", js)
        self.assertIn("Number.isNaN(c) ? 1 : c", js)

    def test_el_costo_interno_del_servidor_cuenta_la_cantidad_vacia_como_uno(self):
        from comercial.forms_cotizaciones import ComponentesFormSet
        from comercial.vistas_cotizaciones_editor import _costo_interno

        cot = self.cot()
        formset = ComponentesFormSet(initial=[{"descripcion": "A", "costo_unitario": D("120"), "moneda": "MXN"}], prefix="partidas")
        self.assertEqual(_costo_interno(formset, cot.venta), D("120.00"))


class ClienteSinDatosFiscalesEnElCatalogo(Pantallas):
    """El aviso del alta rápida («Faltan datos para facturar») también sale en la lista de clientes del catálogo."""

    def test_la_lista_marca_al_cliente_sin_rfc_o_sin_datos_fiscales(self):
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        html = self.client.get(reverse("catalogos:clientes")).content.decode()
        self.assertIn("Faltan datos para facturar", html)
