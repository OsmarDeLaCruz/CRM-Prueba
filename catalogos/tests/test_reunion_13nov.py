"""Acuerdos de la reunión del 13 de noviembre en productos: las especificaciones técnicas se capturan en el producto."""

from django.urls import reverse
from djangom.contactos.models import Contacto

from almacen.models import FichaProducto
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class EspecificacionesTecnicas(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.prod = fabrica.producto("BOM-1", precio="100", costo="60")
        FichaProducto.objects.update_or_create(producto=self.prod, defaults={"familia": "bomba"})
        self.entrar("direccion")

    def editar(self, **extra):
        datos = {"codigo": "BOM-1", "nombre": "Bomba", "unidad_texto": "PZA", "moneda": "MXN", "precio": "100",
                 "activo": "on", "ficha-familia": "bomba", "ficha-moneda_costo": "MXN"}  # fmt: skip
        return self.client.post(reverse("catalogos:producto_editar", args=[self.prod.pk]), {**datos, **extra})

    def test_se_capturan_en_la_ficha_del_producto(self):
        r = self.editar(**{"ficha-tec_b_tipo": "Centrífuga", "ficha-tec_b_rpm": " 3600 ", "ficha-tec_b_sello": "Mecánico"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(FichaProducto.objects.get(producto=self.prod).datos_tecnicos,
                         {"b_tipo": "Centrífuga", "b_rpm": "3600", "b_sello": "Mecánico"})

    def test_fluido_y_operacion_ya_no_son_del_producto(self):
        """Tarea 14 del 30 nov: son datos de la aplicación del cliente, no de la bomba: se capturan en la cotización."""
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        campos = r.context["ficha_form"].fields
        for dato in ("fluido", "presion_vapor", "ph", "solidos", "temperatura", "gravedad", "viscosidad", "corrosivo",
                     "abrasivo", "flujo_diseno", "flujo_max", "flujo_min", "npshd", "carga", "recorte", "npsh_req",
                     "observaciones_fluido"):
            self.assertNotIn(f"tec_{dato}", campos)
        for texto in ("Nombre del fluido", "Presión de vapor", "Flujo de diseño", "Carga dinámica total", "Datos del fluido",
                      "Datos de operación"):
            self.assertNotContains(r, texto)
        self.editar(**{"ficha-tec_fluido": "Agua", "ficha-tec_npshd": "12 ft", "ficha-tec_b_rpm": "3600"})
        self.assertEqual(FichaProducto.objects.get(producto=self.prod).datos_tecnicos, {"b_rpm": "3600"})

    def test_vaciar_un_dato_lo_quita(self):
        self.editar(**{"ficha-tec_b_tipo": "Centrífuga", "ficha-tec_b_rpm": "3600"})
        self.editar(**{"ficha-tec_b_tipo": "Centrífuga"})
        self.assertEqual(FichaProducto.objects.get(producto=self.prod).datos_tecnicos, {"b_tipo": "Centrífuga"})

    def test_la_pantalla_de_edicion_los_trae_y_el_detalle_los_muestra(self):
        self.editar(**{"ficha-tec_b_tipo": "Voluta partida"})
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        self.assertEqual(r.context["ficha_form"]["tec_b_tipo"].value(), "Voluta partida")
        self.assertContains(r, "Especificaciones técnicas")
        self.assertNotIn("tec_b_tipo", [c.name for c in r.context["ficha_form"].campos_generales()])
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        self.assertContains(r, "Tipo de bomba")
        self.assertContains(r, "Voluta partida")

    def test_sin_especificaciones_el_detalle_no_pinta_la_tarjeta(self):
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        self.assertNotContains(r, "Especificaciones técnicas")


class EspecificacionesPorFamilia(EspecificacionesTecnicas):
    """Decisión del 16 nov: cada familia pide sus propias especificaciones y se pueden añadir datos a mano."""

    def guardadas(self):
        return FichaProducto.objects.get(producto=self.prod).datos_tecnicos

    def test_cada_familia_trae_sus_campos(self):
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        for campo in ("tec_m_potencia", "tec_o_diametro_int", "tec_e_seccion", "tec_s_diametro", "tec_b_rpm",
                      "tec_i_diametro"):
            self.assertIn(campo, r.context["ficha_form"].fields)
        self.assertNotIn("tec_fluido", r.context["ficha_form"].fields)
        visibles = [b["familia"] for b in r.context["ficha_form"].especificaciones_por_familia() if b["visible"]]
        self.assertEqual(visibles, ["bomba"])

    def test_un_motor_guarda_lo_del_motor_y_no_lo_de_la_bomba(self):
        FichaProducto.objects.filter(producto=self.prod).update(familia="motor")
        self.editar(**{"ficha-familia": "motor", "ficha-tec_m_potencia": "75 HP", "ficha-tec_m_voltaje": "440 V",
                       "ficha-tec_fluido": "Agua", "ficha-tec_b_rpm": "3600"})  # fmt: skip
        self.assertEqual(self.guardadas(), {"m_potencia": "75 HP", "m_voltaje": "440 V"})

    def test_cambiar_de_familia_deja_solo_lo_de_la_nueva(self):
        self.editar(**{"ficha-tec_b_tipo": "Centrífuga", "ficha-tec_b_rpm": "3600"})
        self.assertEqual(self.guardadas(), {"b_tipo": "Centrífuga", "b_rpm": "3600"})
        self.editar(**{"ficha-familia": "o_ring", "ficha-tec_o_diametro_int": "25.07 mm", "ficha-tec_o_material": "Viton",
                       "ficha-tec_b_rpm": "3600"})  # fmt: skip
        self.assertEqual(self.guardadas(), {"o_diametro_int": "25.07 mm", "o_material": "Viton"})

    def test_una_familia_sin_renglon_propio_no_guarda_datos_tecnicos(self):
        self.editar(**{"ficha-familia": "otro", "ficha-tec_fluido": "Agua", "ficha-tec_m_potencia": "5"})
        self.assertEqual(self.guardadas(), {})

    def test_anadir_datos_se_guardan_y_se_muestran(self):
        r = self.editar(**{"ficha-extra_etiqueta": ["Norma", " Certificado ", "", ""],
                           "ficha-extra_valor": ["API 610", "ATEX", "", ""]})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.guardadas(), {"extras": [["Norma", "API 610"], ["Certificado", "ATEX"]]})
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        self.assertContains(r, "Norma")
        self.assertContains(r, "API 610")
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        self.assertContains(r, 'value="API 610"')
        self.assertContains(r, "data-co-anadir-extra")

    def test_un_dato_anadido_a_medias_no_se_guarda(self):
        r = self.editar(**{"ficha-extra_etiqueta": ["Norma"], "ficha-extra_valor": [""]})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "necesita su nombre y su valor", status_code=422)
        self.assertEqual(self.guardadas(), {})

    def test_el_detalle_muestra_solo_lo_de_su_familia(self):
        FichaProducto.objects.filter(producto=self.prod).update(
            familia="empaque", datos_tecnicos={"e_seccion": "1/2 in", "m_potencia": "75 HP", "extras": [["Lote", "A-1"]]})
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        self.assertContains(r, "1/2 in")
        self.assertContains(r, "A-1")
        self.assertNotContains(r, "75 HP")


class MinimoEnProductos(Base):
    """Decisión del 16 nov: «Bajo el mínimo» junto a Activos, Con existencia, Sin existencia e Inactivos, con su cuenta, y
    la alerta bien visible en el listado y en el producto."""

    def setUp(self):
        from almacen import servicios as almacen

        fabrica.razon("COE")
        self.entrar("direccion")
        self.bajo = fabrica.producto("BAJO-1", precio="10", costo="5", existencia=2)
        self.justo = fabrica.producto("OK-1", precio="10", costo="5", existencia=10)
        self.sin = fabrica.producto("SIN-1", precio="10", costo="5", existencia=0)
        self.inactivo = fabrica.producto("INA-1", precio="10", costo="5", existencia=1)
        self.inactivo.activo = False
        self.inactivo.save()
        almacen.fijar_minimo(self.bajo, 5, None)
        almacen.fijar_minimo(self.justo, 5, None)

    def listado(self, **consulta):
        return self.client.get(reverse("catalogos:productos"), consulta)

    def test_el_filtro_bajo_el_minimo_deja_solo_los_que_estan_abajo(self):
        r = self.listado(existencia="bajo")
        self.assertEqual([p.codigo for p, *_ in r.context["filas"]], ["BAJO-1"])

    def test_bajo_el_minimo_es_una_vista_junto_a_las_demas_con_su_cuenta(self):
        r = self.listado()
        barra = r.content.decode()
        for texto in ("Activos", "Con existencia", "Sin existencia", "Bajo el mínimo", "Inactivos"):
            self.assertIn(texto, barra)
        self.assertLess(barra.index("existencia=sin"), barra.index("existencia=bajo"))
        self.assertLess(barra.index("existencia=bajo"), barra.index("estado=inactivos"))
        self.assertContains(r, '<option value="bajo">Bajo el mínimo</option>')

    def test_la_cuenta_de_la_vista_es_la_del_filtro(self):
        from catalogos import vistas_productos

        request = self.client.get(reverse("catalogos:productos")).wsgi_request
        self.assertEqual(vistas_productos.contar(request, {"existencia": "bajo"}), 1)
        self.assertEqual(vistas_productos.contar(request, {"existencia": "sin"}), 1)

    def test_el_listado_marca_el_producto_con_su_minimo(self):
        r = self.listado()
        self.assertContains(r, "Bajo el mínimo · mín. 5")
        self.assertContains(r, 'title="Hay 2 y el mínimo es 5"')

    def test_el_producto_bajo_el_minimo_muestra_una_alerta_con_lo_que_falta(self):
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.bajo.pk]))
        self.assertContains(r, "Bajo el mínimo.")
        self.assertContains(r, "Hay 2, el mínimo es 5 y faltan 3 para llegar a él.")
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.justo.pk]))
        self.assertNotContains(r, "Bajo el mínimo.")

    def test_el_inventario_pinta_de_alerta_la_tarjeta_de_bajo_minimo(self):
        r = self.client.get(reverse("almacen:inventario"))
        self.assertContains(r, "al-cifra-alerta")
        self.assertContains(r, "Ver cuáles")


