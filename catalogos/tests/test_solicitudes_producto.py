"""Tarea 18 del 30 de noviembre: un producto se pide desde la cotización (nombre y descripción), se usa de inmediato,
Dirección lo aprueba o lo elimina y Almacén lo completa. Todo por roles."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.catalogo.models import Producto

from catalogos import servicios as s
from catalogos.models import EstadoSolicitudProducto as Estado
from catalogos.models import SolicitudProducto
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Solicitudes(Base):
    def setUp(self):
        fabrica.etapas()
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.ventas = self.usuario("ventas", "ven@prueba.mx")
        self.almacen = self.usuario("almacen", "alm@prueba.mx")
        self.compras = self.usuario("compras", "com@prueba.mx")

    def pedir(self, usuario=None, **datos):
        self.client.force_login(usuario or self.ventas)
        datos = {"nombre": "Sello mecánico 2 pulgadas", "descripcion": "Cara de carburo, para bomba ANSI", **datos}
        return self.client.post(reverse("catalogos:producto_solicitar"), datos, HTTP_ACCEPT="application/json")

    def una(self):
        self.pedir()
        return SolicitudProducto.objects.get()

    def test_ventas_pide_el_producto_y_queda_listo_para_usarse(self):
        r = self.pedir()
        self.assertEqual(r.status_code, 200, r.content)
        datos = r.json()
        self.assertTrue(datos["codigo"].startswith("SOL-"))
        producto = Producto.objects.get(pk=datos["id"])
        self.assertEqual((producto.nombre, producto.activo, producto.inventariable), ("Sello mecánico 2 pulgadas", True, False))
        self.assertEqual(producto.descripcion, "Cara de carburo, para bomba ANSI")
        solicitud = SolicitudProducto.objects.get()
        self.assertEqual((solicitud.estado, solicitud.solicitado_por, solicitud.producto), (Estado.PENDIENTE, self.ventas, producto))
        self.assertEqual(datos["texto"], f"{producto.codigo} · {producto.nombre}")

    def test_se_usa_de_inmediato_en_una_cotizacion(self):
        producto = Producto.objects.get(pk=self.pedir().json()["id"])
        cot = comercial.guardar_cotizacion(None, self.ventas, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": producto, "cantidad": 2, "precio_unitario": D("350")}])  # fmt: skip
        self.assertEqual(cot.venta.partidas.get().codigo, producto.codigo)
        self.assertEqual(cot.venta.subtotal, D("700.00"))

    def test_claves_provisionales_consecutivas(self):
        a, b = self.pedir().json()["codigo"], self.pedir(nombre="Otro producto").json()["codigo"]
        self.assertEqual((a, b), ("SOL-0001", "SOL-0002"))

    def test_sin_nombre_no_se_crea(self):
        r = self.pedir(nombre="   ")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(SolicitudProducto.objects.exists())

    def test_quien_no_cotiza_no_puede_pedir(self):
        for rol in (self.compras, self.almacen):
            self.assertIn(self.pedir(rol).status_code, (302, 403, 404))
        self.assertFalse(SolicitudProducto.objects.exists())

    def test_el_editor_ofrece_el_boton_y_el_dialogo_a_quien_cotiza(self):
        self.client.force_login(self.ventas)
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        for texto in ("co-dialogo-producto", "Pedir producto nuevo", "data-co-producto-nuevo", "producto_solicitado.js"):
            self.assertContains(r, texto)
        from catalogos.vistas_solicitudes import puede_pedir

        self.assertTrue(puede_pedir(self.ventas))
        self.assertFalse(puede_pedir(self.compras))
        self.assertFalse(puede_pedir(self.almacen))

    def test_direccion_aprueba_y_almacen_recibe_el_aviso_para_completar(self):
        solicitud = self.una()
        self.client.force_login(self.dir)
        avisos = self.client.get(reverse("avisos")).content.decode()
        self.assertIn("por aprobar", avisos)
        r = self.client.post(reverse("configuracion:solicitud_aprobar", args=[solicitud.pk]))
        self.assertEqual(r.status_code, 302)
        solicitud.refresh_from_db()
        self.assertEqual((solicitud.estado, solicitud.resuelta_por), (Estado.APROBADA, self.dir))
        self.assertTrue(solicitud.por_completar)
        self.client.force_login(self.almacen)
        avisos = self.client.get(reverse("avisos")).content.decode()
        self.assertIn("por completar", avisos)
        self.assertIn("solicitud=completar", avisos)
        listado = self.client.get(reverse("catalogos:productos") + "?solicitud=completar")
        self.assertContains(listado, solicitud.codigo)
        # Almacén completa clave y precio: el aviso desaparece.
        producto = solicitud.producto
        from djangom.catalogo import servicios as catalogo

        catalogo.actualizar_producto(producto, {"codigo": "SEL-2P", "precio": D("480")}, self.almacen)
        solicitud.refresh_from_db()
        self.assertFalse(solicitud.por_completar)
        self.assertNotIn("por completar", self.client.get(reverse("avisos")).content.decode())

    def test_solo_direccion_resuelve(self):
        solicitud = self.una()
        for rol in ("administracion", "ventas", "almacen", "compras"):
            self.client.force_login(self.usuario(rol, f"{rol}@x.mx"))
            self.assertIn(self.client.post(reverse("configuracion:solicitud_aprobar", args=[solicitud.pk])).status_code,
                          (302, 403, 404))
            self.assertIn(self.client.post(reverse("configuracion:solicitud_eliminar", args=[solicitud.pk])).status_code,
                          (302, 403, 404))
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, Estado.PENDIENTE)
        self.assertTrue(Producto.objects.filter(pk=solicitud.producto_id).exists())

    def test_eliminar_borra_el_producto_si_nadie_lo_uso(self):
        solicitud = self.una()
        pk = solicitud.producto_id
        self.client.force_login(self.dir)
        self.client.post(reverse("configuracion:solicitud_eliminar", args=[solicitud.pk]), {"motivo": "Ya existe"})
        solicitud.refresh_from_db()
        self.assertEqual((solicitud.estado, solicitud.motivo, solicitud.producto_id), (Estado.ELIMINADA, "Ya existe", None))
        self.assertFalse(Producto.objects.filter(pk=pk).exists())

    def test_eliminar_desactiva_el_producto_si_ya_esta_en_una_cotizacion(self):
        producto = Producto.objects.get(pk=self.pedir().json()["id"])
        comercial.guardar_cotizacion(None, self.ventas, razon_social=self.coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": producto, "cantidad": 1, "precio_unitario": D("10")}])  # fmt: skip
        solicitud = SolicitudProducto.objects.get()
        self.client.force_login(self.dir)
        self.client.post(reverse("configuracion:solicitud_eliminar", args=[solicitud.pk]))
        producto.refresh_from_db()
        solicitud.refresh_from_db()
        self.assertFalse(producto.activo)
        self.assertEqual(solicitud.estado, Estado.ELIMINADA)

    def test_no_se_aprueba_dos_veces_ni_una_eliminada(self):
        solicitud = self.una()
        s.aprobar_solicitud(solicitud, self.dir)
        with self.assertRaises(ValidationError):
            s.aprobar_solicitud(solicitud, self.dir)

    def test_el_listado_de_configuracion_por_rol(self):
        self.pedir()
        self.client.force_login(self.dir)
        r = self.client.get(reverse("configuracion:solicitudes_producto"))
        self.assertContains(r, "Sello mecánico 2 pulgadas")
        self.assertContains(r, "Aprobar")
        self.assertContains(self.client.get(reverse("configuracion:inicio")), "Solicitudes de producto")
        self.client.force_login(self.usuario("administracion", "adm@x.mx"))
        r = self.client.get(reverse("configuracion:solicitudes_producto"))
        self.assertContains(r, "Sello mecánico 2 pulgadas")
        self.assertNotContains(r, ">Aprobar<")
        self.client.force_login(self.ventas)
        self.assertEqual(self.client.get(reverse("configuracion:solicitudes_producto")).status_code, 403)


class DesplegableDeMarcas(Base):
    """Tarea 19: el alta de producto tiene el desplegable de marcas con «+ Agregar marca»."""

    def setUp(self):
        from almacen.models import Marca

        fabrica.razon("COE")
        Marca.objects.create(nombre="Goulds")
        Marca.objects.create(nombre="KSB")
        Marca.objects.create(nombre="Vieja", activa=False)
        self.entrar("almacen")

    def datos(self, **extra):
        return {"especial": "on", "codigo": "", "nombre": "Impulsor", "unidad_texto": "PZA", "moneda": "MXN",
                "activo": "on", "ficha-familia": "impulsor", **extra}  # fmt: skip

    def test_el_alta_trae_el_desplegable_con_las_marcas_activas_y_la_opcion_para_agregar(self):
        r = self.client.get(reverse("catalogos:producto_nuevo"))
        opciones = [(v, t) for v, t in r.context["ficha_form"].fields["marca"].choices]
        self.assertEqual([t for _, t in opciones], ["Sin marca", "Goulds", "KSB", "+ Agregar marca"])
        self.assertContains(r, '<option value="+nueva">+ Agregar marca</option>')
        self.assertContains(r, 'id="id_ficha-marca_nueva"')
        self.assertContains(r, "marca_nueva.js")

    def test_elegir_una_marca_existente(self):
        from almacen.models import Marca

        ksb = Marca.objects.get(nombre="KSB")
        r = self.client.post(reverse("catalogos:producto_nuevo"), self.datos(**{"ficha-marca": str(ksb.pk)}))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Producto.objects.get(codigo="ESP-0001").ficha.marca, ksb)

    def test_agregar_marca_crea_la_nueva_y_la_usa(self):
        from almacen.models import Marca

        r = self.client.post(reverse("catalogos:producto_nuevo"),
                             self.datos(**{"ficha-marca": "+nueva", "ficha-marca_nueva": "Grundfos"}))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Producto.objects.get(codigo="ESP-0001").ficha.marca, Marca.objects.get(nombre="Grundfos"))

    def test_agregar_marca_sin_nombre_pide_el_nombre(self):
        r = self.client.post(reverse("catalogos:producto_nuevo"), self.datos(**{"ficha-marca": "+nueva"}))
        self.assertEqual(r.status_code, 422)
        self.assertIn("marca_nueva", r.context["ficha_form"].errors)
        self.assertFalse(Producto.objects.filter(codigo="ESP-0001").exists())

    def test_sin_marca_y_el_editar_conserva_la_que_tiene(self):
        from almacen.models import Marca

        r = self.client.post(reverse("catalogos:producto_nuevo"), self.datos())
        producto = Producto.objects.get(codigo="ESP-0001")
        self.assertIsNone(producto.ficha.marca)
        goulds = Marca.objects.get(nombre="Goulds")
        r = self.client.post(reverse("catalogos:producto_editar", args=[producto.pk]), {
            "codigo": producto.codigo, "nombre": "Impulsor", "unidad_texto": "PZA", "moneda": "MXN", "activo": "on", "ficha-familia": "impulsor",
            "ficha-marca": str(goulds.pk)})  # fmt: skip
        self.assertEqual(r.status_code, 302, r.context["ficha_form"].errors if r.context else "")
        producto.ficha.refresh_from_db()
        self.assertEqual(producto.ficha.marca, goulds)
        r = self.client.get(reverse("catalogos:producto_editar", args=[producto.pk]))
        self.assertRegex(r.content.decode(), rf'<option value="{goulds.pk}"[^>]*selected')
        Marca.objects.filter(pk=goulds.pk).update(activa=False)
        r = self.client.get(reverse("catalogos:producto_editar", args=[producto.pk]))
        self.assertContains(r, "Goulds")  # la marca ya guardada se ofrece aunque se haya desactivado
