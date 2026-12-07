"""Vistas de djangom.ventas: listado (página, htmx, JSON y Excel), detalle, captura con partidas, recálculo en el
servidor, acciones de estado, entregas, alcance «solo mis ventas» y la sección del contacto.

Hallazgos de origen (Creativo): H155 y N35 (la suma del filtro sin canceladas), N37 y H135 (ids raros), H18 (sin
precio), N47 (tope de partidas), token_alta (doble clic).
"""

from django.test import override_settings
from django.urls import reverse

from djangom.contactos import servicios as contactos
from djangom.ventas import servicios
from djangom.ventas.models import Estado, Venta
from tests.busqueda_base import BusquedaNormalizada

from .ventas_base import AJUSTES, FETCH, HTMX, Base, D, partida


def datos_captura(cliente, renglones, **encabezado) -> dict:
    """El POST de la captura: encabezado y renglones del formset (cada renglón un dict de sus campos)."""
    datos = {
        "cliente": str(cliente.pk), "fecha": encabezado.pop("fecha", ""), "condicion": "contado", "moneda": "MXN",
        "tipo_cambio": "1", "dias_credito": "0", "partidas-TOTAL_FORMS": str(len(renglones)),
        "partidas-INITIAL_FORMS": "0", "partidas-MIN_NUM_FORMS": "0", "partidas-MAX_NUM_FORMS": "1000",
    }  # fmt: skip
    if not datos["fecha"]:
        from django.utils import timezone

        datos["fecha"] = timezone.localdate().isoformat()
    datos.update({k: str(v) for k, v in encabezado.items()})
    for i, renglon in enumerate(renglones):
        datos[f"partidas-{i}-ORDER"] = str(i + 1)
        for campo, valor in renglon.items():
            datos[f"partidas-{i}-{campo}"] = str(valor)
    return datos


class ListadoTest(Base):
    def setUp(self):
        self.client.force_login(self.vendedor)
        self.a = self.venta([partida(self.tornillo, "1")])
        self.b = self.pedido([partida(self.libro, "2")])
        self.c = servicios.cancelar(self.venta([partida(self.tornillo, "5")]), self.vendedor, "Perdida")

    def test_pagina_con_suma_sin_canceladas(self):
        # H155 y N35.
        r = self.client.get(reverse("djangom_ventas:listado"))
        self.assertContains(r, "3 ventas")
        self.assertContains(r, "$216.00")  # 116 + 100
        self.assertContains(r, "sin contar canceladas")
        r = self.client.get(reverse("djangom_ventas:listado"), {"estado": "cancelada"})
        self.assertContains(r, "$580.00")
        self.assertContains(r, "en ventas canceladas")

    def test_filtros_y_busqueda(self):
        url = reverse("djangom_ventas:listado")
        casos = [({"estado": "pedidos"}, [self.b]), ({"estado": "cotizaciones"}, [self.a]), ({"q": "PED-00001"}, [self.b]),
                 ({"q": "ejemplo industrial"}, [self.c, self.b, self.a]), ({"vendedor": "yo"}, [self.c, self.b, self.a]),
                 ({"cliente": str(self.cliente.pk), "estado": "abiertas"}, [self.b, self.a])]  # fmt: skip
        for params, esperadas in casos:
            with self.subTest(params=params):
                r = self.client.get(url, params)
                self.assertEqual(list(r.context["ventas"]), esperadas)

    def test_periodo_y_ids_raros(self):
        # N37 y H135: «²» en un filtro no tumba la página.
        r = self.client.get(
            reverse("djangom_ventas:listado"), {"periodo": "mes_pasado", "cliente": "²", "vendedor": "①"}
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(r.context["ventas"]), [])
        self.assertContains(r, "Quitar periodo")

    def test_htmx_y_json(self):
        r = self.client.get(reverse("djangom_ventas:listado"), **HTMX)
        self.assertTemplateUsed(r, "djangom/ventas/_resultados.html")
        self.assertTemplateNotUsed(r, "djangom/ventas/listado.html")
        datos = self.client.get(reverse("djangom_ventas:listado"), {"estado": "pedidos"}, **FETCH).json()
        self.assertEqual((datos["total"], datos["resultados"][0]["folio_pedido"]), (1, "PED-00001"))
        self.assertEqual(datos["sumas"], [{"moneda": "MXN", "total": "100.00", "ventas": 1}])

    def test_exportar(self):
        r = self.client.get(reverse("djangom_ventas:exportar"), {"estado": "pedidos"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])

    def test_consulta_no_ve_el_boton_de_nueva(self):
        self.client.force_login(self.consulta)
        r = self.client.get(reverse("djangom_ventas:listado"))
        self.assertNotContains(r, reverse("djangom_ventas:nueva"))
        self.assertEqual(self.client.get(reverse("djangom_ventas:nueva")).status_code, 403)