class AltaDeCliente(Base):
    """Alta de cliente: RFC y régimen fiscal opcionales; el aviso de un contacto parecido dice por qué y cómo seguir."""

    def setUp(self):
        fabrica.razon("COE")
        self.entrar("direccion")

    def datos(self, **extra):
        base = {"tipo": "empresa", "nombre": "Lácteos del Bajío", "telefono": "33 1234 5678", "correo": "compras@lacteos.mx",
                "ficha-moneda": "MXN", "ficha-dias_credito": "0"}  # fmt: skip
        return {**base, **extra}

    def test_se_da_de_alta_sin_rfc_ni_regimen_fiscal(self):
        r = self.client.post(reverse("catalogos:cliente_nuevo"), self.datos())
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.assertTrue(Contacto.objects.filter(nombre="Lácteos del Bajío", rfc="", regimen_fiscal="").exists())

    def test_el_telefono_y_el_correo_si_son_obligatorios(self):
        r = self.client.post(reverse("catalogos:cliente_nuevo"), self.datos(telefono="", correo=""))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Contacto.objects.filter(nombre="Lácteos del Bajío").exists())

    def test_un_nombre_parecido_avisa_por_que_y_se_confirma_con_es_otro(self):
        self.client.post(reverse("catalogos:cliente_nuevo"), self.datos())
        parecido = self.datos(nombre="LACTEOS DEL BAJIO, S.A. de C.V.", telefono="33 8765 4321", correo="otro@lacteos.mx")
        r = self.client.post(reverse("catalogos:cliente_nuevo"), parecido)
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Ya hay un contacto que se parece a este.", status_code=422)
        self.assertContains(r, "(mismo nombre)", status_code=422)
        self.assertContains(r, "Si es otro, elige «Es otro, guardar»", status_code=422)
        self.assertEqual(Contacto.objects.filter(nombre__icontains="baj").count(), 1)
        r = self.client.post(reverse("catalogos:cliente_nuevo"), {**parecido, "es_otro": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Contacto.objects.filter(nombre__icontains="baj").count(), 2)
