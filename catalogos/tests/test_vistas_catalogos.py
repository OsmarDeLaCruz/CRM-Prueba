import io

from django.core.exceptions import PermissionDenied
from django.urls import reverse
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from openpyxl import Workbook

from almacen.models import Equivalencia
from catalogos import servicios as s
from comercial import servicios as comercial
from nucleo.empresa import SESION_EMPRESA
from nucleo.roles import bandera
from nucleo.tests import fabrica
from nucleo.tests.base import Base

PESTANAS_CLIENTE = ["datos", "contactos", "direcciones", "documentos", "cotizaciones", "ot", "remisiones", "equipos",
                    "portal", "historial"]  # fmt: skip


def excel(filas) -> io.BytesIO:
    libro = Workbook()
    hoja = libro.active
    for fila in filas:
        hoja.append(fila)
    archivo = io.BytesIO()
    libro.save(archivo)
    archivo.seek(0)
    archivo.name = "datos.xlsx"
    return archivo


class Clientes(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cliente = s.crear_cliente(self.dir, {"nombre": "Lácteos del Bajío"}, {"dias_credito": 30})

    def test_listado_y_exportar(self):
        self.entrar("ventas")
        r = self.client.get(reverse("catalogos:clientes"), {"q": "lacteos"})
        self.assertContains(r, "Lácteos del Bajío")
        self.assertContains(r, reverse("catalogos:cliente_detalle", args=[self.cliente.pk]))
        r = self.client.get(reverse("catalogos:clientes"), {"exportar": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])

    def test_sin_permiso(self):
        for rol in ("compras", "almacen", "taller", "cliente_portal"):
            self.client.force_login(self.usuario(rol, f"{rol}@x.mx"))
            r = self.client.get(reverse("catalogos:clientes"))
            self.assertIn(r.status_code, (302, 403, 404), rol)

    def test_todas_las_pestanas(self):
        self.client.force_login(self.dir)
        for p in PESTANAS_CLIENTE:
            r = self.client.get(reverse("catalogos:cliente_detalle", args=[self.cliente.pk]), {"pestana": p})
            self.assertEqual(r.status_code, 200, p)

    def test_ventas_edita_solo_lo_suyo(self):
        ventas = self.entrar("ventas")
        ajeno = s.crear_cliente(self.dir, {"nombre": "Ajeno", "responsable": self.dir})
        propio = s.crear_cliente(self.dir, {"nombre": "Propio", "responsable": ventas})
        self.assertEqual(self.client.get(reverse("catalogos:cliente_editar", args=[ajeno.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("catalogos:cliente_editar", args=[propio.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalogos:cliente_editar", args=[self.cliente.pk])).status_code, 200)
        r = self.client.post(reverse("catalogos:persona_nueva", args=[ajeno.pk]), {"per-nombre": "X"})
        self.assertEqual(r.status_code, 404)

    def test_alta_rapida(self):
        self.entrar("ventas")
        r = self.client.post(reverse("catalogos:cliente_rapido"), {"nombre": "Bebidas de Jalisco", "persona": "Ana",
                                                                    "correo": "ana@bebidas.mx", "telefono": "33 1234 5678"})
        nuevo = Contacto.objects.get(nombre="Bebidas de Jalisco")
        self.assertRedirects(r, reverse("catalogos:cliente_detalle", args=[nuevo.pk]))
        ana = nuevo.personas.get()
        self.assertEqual((ana.nombre, ana.correo), ("Ana", "ana@bebidas.mx"))
        self.assertTrue(ana.telefono)
        r = self.client.post(reverse("catalogos:cliente_rapido"), {"nombre": "Mala", "rfc": "XYZ"},
                             HTTP_ACCEPT="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Contacto.objects.filter(nombre="Mala").exists())

    def test_alta_manual_pide_correo_y_telefono(self):
        self.entrar("ventas")
        r = self.client.post(reverse("catalogos:cliente_rapido"), {"nombre": "Sin datos"}, HTTP_ACCEPT="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()["errores"]), {"correo", "telefono"})
        self.client.force_login(self.dir)
        r = self.client.post(reverse("catalogos:cliente_nuevo"), {"tipo": "empresa", "nombre": "Sin datos completa",
                                                                   "es_cliente": "on", "ficha-moneda": "MXN"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("telefono", r.context["form"].errors)
        self.assertIn("correo", r.context["form"].errors)
        r = self.client.post(reverse("catalogos:persona_nueva", args=[self.cliente.pk]), {"per-nombre": "Luis"},
                             HTTP_ACCEPT="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self.cliente.personas.exists())

    def test_editar_cliente_viejo_sin_telefono_avisa_y_guarda(self):
        self.client.force_login(self.dir)
        url = reverse("catalogos:cliente_editar", args=[self.cliente.pk])
        self.assertContains(self.client.get(url), "no tiene correo ni teléfono")
        datos = {"tipo": "empresa", "nombre": "Lácteos del Bajío SA", "es_cliente": "on", "ficha-moneda": "MXN",
                 "ficha-codigo": self.cliente.ficha_cliente.codigo, "ficha-dias_credito": "30"}  # fmt: skip
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.nombre, "Lácteos del Bajío SA")

    def test_alta_completa_y_edicion(self):
        self.client.force_login(self.dir)
        datos = {"tipo": "empresa", "nombre": "Aceros Tapatíos", "es_cliente": "on", "ficha-dias_credito": "15",
                 "ficha-moneda": "USD", "ficha-codigo": "", "correo": "compras@aceros.mx",
                 "telefono": "33 3333 3333"}  # fmt: skip
        r = self.client.post(reverse("catalogos:cliente_nuevo"), datos)
        nuevo = Contacto.objects.get(nombre="Aceros Tapatíos")
        self.assertRedirects(r, reverse("catalogos:cliente_detalle", args=[nuevo.pk]))
        self.assertEqual(nuevo.ficha_cliente.moneda, "USD")
        datos.update({"ficha-limite_credito": "50000", "ficha-codigo": nuevo.ficha_cliente.codigo})
        r = self.client.post(reverse("catalogos:cliente_editar", args=[nuevo.pk]), datos)
        self.assertEqual(r.status_code, 302)
        nuevo.ficha_cliente.refresh_from_db()
        self.assertEqual(nuevo.ficha_cliente.limite_credito, 50000)

    def test_personas_y_direcciones(self):
        self.client.force_login(self.dir)
        self.client.post(reverse("catalogos:persona_nueva", args=[self.cliente.pk]),
                         {"per-nombre": "Luis", "per-correo": "luis@lacteos.mx", "per-telefono": "33 1111 2222"})
        persona = self.cliente.personas.get()
        self.client.post(reverse("catalogos:persona_quitar", args=[persona.pk]))
        self.assertFalse(self.cliente.personas.exists())
        self.client.post(reverse("catalogos:direccion_nueva", args=[self.cliente.pk]),
                         {"dir-tipo": "entrega", "dir-calle": "Av. Vallarta 100", "dir-cp": "44100", "dir-pais": "MEX", "dir-estado": "JAL"})
        self.assertEqual(self.cliente.direcciones.count(), 1)

    def test_cotizaciones_por_empresa_y_lo_propio(self):
        coe, cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        bomba = fabrica.producto("B-1")
        comercial.guardar_cotizacion(None, self.dir, razon_social=coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": bomba, "cantidad": 1}])  # fmt: skip
        url = reverse("catalogos:cliente_detalle", args=[self.cliente.pk])
        self.client.force_login(self.dir)
        self.assertEqual(len(self.client.get(url, {"pestana": "cotizaciones"}).context["cotizaciones"]), 1)
        sesion = self.client.session
        sesion[SESION_EMPRESA] = cdm.pk
        sesion.save()
        self.assertEqual(len(self.client.get(url, {"pestana": "cotizaciones"}).context["cotizaciones"]), 0)
        self.entrar("ventas")
        self.assertEqual(len(self.client.get(url, {"pestana": "cotizaciones"}).context["cotizaciones"]), 0)

    def test_ficha_cabecera_y_relacionados(self):
        coe = fabrica.razon("COE")
        comercial.guardar_cotizacion(None, self.dir, razon_social=coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": fabrica.producto("B-1"), "cantidad": 1}])  # fmt: skip
        url = reverse("catalogos:cliente_detalle", args=[self.cliente.pk])
        self.client.force_login(self.dir)
        r = self.client.get(url)
        claves = {c.etiqueta: c.valor for c in r.context["cab"].claves}
        self.assertEqual(claves["Cotizaciones abiertas"], 1)
        self.assertEqual(claves["Crédito"], "30 días")
        cotizaciones = r.context["relacionados"][0]
        self.assertEqual((cotizaciones.titulo, cotizaciones.cuenta), ("Cotizaciones", 1))
        self.assertIn("pestana=cotizaciones", cotizaciones.ver_todas)
        ultima = str(claves["Última cotización"])  # |hace: actividad pasada, sin urgencia
        self.assertIn('class="dm-cuando"', ultima)
        self.assertNotIn("data-urgencia", ultima)
        self.assertContains(r, 'data-dm-comando="Nueva cotización de Lácteos del Bajío"')
        self.assertEqual(r.content.decode().count("dm-btn-primario"), 1)
        self.entrar("ventas")  # solo ve sus cotizaciones: la del director no cuenta
        r = self.client.get(url)
        claves = {c.etiqueta: c.valor for c in r.context["cab"].claves}
        self.assertEqual(claves["Cotizaciones abiertas"], 0)
        self.assertEqual(r.context["relacionados"][0].cuenta, 0)

    def test_desactivar(self):
        self.client.force_login(self.dir)
        self.client.post(reverse("catalogos:cliente_activo", args=[self.cliente.pk]), {"activo": "0"})
        self.cliente.refresh_from_db()
        self.assertFalse(self.cliente.activo)


class Proveedores(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.prov = s.crear_proveedor(self.dir, {"nombre": "Hidráulica"}, {}, [s.marca_por_nombre("Goulds")])

    def test_permisos(self):
        self.entrar("ventas")
        self.assertEqual(self.client.get(reverse("catalogos:proveedores")).status_code, 403)
        self.entrar("compras")
        self.assertContains(self.client.get(reverse("catalogos:proveedores")), "Hidráulica")
        self.entrar("administracion")
        self.assertEqual(self.client.get(reverse("catalogos:proveedores"), {"exportar": "1"}).status_code, 200)

    def test_pestanas_y_alta_rapida(self):
        self.entrar("compras")
        for p in ("datos", "contactos", "direcciones", "documentos", "ordenes", "historial"):
            r = self.client.get(reverse("catalogos:proveedor_detalle", args=[self.prov.pk]), {"pestana": p})
            self.assertEqual(r.status_code, 200, p)
        self.client.post(reverse("catalogos:proveedor_rapido"), {"nombre": "Wilden MX", "marcas": "Wilden, Graco"})
        nuevo = Contacto.objects.get(nombre="Wilden MX")
        self.assertEqual(nuevo.ficha_proveedor.marcas.count(), 2)

    def test_ficha_cabecera_y_ordenes(self):
        from abasto import servicios as abasto

        compras = self.entrar("compras")
        coe = fabrica.razon("COE")
        fabrica.almacen()
        sol = abasto.crear_solicitud(compras, razon_social=coe,
                                     partidas=[{"producto": fabrica.producto("M-1"), "cantidad": 2}])  # fmt: skip
        sol = abasto.cambiar_estado_solicitud(sol, compras, "autorizada")
        abasto.oc_desde_solicitudes(compras, razon_social=coe, proveedor=self.prov, solicitudes=[sol])
        r = self.client.get(reverse("catalogos:proveedor_detalle", args=[self.prov.pk]))
        claves = {c.etiqueta: c.valor for c in r.context["cab"].claves}
        self.assertEqual(claves["OC abiertas"], 1)
        self.assertEqual(r.context["relacionados"][0].cuenta, 1)
        self.assertIn("Goulds", r.context["cab"].subtitulo)
        self.assertEqual(r.content.decode().count("dm-btn-primario"), 1)

    def test_edicion(self):
        self.entrar("compras")
        r = self.client.post(reverse("catalogos:proveedor_editar", args=[self.prov.pk]), {
            "tipo": "empresa", "nombre": "Hidráulica", "es_proveedor": "on", "ficha-moneda": "USD",
            "ficha-dias_credito": "30", "ficha-descuento_fijo": "5", "ficha-marcas_nuevas": "Grundfos"})
        self.assertEqual(r.status_code, 302)
        self.prov.ficha_proveedor.refresh_from_db()
        self.assertEqual(self.prov.ficha_proveedor.moneda, "USD")
        self.assertEqual(self.prov.ficha_proveedor.marcas.get().nombre, "Grundfos")


class Productos(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.prod = fabrica.producto("SELLO-1", existencia=5)
        Equivalencia.objects.create(producto=self.prod, clave_alterna="ALT-77")

    def test_listado_busca_por_equivalencia_y_oculta_costos(self):
        self.entrar("ventas")
        r = self.client.get(reverse("catalogos:productos"), {"q": "ALT-77"})
        self.assertContains(r, "SELLO-1")
        self.assertFalse(r.context["ver_costos"])
        self.assertEqual(r.context["filas"][0][2], 5)
        r = self.client.get(reverse("catalogos:productos"), {"existencia": "sin"})
        self.assertNotContains(r, "SELLO-1")
        self.assertEqual(self.client.get(reverse("catalogos:producto_nuevo")).status_code, 403)

    def test_editar_producto_sin_unidad_abre_con_pieza_y_guarda(self):
        self.prod.unidad_texto = ""
        self.prod.save()
        self.entrar("direccion")
        url = reverse("catalogos:producto_editar", args=[self.prod.pk])
        r = self.client.get(url)
        self.assertEqual(r.context["form"]["unidad_texto"].value(), "PZA")
        r = self.client.post(url, {"nombre": "Sello", "unidad_texto": "", "moneda": "MXN", "activo": "on",
                                   "ficha-familia": "", "ficha-moneda_costo": "MXN", "codigo": "SELLO-1"})
        self.assertEqual(r.status_code, 302)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.unidad_texto, "PZA")

    def test_error_de_validacion_se_ve_arriba(self):
        self.entrar("direccion")
        r = self.client.post(reverse("catalogos:producto_editar", args=[self.prod.pk]),
                             {"nombre": "", "moneda": "MXN"})
        self.assertContains(r, "No se guardó. Revisa:", status_code=422)

    def test_pestanas(self):
        self.entrar("almacen")
        for p in ("datos", "equivalencias", "existencias", "cotizaciones", "historial"):
            r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]), {"pestana": p})
            self.assertEqual(r.status_code, 200, p)
        self.assertEqual(self.client.get(reverse("catalogos:productos"), {"exportar": "1"}).status_code, 200)

    def test_alta_especial_edicion_y_equivalencia(self):
        self.entrar("almacen")
        r = self.client.post(reverse("catalogos:producto_nuevo"), {"especial": "on", "codigo": "", "nombre": "Impulsor",
                                                                  "unidad_texto": "PZA", "moneda": "MXN", "activo": "on",
                                                                  "ficha-familia": "impulsor", "ficha-marca_nueva": "Goulds"})
        nuevo = self.prod.__class__.objects.get(codigo="ESP-0001")
        self.assertRedirects(r, reverse("catalogos:producto_detalle", args=[nuevo.pk]))
        self.assertEqual(nuevo.ficha.marca.nombre, "Goulds")
        r = self.client.post(reverse("catalogos:producto_editar", args=[self.prod.pk]), {
            "codigo": "SELLO-1", "nombre": "Sello mecánico", "unidad_texto": "PZA", "moneda": "USD", "precio": "10",
            "activo": "on", "ficha-minimo": "2", "ficha-linea": "SELLOS"})
        self.assertEqual(r.status_code, 302)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.nombre, "Sello mecánico")
        self.client.post(reverse("catalogos:equivalencia_nueva", args=[self.prod.pk]), {"eq-clave_alterna": "Z-1"})
        self.assertTrue(Equivalencia.objects.filter(clave_alterna="Z-1").exists())

    def _editar(self, **cambios):
        datos = {"nombre": "Sello", "unidad_texto": "PZA", "moneda": "MXN", "precio": "10", "activo": "on", **cambios}
        return self.client.post(reverse("catalogos:producto_editar", args=[self.prod.pk]), datos)

    def test_cambiar_clave_con_permiso_e_historial(self):
        cliente = s.crear_cliente(self.dir, {"nombre": "Lácteos"})
        cot = comercial.guardar_cotizacion(None, self.dir, razon_social=fabrica.razon("COE"), datos={"cliente": cliente},
                                           partidas=[{"producto": self.prod, "cantidad": 1}])  # fmt: skip
        fabrica.producto("OTRA-9")
        self.entrar("almacen")
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        self.assertContains(r, "los ya emitidos conservan la clave impresa")
        r = self._editar(codigo="otra-9")
        self.assertEqual(r.status_code, 422)
        self.assertIn("codigo", r.context["form"].errors)
        self.assertEqual(self._editar(codigo="sello-1b").status_code, 302)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.codigo, "SELLO-1B")
        registro = historial(self.prod).filter(cambios__has_key="codigo").first()
        self.assertIsNotNone(registro)
        self.assertEqual(registro.cambios["codigo"], ["SELLO-1", "SELLO-1B"])
        # La partida ya capturada conserva la clave con que se emitió.
        self.assertEqual(cot.venta.partidas.get().codigo, "SELLO-1")

    def test_cambiar_clave_sin_permiso(self):
        self.entrar("administracion")
        r = self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk]))
        self.assertNotIn("codigo", r.context["form"].fields)
        self.assertContains(r, "Solo Dirección y Almacén la cambian")
        self.assertEqual(self._editar(codigo="OTRA", **{"ficha-moneda_costo": "MXN"}).status_code, 302)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.codigo, "SELLO-1")
        with self.assertRaises(PermissionDenied):
            s.actualizar_producto(self.prod, self.usuario("ventas", "v@prueba.mx"), {"codigo": "OTRA"}, {})
        self.assertTrue(bandera(self.dir, "clave_producto"))

    def test_ficha_cabecera_y_cotizaciones(self):
        cliente = s.crear_cliente(self.dir, {"nombre": "Lácteos"})
        comercial.guardar_cotizacion(None, self.dir, razon_social=fabrica.razon("COE"), datos={"cliente": cliente},
                                     partidas=[{"producto": self.prod, "cantidad": 2}])  # fmt: skip
        self.client.force_login(self.dir)
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        claves = {c.etiqueta: c for c in r.context["cab"].claves}
        self.assertEqual(claves["Existencia"].valor, "5")
        self.assertEqual(r.context["relacionados"][0].cuenta, 1)
        self.assertEqual(r.content.decode().count("dm-btn-primario"), 1)
        self.entrar("taller")  # sin cotizaciones.ver: ni pestaña ni tarjeta; Kardex queda como primario si existe
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk]))
        self.assertNotIn("relacionados", r.context)
        self.assertLessEqual(r.content.decode().count("dm-btn-primario"), 1)

    def test_taller_no_edita(self):
        self.entrar("taller")
        self.assertEqual(self.client.get(reverse("catalogos:producto_detalle", args=[self.prod.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalogos:producto_editar", args=[self.prod.pk])).status_code, 403)


class Importar(Base):
    def test_solo_direccion_y_administracion(self):
        self.entrar("ventas")
        self.assertEqual(self.client.get(reverse("catalogos:importar")).status_code, 403)
        self.entrar("administracion")
        self.assertEqual(self.client.get(reverse("catalogos:importar")).status_code, 200)
        self.assertContains(self.client.get(reverse("configuracion:inicio")), reverse("catalogos:importar"))

    def _importar(self, nombre, filas):
        url = reverse(f"catalogos:importar_{nombre}")
        r = self.client.post(url, {"accion": "revisar", "archivo": excel(filas)})
        self.assertEqual(r.status_code, 200, r.content[:2000])
        return self.client.post(url, {"accion": "confirmar", "token": r.context["token"]})

    def test_clientes(self):
        self.entrar("direccion")
        self._importar("clientes", [["NOMBRE", "TEL", "ATENCION", "MUNICIPIO"], ["Aceros", "3312345678", "Ana", "Zapopan"]])
        cliente = Contacto.objects.get(nombre="Aceros")
        self.assertTrue(cliente.es_cliente)
        self.assertEqual(cliente.personas.get().nombre, "Ana")
        self.assertTrue(cliente.ficha_cliente.codigo)

    def test_proveedores(self):
        self.entrar("direccion")
        self._importar("proveedores", [["PROVEEDOR", "EMAIL"], ["Bombas SA", "ventas@bombas.mx"]])
        self.assertTrue(Contacto.objects.get(nombre="Bombas SA").es_proveedor)

    def test_productos(self):
        self.entrar("direccion")
        fabrica.almacen()
        self._importar("productos", [["CODIGO", "DESCRIPCION", "EXIST", "COSTO", "MONEDA", "LINEA"],
                                     ["ab-1", "AB-1 SELLO", 4, 12.5, "DLS", "Goulds"]])  # fmt: skip
        p = self.client.get(reverse("catalogos:productos"), {"q": "AB-1"}).context["filas"][0]
        self.assertEqual((p[0].codigo, p[0].nombre, p[1].moneda_costo, p[1].marca.nombre), ("AB-1", "SELLO", "USD", "GOULDS"))
        self.assertEqual(p[0].existencia, 4)