class AlcanceTest(Base):
    def test_solo_mis_ventas(self):
        mia = self.venta(usuario=self.vendedor)
        ajena = self.venta(usuario=self.otro)
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True}):
            self.client.force_login(self.vendedor)
            r = self.client.get(reverse("djangom_ventas:listado"))
            self.assertEqual(list(r.context["ventas"]), [mia])
            self.assertEqual(self.client.get(reverse("djangom_ventas:detalle", args=[ajena.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse("djangom_ventas:enviar", args=[ajena.pk])).status_code, 404)
            self.client.force_login(self.gerente)
            r = self.client.get(reverse("djangom_ventas:listado"))
            self.assertEqual(len(r.context["ventas"]), 2)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_ventas:detalle", args=[ajena.pk])).status_code, 200)

    def test_con_alcance_el_vendedor_no_se_cambia(self):
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True}):
            self.client.force_login(self.vendedor)
            datos = datos_captura(self.cliente, [{"buscar": "T-1", "cantidad": "1"}], vendedor=self.otro.pk)
            self.client.post(reverse("djangom_ventas:nueva"), datos)
        self.assertEqual(Venta.objects.get().vendedor, self.vendedor)


class CapturaTest(Base):
    def setUp(self):
        self.client.force_login(self.vendedor)

    def test_la_pagina_de_alta(self):
        r = self.client.get(reverse("djangom_ventas:nueva"), {"cliente": self.cliente.pk})
        self.assertContains(r, "Nueva cotización")
        self.assertEqual(r.context["form"]["cliente"].value(), self.cliente.pk)
        self.assertContains(r, 'data-buscar="/catalogo/buscar/"')
        self.assertContains(r, "partidas-__prefix__-buscar")

    def test_alta_con_producto_por_codigo_y_partida_libre(self):
        renglones = [
            {"buscar": "t-1", "cantidad": "3"},
            {"descripcion": "Flete", "cantidad": "1", "precio_unitario": "50"},
        ]
        r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        v = Venta.objects.get()
        self.assertRedirects(r, reverse("djangom_ventas:detalle", args=[v.pk]), fetch_redirect_response=False)
        self.assertEqual(list(v.partidas.values_list("codigo", "precio_unitario")), [("T-1", D("100")), ("", D("50"))])
        self.assertEqual(v.total, D("406.00"))

    def test_orden_y_quitar(self):
        renglones = [{"buscar": "T-1", "cantidad": "1", "ORDER": "2"}, {"buscar": "L-1", "cantidad": "1", "ORDER": "1"},
                     {"buscar": "S-1", "cantidad": "1", "DELETE": "on"}]  # fmt: skip
        datos = datos_captura(self.cliente, renglones)
        for i, r in enumerate(renglones):
            if "ORDER" in r:
                datos[f"partidas-{i}-ORDER"] = r["ORDER"]
        self.client.post(reverse("djangom_ventas:nueva"), datos)
        self.assertEqual(list(Venta.objects.get().partidas.values_list("codigo", flat=True)), ["L-1", "T-1"])

    def test_errores_en_su_renglon_y_nada_se_guarda(self):
        sello = self.tornillo.__class__.objects.create(codigo="SE-1", nombre="Sello", precio=0)
        renglones = [{"buscar": "NO-EXISTE", "cantidad": "1"}, {"producto": sello.pk, "cantidad": "1"}]
        r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "No hay un producto con el código «NO-EXISTE»", status_code=422)
        self.assertFalse(Venta.objects.exists())
        renglones = [{"producto": sello.pk, "cantidad": "1"}]
        r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        self.assertContains(r, "Sin precio de catálogo", status_code=422)  # H18

    def test_errores_por_fetch_van_por_campo(self):
        renglones = [{"buscar": "T-1", "cantidad": "0"}]
        r = self.client.post(
            reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones, fecha="2099-01-01"), **FETCH
        )
        self.assertEqual(r.status_code, 400)
        errores = r.json()["errores"]
        self.assertIn("fecha", errores)

    def test_doble_envio_no_duplica(self):
        token = "1b4e28ba-2fa1-11d2-883f-0016d3cca427"
        datos = datos_captura(self.cliente, [{"buscar": "T-1", "cantidad": "1"}], token=token)
        self.client.post(reverse("djangom_ventas:nueva"), datos)
        self.client.post(reverse("djangom_ventas:nueva"), datos)
        self.assertEqual(Venta.objects.count(), 1)

    def test_tope_de_partidas(self):
        # N47.
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_MAX_PARTIDAS": 2}):
            renglones = [{"buscar": "T-1", "cantidad": "1"}] * 3
            r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        self.assertContains(r, "hasta 2 partidas", status_code=422)

    def test_editar_el_borrador_conserva_la_copia(self):
        v = self.venta()
        p = v.partidas.get()
        r = self.client.get(reverse("djangom_ventas:editar", args=[v.pk]))
        self.assertContains(r, 'value="100.00"')
        self.tornillo.iva = "0"
        self.tornillo.save()
        renglones = [
            {
                "id": p.pk,
                "producto": self.tornillo.pk,
                "buscar": "T-1 · Tornillo",
                "cantidad": "4",
                "precio_unitario": "100",
            }
        ]
        datos = datos_captura(self.cliente, renglones, fecha=v.fecha.isoformat())
        datos["partidas-INITIAL_FORMS"] = "1"
        self.client.post(reverse("djangom_ventas:editar", args=[v.pk]), datos)
        v.refresh_from_db()
        self.assertEqual(v.total, D("464.00"))

    def test_solo_el_borrador_se_edita(self):
        v = servicios.enviar(self.venta(), self.vendedor)
        r = self.client.get(reverse("djangom_ventas:editar", args=[v.pk]))
        self.assertRedirects(r, reverse("djangom_ventas:detalle", args=[v.pk]), fetch_redirect_response=False)


class CalcularTest(Base):
    def setUp(self):
        self.client.force_login(self.vendedor)

    def test_el_servidor_calcula_importes_y_totales(self):
        renglones = [{"producto": self.tornillo.pk, "cantidad": "2"}, {"producto": self.asesoria.pk, "cantidad": "1"}]
        datos = self.client.post(
            reverse("djangom_ventas:calcular"), datos_captura(self.cliente, renglones), **FETCH
        ).json()
        self.assertEqual(datos["renglones"]["partidas-0"]["importe"], "$200.00")
        self.assertEqual(datos["renglones"]["partidas-0"]["sugerido"], "100.00")
        self.assertIn("$9,765.33", datos["totales"])  # 232.00 + 9,533.33
        self.assertIn("Retención de ISR", datos["totales"])
        self.assertIn("NUEVE MIL SETECIENTOS SESENTA Y CINCO PESOS 33/100 M.N.", datos["totales"])
        self.assertIn("Av. Juárez", datos["direcciones"])
        self.assertFalse(Venta.objects.exists())

    def test_un_renglon_con_error_no_tumba_los_totales(self):
        renglones = [{"producto": self.tornillo.pk, "cantidad": "1"}, {"descripcion": "Sin precio", "cantidad": "1"}]
        datos = self.client.post(
            reverse("djangom_ventas:calcular"), datos_captura(self.cliente, renglones), **FETCH
        ).json()
        self.assertEqual(datos["renglones"]["partidas-1"]["importe"], "—")
        self.assertTrue(datos["renglones"]["partidas-1"]["errores"])
        self.assertIn("$116.00", datos["totales"])

    def test_sin_cliente_tambien_calcula(self):
        datos = datos_captura(self.cliente, [{"producto": self.libro.pk, "cantidad": "3"}])
        datos["cliente"] = ""
        r = self.client.post(reverse("djangom_ventas:calcular"), datos, **FETCH)
        self.assertIn("$150.00", r.json()["totales"])

    def test_venta_que_ya_no_es_borrador(self):
        v = servicios.enviar(self.venta(), self.vendedor)
        datos = datos_captura(self.cliente, [], venta=v.pk)
        self.assertEqual(self.client.post(reverse("djangom_ventas:calcular"), datos, **FETCH).status_code, 409)

    def test_no_ensena_las_direcciones_de_un_cliente_ajeno(self):
        """Inspección del 2026-10-17: con «solo mis contactos», `calcular` pintaba las direcciones de cualquier cliente por
        id (el campo cliente sí se filtraba, las direcciones no)."""
        datos = datos_captura(self.cliente, [{"producto": self.libro.pk, "cantidad": "1"}])
        with override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True}):
            r = self.client.post(reverse("djangom_ventas:calcular"), datos, **FETCH)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Av. Juárez", r.json()["direcciones"])

    def test_un_cliente_con_un_id_enorme_no_da_500(self):
        """Inspección del 2026-10-17: «99999999999999999999999» llegaba como entero al filtro de direcciones."""
        datos = datos_captura(self.cliente, [{"producto": self.libro.pk, "cantidad": "1"}])
        datos["cliente"] = "9" * 23
        r = self.client.post(reverse("djangom_ventas:calcular"), datos, **FETCH)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Av. Juárez", r.json()["direcciones"])


class DetalleYAccionesTest(Base):
    def setUp(self):
        self.client.force_login(self.vendedor)

    def test_detalle_de_un_borrador(self):
        v = self.venta([partida(self.asesoria)])
        r = self.client.get(reverse("djangom_ventas:detalle", args=[v.pk]))
        self.assertContains(r, "Cotización COT-00001")
        self.assertContains(r, "Retención de IVA")
        self.assertContains(r, "$9,533.33")
        self.assertContains(r, reverse("djangom_ventas:editar", args=[v.pk]))
        self.assertContains(r, 'aria-current="step"')
        self.assertNotContains(r, "Registrar entrega")

    def test_ciclo_por_las_vistas(self):
        v = self.venta()
        self.client.post(reverse("djangom_ventas:enviar", args=[v.pk]))
        r = self.client.post(reverse("djangom_ventas:aceptar", args=[v.pk]), **FETCH)
        self.assertEqual(r.json()["estado"], "aceptada")
        r = self.client.get(reverse("djangom_ventas:detalle", args=[v.pk]))
        self.assertContains(r, "Pedido PED-00001")
        self.assertContains(r, "Registrar entrega")
        p = v.partidas.get()
        r = self.client.get(reverse("djangom_ventas:entrega", args=[v.pk]))
        self.assertContains(r, f'name="cantidad_{p.pk}"')
        r = self.client.post(
            reverse("djangom_ventas:entrega", args=[v.pk]),
            {f"cantidad_{p.pk}": "5", "fecha": r.context["form"].initial["fecha"].isoformat()},
        )
        self.assertContains(r, "solo falta entregar 2", status_code=422)
        hoy = r.context["form"].data["fecha"]
        self.client.post(reverse("djangom_ventas:entrega", args=[v.pk]), {f"cantidad_{p.pk}": "2", "fecha": hoy})
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.ENTREGADA)
        entrega = v.entregas.get()
        r = self.client.post(reverse("djangom_ventas:cancelar", args=[v.pk]), {"motivo": "No pagó"}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.client.post(reverse("djangom_ventas:revertir_entrega", args=[entrega.pk]), {"revertir-motivo": "Error"})
        r = self.client.post(reverse("djangom_ventas:cancelar", args=[v.pk]), {"motivo": "No pagó"}, **FETCH)
        self.assertEqual(r.json()["estado"], "cancelada")

    def test_transicion_invalida_responde_con_el_motivo(self):
        v = self.pedido()
        r = self.client.post(reverse("djangom_ventas:enviar", args=[v.pk]), **FETCH)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "No se puede enviar: está pedido."))
        r = self.client.post(reverse("djangom_ventas:cancelar", args=[v.pk]), {"motivo": ""}, **FETCH)
        self.assertEqual(r.status_code, 400)

    def test_un_pedido_entregado_en_parte_no_ofrece_aceptarlo(self):
        """Revisión visual: «Aceptar como pedido» salía en un pedido entregado en parte, porque el estado puede
        volver a aceptada al revertir una entrega."""
        v = self.pedido()
        servicios.registrar_entrega(v, self.vendedor, {v.partidas.get().pk: D("1")})
        r = self.client.get(reverse("djangom_ventas:detalle", args=[v.pk]))
        self.assertFalse(r.context["acciones"]["aceptar"])
        self.assertNotContains(r, "Aceptar como pedido")
        self.assertTrue(
            self.client.get(reverse("djangom_ventas:detalle", args=[self.venta().pk])).context["acciones"]["aceptar"]
        )

    def test_duplicar_lleva_a_editar_la_copia(self):
        v = self.pedido()
        r = self.client.post(reverse("djangom_ventas:duplicar", args=[v.pk]))
        copia = Venta.objects.exclude(pk=v.pk).get()
        self.assertRedirects(r, reverse("djangom_ventas:editar", args=[copia.pk]), fetch_redirect_response=False)

    def test_consulta_no_escribe(self):
        v = self.venta()
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.get(reverse("djangom_ventas:detalle", args=[v.pk])).status_code, 200)
        for nombre in ("enviar", "aceptar", "duplicar", "cancelar"):
            with self.subTest(nombre=nombre):
                self.assertEqual(self.client.post(reverse(f"djangom_ventas:{nombre}", args=[v.pk])).status_code, 403)


class SeccionDelContactoTest(Base):
    def setUp(self):
        # Otras pruebas limpian el registro de secciones de contactos; aquí se vuelve a colgar como en ready().
        from django.apps import apps

        apps.get_app_config("djangom_ventas").ready()

    def test_ventas_en_el_detalle_del_contacto(self):
        self.pedido()
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "ventas"})
        self.assertContains(r, 'id="seccion-ventas"')
        self.assertContains(r, "PED-00001")
        self.assertContains(r, f"{reverse('djangom_ventas:nueva')}?cliente={self.cliente.pk}")

    def test_sin_permiso_de_ventas_no_aparece(self):
        sin_ventas = self.usuario("solo_contactos", "consulta")
        from djangom import permisos

        permisos.registrar_rol("solo_contactos", "Solo contactos", {"contactos": "ver"})
        permisos.sincronizar()
        permisos.asignar_rol(sin_ventas, "solo_contactos")
        self.client.force_login(sin_ventas)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "ventas"})
        self.assertNotContains(r, 'id="seccion-ventas"')
        self.assertNotContains(r, "?pestana=ventas")

    def test_cliente_archivado_no_ofrece_nueva(self):
        contactos.archivar(self.cliente, self.gerente)
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "ventas"})
        self.assertContains(r, 'id="seccion-ventas"')
        self.assertNotContains(r, "Nueva cotización")


class BusquedaNormalizadaTest(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: el listado recalculaba folios y los datos del cliente sin acentos en cada venta. Ahora
    busca en Venta.busqueda (folios) y en «cliente__busqueda_fiscal», que trae nombre, nombre comercial y RFC como
    antes, sin correo ni razón social (consejo 2026-10-31: con «cliente__busqueda» se adivinaba el correo)."""

    def test_mismos_resultados_y_sin_calculo_por_fila(self):
        from djangom.ventas.vistas import CAMPOS_BUSQUEDA, consulta

        otro = contactos.crear(self.gerente, {"tipo": "persona", "nombre": "José Ñúñez"})
        primera = servicios.aceptar(self.venta(), self.vendedor)
        segunda = self.venta(cliente=otro)
        antes = ["folio", "folio_pedido", "cliente__nombre", "cliente__nombre_comercial", "cliente__rfc"]
        consultas = [primera.folio, primera.folio_pedido, "INDUSTRIAL", "eje010101", "jose NUNEZ",
                     f"{segunda.folio} jose", f"{segunda.folio} industrial", "nadie"]  # fmt: skip
        self.assertMismosResultados(Venta.objects.all(), antes, CAMPOS_BUSQUEDA, consultas)

        def de(q):
            return list(consulta(self.gerente, {"q": q})[0])

        self.assertEqual(de("josé ñuñez"), [segunda])
        from djangom.contactos.models import Contacto

        Contacto.objects.filter(pk=otro.pk).update(correo="compras@secreto.test", razon_social="Secretos SA")
        self.assertEqual(de("secreto"), [])  # ni correo ni razón social, como antes
        self.assertEqual(de(f"{primera.folio_pedido} ejemplo"), [primera])
        self.assertSinCalculoPorFila(consulta(self.gerente, {"q": "ejemplo industrial"})[0])
