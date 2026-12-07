"""djangom.contactos: fusión de duplicados, alcance «solo mis contactos», vistas (página, htmx y JSON), exportar,
importar, el detalle en pestañas con sus secciones, y admin.

Portadas: de Creativo, que un registro ajeno responde 404 (no 403) y que en el aviso de duplicado Enter no confirma
(«Es otro, guardar» va después de «Guardar»); de cimejal, el RFC repetido con enlace al que ya existe, el responsable
que se conserva aunque ya no esté activo y el importador que define el tipo por el largo del RFC. Nuevas: la fusión
que mueve lo de otras apps (FK oculta y protegida, M2M, OneToOne, GenericForeignKey) y el CP que Excel dejó sin su 0.
"""

import io

import openpyxl
from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom.adjuntos.models import Adjunto
from djangom.auditoria import Evento, historial, registros_de
from djangom.contactos import servicios
from djangom.contactos.models import Contacto, Direccion, PersonaDeContacto
from djangom.contactos.secciones import quitar_seccion, registrar_seccion
from djangom.importar.vistas import CARPETA
from tests.app_prueba.models import FichaFiscal, Pedido
from tests.contactos_base import AJUSTES, FETCH, HTMX, RFC_FISICA, RFC_MORAL, Base, User, empresa, persona

DIR = {"calle": "Calle 1", "estado": "JAL", "cp": "44100"}


class FusionTest(Base):
    def setUp(self):
        self.a = self.crear(empresa(rfc="", regimen_fiscal="", cp_fiscal="", nombre="Norte"), etiquetas=["Mayoreo"])
        self.b = self.crear(empresa(nombre="Norte SA", correo="b@norte.mx"), etiquetas=["Sur"])

    def test_mueve_todo_y_completa_lo_vacio(self):
        servicios.agregar_direccion(self.a, self.jefe, DIR)
        db = servicios.agregar_direccion(self.b, self.jefe, {**DIR, "calle": "Calle B"})
        servicios.agregar_persona(self.b, self.jefe, {"nombre": "Laura", "principal": True})
        pedido = Pedido.objects.create(folio="P-1", cliente=self.b)  # FK oculta y PROTECT: si no se mueve, no se borra
        otro = Pedido.objects.create(folio="P-2", cliente=self.a)
        otro.proveedores.add(self.a, self.b)
        pedido.proveedores.add(self.b)
        Adjunto.objects.create(content_type_id=_ct(), object_id=str(self.b.pk), nombre="acta.pdf", tamano=1)
        b_pk = self.b.pk
        resultado = servicios.fusionar(self.a, self.b, self.jefe)
        a = resultado.contacto
        self.assertFalse(Contacto.objects.filter(pk=b_pk).exists())
        db.refresh_from_db()
        self.assertEqual((db.contacto, db.principal), (a, False))  # la principal de a se queda
        self.assertTrue(PersonaDeContacto.objects.get(nombre="Laura").principal)
        pedido.refresh_from_db()
        self.assertEqual(pedido.cliente, a)
        self.assertEqual(list(otro.proveedores.all()), [a])  # sin repetir
        self.assertEqual(list(pedido.proveedores.all()), [a])
        self.assertEqual(Adjunto.objects.get().object_id, str(a.pk))
        self.assertEqual(
            (a.rfc, a.regimen_fiscal, a.correo), (RFC_MORAL, "601", "b@norte.mx")
        )  # RFC único: b ya no está
        self.assertEqual(sorted(e.nombre for e in a.etiquetas.all()), ["Mayoreo", "Sur"])
        ultimo = historial(a).first()
        self.assertEqual(ultimo.cambios["Fusión"], [None, f"Norte SA (#{b_pk})"])
        self.assertEqual(ultimo.datos["movidos"]["pedidos"], 2)  # la FK y una fila del M2M
        borrado = registros_de(Contacto).get(object_id=str(b_pk), evento=Evento.BORRADO)
        self.assertEqual(borrado.datos["foto"]["rfc"], RFC_MORAL)

    def test_one_to_one_de_los_dos_no_se_junta_y_no_cambia_nada(self):
        FichaFiscal.objects.create(contacto=self.a, clave="A")
        FichaFiscal.objects.create(contacto=self.b, clave="B")
        with self.assertRaises(ValidationError):
            servicios.fusionar(self.a, self.b, self.jefe)
        self.assertTrue(Contacto.objects.filter(pk=self.b.pk).exists())

    def test_one_to_one_solo_del_duplicado_se_mueve(self):
        FichaFiscal.objects.create(contacto=self.b, clave="B")
        servicios.fusionar(self.a, self.b, self.jefe)
        self.assertEqual(FichaFiscal.objects.get().contacto, self.a)

    def test_mismo_contacto_o_persona_sin_personas(self):
        with self.assertRaises(ValidationError):
            servicios.fusionar(self.a, self.a, self.jefe)
        p = self.crear(persona())
        servicios.agregar_persona(self.b, self.jefe, {"nombre": "Laura"})
        with self.assertRaises(ValidationError):
            servicios.fusionar(p, self.b, self.jefe)

    def test_vista_pide_administrar_y_junta(self):
        url = reverse("djangom_contactos:fusionar", args=[self.a.pk])
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.jefe)
        self.assertContains(self.client.get(url), "Norte SA")
        r = self.client.post(url, {"eliminar": self.b.pk})
        self.assertRedirects(r, reverse("djangom_contactos:detalle", args=[self.a.pk]), fetch_redirect_response=False)
        self.assertFalse(Contacto.objects.filter(pk=self.b.pk).exists())


def _ct():
    from django.contrib.contenttypes.models import ContentType

    return ContentType.objects.get_for_model(Contacto).pk


@override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True})
class AlcanceTest(Base):
    def test_solo_mis_contactos(self):
        mio = self.crear(empresa(responsable=self.vendedor))
        ajeno = self.crear(persona(responsable=self.otro_vendedor))
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_contactos:listado"), **FETCH)
        self.assertEqual([c["id"] for c in r.json()["resultados"]], [mio.pk])
        self.assertEqual(self.client.get(reverse("djangom_contactos:detalle", args=[ajeno.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("djangom_contactos:archivar", args=[ajeno.pk])).status_code, 404)
        self.client.force_login(self.jefe)  # administrar ve todos
        self.assertEqual(self.client.get(reverse("djangom_contactos:listado"), **FETCH).json()["total"], 2)

    def test_buscar_json_filtra_por_tipo(self):
        """`?tipo=proveedor` (el autocompletar del proveedor en compras) ofrece solo proveedores; `cliente`, solo
        clientes; otro valor no filtra."""
        cliente = self.crear(persona(responsable=self.vendedor, nombre="Norte Cliente", es_cliente=True,
                                     es_proveedor=False))  # fmt: skip
        proveedor = self.crear(persona(responsable=self.vendedor, nombre="Norte Proveedor", es_cliente=False,
                                       es_proveedor=True))  # fmt: skip
        url = reverse("djangom_contactos:buscar")
        self.client.force_login(self.jefe)

        def ids(**extra):
            return {c["id"] for c in self.client.get(url, {"q": "norte", **extra}, **FETCH).json()["resultados"]}

        self.assertEqual(ids(tipo="proveedor"), {proveedor.pk})
        self.assertEqual(ids(tipo="cliente"), {cliente.pk})
        self.assertEqual(ids(tipo="otro"), {cliente.pk, proveedor.pk})
        self.assertEqual(ids(), {cliente.pk, proveedor.pk})

    def test_buscar_json_con_alcance_activos_y_permiso(self):
        """El JSON del autocompletar (djangom.ui.widgets.Autocompletar) no ofrece lo ajeno ni lo archivado."""
        mio = self.crear(empresa(responsable=self.vendedor, nombre="Norte Industrial", nombre_comercial="Norte"))
        self.crear(persona(responsable=self.otro_vendedor, nombre="Norteña Ajena"))
        archivado = self.crear(persona(responsable=self.vendedor, nombre="Norte Viejo"))
        servicios.archivar(archivado, self.jefe)
        url = reverse("djangom_contactos:buscar")
        self.client.force_login(self.vendedor)
        r = self.client.get(url, {"q": "norte"}, **FETCH)
        self.assertEqual(
            r.json(),
            {
                "resultados": [{"id": mio.pk, "nombre": "Norte Industrial", "detalle": "Norte · EJE010101AB1"}],
                "mas": False,
            },
        )
        self.assertEqual(self.client.get(url, {"q": "  "}).json(), {"resultados": [], "mas": False})
        self.assertEqual(self.client.get(url, {"q": "EJE010101"}).json()["resultados"][0]["id"], mio.pk)
        self.client.force_login(self.jefe)  # administrar ve todos
        self.assertEqual(len(self.client.get(url, {"q": "norte"}).json()["resultados"]), 2)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url, {"q": "norte"}, **FETCH).status_code, 403)
        self.assertEqual(self.client.post(url, {"q": "norte"}).status_code, 405)

    @override_settings(DJANGOM=AJUSTES)
    def test_apagado_ve_todos(self):
        self.crear(persona(responsable=self.otro_vendedor))
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_contactos:listado"), **FETCH).json()["total"], 1)


class ListadoTest(Base):
    def setUp(self):
        self.norte = self.crear(empresa(nombre="Fábrica Ñandú", telefono="33 1234 5678"), etiquetas=["Mayoreo"])
        self.prov = self.crear(persona(es_cliente=False, es_proveedor=True, responsable=self.vendedor))
        servicios.agregar_persona(self.norte, self.jefe, {"nombre": "Laura Méndez"})
        self.client.force_login(self.consulta)
        self.url = reverse("djangom_contactos:listado")

    def ids(self, **filtros):
        return [c["id"] for c in self.client.get(self.url, filtros, **FETCH).json()["resultados"]]

    def test_pagina_con_filas_y_tarjetas(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'data-etiqueta="RFC"')
        self.assertContains(r, "+52 33 1234 5678")
        self.assertNotContains(r, "Nuevo contacto")  # consulta solo ve

    def test_titulo_con_el_nombre_del_modulo(self):
        self.assertContains(self.client.get(self.url), "<title>Contactos")
        with override_settings(DJANGOM={"CONTACTOS_NOMBRE": "Clientes"}):  # hatch-crm: el menú decía otra cosa
            self.assertContains(self.client.get(self.url), "<title>Clientes")

    def test_busqueda_sin_acentos_telefono_y_persona(self):
        self.assertEqual(self.ids(q="fabrica nandu"), [self.norte.pk])
        self.assertEqual(self.ids(q="(33) 1234-5678"), [self.norte.pk])
        self.assertEqual(self.ids(q="laura mendez"), [self.norte.pk])
        self.assertEqual(self.ids(q=RFC_MORAL.lower()), [self.norte.pk])

    def test_filtros(self):
        self.assertEqual(self.ids(rol="proveedor"), [self.prov.pk])
        self.assertEqual(self.ids(etiqueta=self.norte.etiquetas.get().pk), [self.norte.pk])
        self.assertEqual(self.ids(responsable=self.vendedor.pk), [self.prov.pk])
        self.assertEqual(self.ids(responsable="sin"), [self.norte.pk])
        servicios.archivar(self.prov, self.jefe)
        self.assertEqual(self.ids(), [self.norte.pk])
        self.assertEqual(self.ids(estado="archivados"), [self.prov.pk])
        self.assertEqual(len(self.ids(estado="todos", etiqueta="x", responsable="¹")), 2)  # basura: se ignora

    @override_settings(DJANGOM={"CONTACTOS_POR_PAGINA": 1})
    def test_paginacion_y_htmx(self):
        r = self.client.get(self.url, {"pagina": 2, "rol": ""})
        self.assertContains(r, "Página 2 de 2")
        parcial = self.client.get(self.url, **HTMX)
        self.assertNotContains(parcial, "<html")
        self.assertContains(parcial, "dm-tabla")

    def test_sin_permiso_y_sin_sesion(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_exportar_excel_con_los_filtros(self):
        r = self.client.get(reverse("djangom_contactos:exportar"), {"rol": "cliente"})
        self.assertIn("spreadsheetml", r["Content-Type"])
        hoja = openpyxl.load_workbook(io.BytesIO(r.content)).worksheets[0]
        valores = [c for fila in hoja.iter_rows(values_only=True) for c in fila]
        self.assertIn("Fábrica Ñandú", valores)
        self.assertNotIn(self.prov.nombre, valores)


class DetalleYFormTest(Base):
    def setUp(self):
        self.c = self.crear()
        self.client.force_login(self.vendedor)
        self.detalle = reverse("djangom_contactos:detalle", args=[self.c.pk])

    def test_alta_ok_con_etiquetas_nuevas(self):
        r = self.client.post(
            reverse("djangom_contactos:nuevo"),
            {"tipo": "persona", "nombre": "Juan López", "es_cliente": "on", "rfc": "lopj-800101-ab1",
             "regimen_fiscal": "612", "cp_fiscal": "06600", "etiquetas_nuevas": "Norte, mayoreo"},
        )  # fmt: skip
        nuevo = Contacto.objects.get(nombre="Juan López")
        self.assertRedirects(r, reverse("djangom_contactos:detalle", args=[nuevo.pk]), fetch_redirect_response=False)
        self.assertEqual((nuevo.rfc, nuevo.etiquetas.count()), ("LOPJ800101AB1", 2))
        self.assertEqual(historial(nuevo).get().usuario, self.vendedor)

    def test_alta_con_errores_vuelve_con_422(self):
        r = self.client.post(reverse("djangom_contactos:nuevo"), {"tipo": "empresa", "nombre": "X", "rfc": RFC_FISICA})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "lleva RFC de 12 caracteres", status_code=422)
        self.assertContains(r, "data-dm-resumen-errores", status_code=422)

    def test_aviso_de_duplicado_y_es_otro(self):
        datos = {"tipo": "empresa", "nombre": "ejemplo industrial", "es_cliente": "on"}
        r = self.client.post(reverse("djangom_contactos:nuevo"), datos)
        self.assertContains(r, "Ya hay un contacto que se parece", status_code=422)
        html = r.content.decode()
        self.assertLess(html.index(">Guardar</button>"), html.index('name="es_otro"'))  # Enter no confirma
        r = self.client.post(reverse("djangom_contactos:nuevo"), {**datos, "es_otro": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Contacto.objects.count(), 2)

    def test_rfc_repetido_enlaza_al_que_existe(self):
        r = self.client.post(reverse("djangom_contactos:nuevo"), {**empresa(nombre="Otro"), "es_otro": "1"})
        self.assertContains(r, "Ya hay un contacto con ese RFC", status_code=422)
        self.assertContains(r, f'href="{self.detalle}"', status_code=422)

    def test_editar_por_fetch(self):
        url = reverse("djangom_contactos:editar", args=[self.c.pk])
        self.assertContains(self.client.get(url), "+52" if self.c.telefono else "Datos fiscales")
        datos = {**empresa(), "nombre": "Ejemplo Renombrado", "es_cliente": "on", "telefono": "378 555 0100"}
        r = self.client.post(url, datos, **FETCH)
        self.assertEqual(r.json()["id"], self.c.pk)
        self.c.refresh_from_db()
        self.assertEqual((self.c.nombre, self.c.telefono), ("Ejemplo Renombrado", "523785550100"))

    def test_direcciones_y_personas_por_dialogo(self):
        nueva = reverse("djangom_contactos:direccion_nueva", args=[self.c.pk])
        r = self.client.post(
            nueva, {"dir-tipo": "entrega", "dir-calle": "Calle 1", "dir-cp": "441", "dir-pais": "MEX"}, **FETCH
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("dir-cp", r.json()["errores"])
        r = self.client.post(
            nueva,
            {"dir-tipo": "entrega", "dir-calle": "Calle 1", "dir-cp": "44100", "dir-estado": "JAL", "dir-pais": "MEX"},
            **FETCH,
        )
        self.assertTrue(r.json()["ok"])
        d = Direccion.objects.get()
        self.assertContains(self.client.get(self.detalle), "&quot;dir-calle&quot;: &quot;Calle 1&quot;")
        self.client.post(
            reverse("djangom_contactos:direccion_editar", args=[d.pk]),
            {"dir-tipo": "fiscal", "dir-calle": "Calle 2", "dir-cp": "44100", "dir-estado": "JAL", "dir-pais": "MEX"},
            **FETCH,
        )
        d.refresh_from_db()
        self.assertEqual((d.tipo, d.calle), ("fiscal", "Calle 2"))
        r = self.client.post(
            reverse("djangom_contactos:persona_nueva", args=[self.c.pk]),
            {"per-nombre": "Laura", "per-telefono": "33 1234 5678"},
            **FETCH,
        )
        self.assertTrue(r.json()["ok"])
        p = PersonaDeContacto.objects.get()
        self.client.post(reverse("djangom_contactos:persona_quitar", args=[p.pk]))
        self.client.post(reverse("djangom_contactos:direccion_quitar", args=[d.pk]))
        self.assertFalse(Direccion.objects.exists() or PersonaDeContacto.objects.exists())

    def test_archivar_y_reactivar(self):
        self.client.post(reverse("djangom_contactos:archivar", args=[self.c.pk]))
        self.c.refresh_from_db()
        self.assertFalse(self.c.activo)
        self.client.post(reverse("djangom_contactos:reactivar", args=[self.c.pk]))
        self.c.refresh_from_db()
        self.assertTrue(self.c.activo)

    def test_consulta_no_edita(self):
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.post(reverse("djangom_contactos:archivar", args=[self.c.pk])).status_code, 403)

    def test_responsable_inactivo_se_conserva_en_la_lista(self):
        """cimejal: guardar no le quita el contacto a quien ya era responsable aunque se haya dado de baja."""
        baja = User.objects.create_user("baja", is_active=False)
        servicios.actualizar(self.c, self.jefe, {"responsable": baja})
        form = self.client.get(reverse("djangom_contactos:editar", args=[self.c.pk])).context["form"]
        self.assertIn(baja, form.fields["responsable"].queryset)


def libro(filas) -> SimpleUploadedFile:
    wb = openpyxl.Workbook()
    hoja = wb.active
    hoja.append(["Nombre", "Tipo", "RFC", "Régimen", "CP", "Teléfono", "Etiquetas"])
    for fila in filas:
        hoja.append(fila)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("contactos.xlsx", buf.getvalue())


class PestanasTest(Base):
    """hatch-crm 2026-10-27, ficha de cliente con pestañas: el detalle dejó de ser una página larga con anclas. Cada
    pestaña es un enlace ?pestana=<clave>, solo se consulta y se pinta la activa, y cada acción vuelve a la suya."""

    def setUp(self):
        self.c = self.crear()
        self.client.force_login(self.vendedor)
        self.detalle = reverse("djangom_contactos:detalle", args=[self.c.pk])
        self.llamadas = []

    def seccion(self, titulo, **kw):
        def contexto(request, contacto):
            self.llamadas.append(titulo)
            return {"dato": "visible"}

        s = registrar_seccion(titulo, "pruebas/seccion_contacto.html", contexto=contexto, **kw)
        self.addCleanup(quitar_seccion, s.clave)
        return s

    def pestana(self, clave, **extra):
        return self.client.get(self.detalle, {"pestana": clave, **extra})

    def test_por_defecto_datos_y_nada_mas(self):
        self.seccion("Notas extra")
        r = self.client.get(self.detalle)
        self.assertContains(r, '<nav class="dm-pestanas" aria-label="Secciones del contacto">')
        self.assertContains(r, '<a href="?pestana=datos" aria-current="page">Datos</a>', html=True)
        self.assertContains(r, "Listo para facturar")
        self.assertContains(r, 'id="dm-dialogo-direccion"')
        for clave in ("notas-extra", "actividades", "documentos", "historial"):
            self.assertContains(r, f'href="?pestana={clave}"')
        self.assertNotContains(r, "creó el registro")
        self.assertNotContains(r, 'id="dm-adjuntos"')
        self.assertNotContains(r, "adjuntos.css")
        self.assertNotContains(r, 'id="seccion-notas-extra"')
        self.assertEqual(self.llamadas, [])  # el contexto de una sección cerrada no se calcula

    def test_clave_desconocida_cae_en_datos(self):
        r = self.pestana("no-existe")
        self.assertContains(r, '<a href="?pestana=datos" aria-current="page">Datos</a>', html=True)
        self.assertContains(r, "Listo para facturar")

    def test_seccion_registrada_solo_en_su_pestana(self):
        self.seccion("Notas extra")
        r = self.pestana("notas-extra")
        self.assertContains(r, 'id="seccion-notas-extra"')
        self.assertContains(r, "visible")
        self.assertContains(r, '<a href="?pestana=notas-extra" aria-current="page">Notas extra</a>', html=True)
        self.assertNotContains(r, "Listo para facturar")
        self.assertNotContains(r, 'id="dm-dialogo-direccion"')
        self.assertEqual(self.llamadas, ["Notas extra"])

    def test_permiso_y_condicion_ocultan_la_pestana(self):
        # Claves propias de la prueba: quitar «ventas» o «cuenta» al limpiar borraría las que registran esos módulos.
        self.seccion("Con permiso", permiso="contactos.administrar")
        self.seccion("Solo proveedores", condicion=lambda request, contacto: contacto.es_proveedor)
        self.seccion("Este contacto", condicion=lambda request, contacto: contacto.pk == self.c.pk)
        r = self.client.get(self.detalle)
        self.assertNotContains(r, "?pestana=con-permiso")
        self.assertNotContains(r, "?pestana=solo-proveedores")
        self.assertContains(r, "?pestana=este-contacto")
        for clave in ("con-permiso", "solo-proveedores"):  # pedirla a mano tampoco la abre
            self.assertContains(self.pestana(clave), "Listo para facturar")
        self.assertEqual(self.llamadas, [])
        self.client.force_login(self.jefe)
        self.assertContains(self.pestana("con-permiso"), 'id="seccion-con-permiso"')

    def test_acciones_a_la_derecha_del_titulo(self):
        """hatch-crm 2026-10-27: «Nuevo pendiente» quedaba bajo el título y pegado a la tabla; con `acciones` va en
        el renglón del título, como «Agregar dirección», con el mismo contexto que la sección."""
        self.seccion("Con botón", acciones="pruebas/seccion_acciones.html")
        r = self.pestana("con-boton")
        self.assertContains(
            r,
            '<div class="dm-contactos-titulo"><h2 id="seccion-con-boton-titulo">Con botón</h2>'
            f'<a class="dm-btn dm-btn-chico" href="/nuevo/{self.c.pk}">Nuevo visible</a></div>',
            html=True,
        )
        self.assertEqual(self.llamadas, ["Con botón"])  # el contexto se calcula una vez para las dos plantillas
        self.seccion("Sin botón")
        r = self.pestana("sin-boton")
        self.assertContains(r, '<h2 id="seccion-sin-boton-titulo">Sin botón</h2>', html=True)
        self.assertNotContains(r, 'class="dm-contactos-titulo"')

    def test_clave_reservada(self):
        with self.assertRaises(ValueError):
            registrar_seccion("Historial", "pruebas/seccion_contacto.html")

    def test_documentos_e_historial(self):
        r = self.pestana("documentos")
        self.assertContains(r, 'id="dm-adjuntos"')
        self.assertContains(r, "adjuntos.css")
        self.assertContains(r, f'name="next" value="{self.detalle}?pestana=documentos"')
        self.assertNotContains(r, "creó el registro")
        r = self.pestana("historial")
        self.assertContains(r, "creó el registro")
        self.assertNotContains(r, 'id="dm-adjuntos"')
        self.assertNotContains(r, 'id="dm-dialogo-direccion"')

    def test_conserva_el_query_string(self):
        r = self.pestana("historial", periodo="mes", pagina="3")
        self.assertContains(r, 'href="?pestana=datos&amp;periodo=mes"')  # la página 3 no existe en otra pestaña
        self.assertNotContains(r, "pagina=3")

    def test_acciones_vuelven_a_su_pestana(self):
        datos = f"{self.detalle}?pestana=datos"
        r = self.client.post(
            reverse("djangom_contactos:direccion_nueva", args=[self.c.pk]),
            {"dir-tipo": "entrega", "dir-calle": "Calle 1", "dir-cp": "44100", "dir-estado": "JAL", "dir-pais": "MEX"},
        )
        self.assertRedirects(r, f"{datos}#direcciones", fetch_redirect_response=False)
        d = Direccion.objects.get(contacto=self.c)
        r = self.client.post(reverse("djangom_contactos:direccion_quitar", args=[d.pk]))
        self.assertRedirects(r, f"{datos}#direcciones", fetch_redirect_response=False)
        r = self.client.post(reverse("djangom_contactos:archivar", args=[self.c.pk]))
        self.assertRedirects(r, datos, fetch_redirect_response=False)
        r = self.client.post(reverse("djangom_contactos:reactivar", args=[self.c.pk]))
        self.assertRedirects(r, datos, fetch_redirect_response=False)

    def test_subir_documento_vuelve_a_documentos(self):
        # djangom.adjuntos vuelve al `next` que pinta su panel (la ruta completa, con ?pestana=documentos).
        documentos = f"{self.detalle}?pestana=documentos"
        r = self.client.post(
            reverse("djangom_adjuntos:subir", args=[_ct(), self.c.pk]),
            {"archivos": SimpleUploadedFile("acta.pdf", b"%PDF-1.4 prueba", content_type="application/pdf"),
             "next": documentos},
        )  # fmt: skip
        self.assertRedirects(r, f"{documentos}#dm-adjuntos", fetch_redirect_response=False)
        adjunto = Adjunto.objects.get()
        r = self.client.post(reverse("djangom_adjuntos:archivar", args=[adjunto.pk]), {"next": documentos})
        self.assertRedirects(r, f"{documentos}#dm-adjuntos", fetch_redirect_response=False)


class ImportarTest(Base):
    def tearDown(self):
        # La vista previa con errores deja su archivo en el storage compartido; test_importar cuenta los que quedan.
        _, archivos = default_storage.listdir(CARPETA)
        for nombre in archivos:
            default_storage.delete(f"{CARPETA}/{nombre}")

    def importar(self, filas):
        url = reverse("djangom_contactos:importar")
        r = self.client.post(url, {"accion": "revisar", "archivo": libro(filas)})
        if "token" not in (r.context or {}):
            return r
        return self.client.post(url, {"accion": "confirmar", "token": r.context["token"]})

    def test_pide_administrar(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_contactos:importar")).status_code, 403)

    def test_importa_tipo_por_rfc_cp_sin_cero_y_actualiza_por_nombre(self):
        self.client.force_login(self.jefe)
        r = self.importar([
            ["Distribuidora Uno", None, RFC_MORAL, "601", 6600, "33 1234 5678", "Norte, Mayoreo"],
            ["Pedro Gómez", None, RFC_FISICA, "612", "44100", None, None],
        ])  # fmt: skip
        self.assertEqual(r.status_code, 302)
        uno = Contacto.objects.get(nombre="Distribuidora Uno")
        self.assertEqual(
            (uno.tipo, uno.cp_fiscal, uno.telefono, uno.etiquetas.count()), ("empresa", "06600", "523312345678", 2)
        )
        self.assertEqual(Contacto.objects.get(nombre="Pedro Gómez").tipo, "persona")
        self.assertEqual(historial(uno).get().origen, "importar")
        self.importar([["distribuidora uno", None, None, None, None, "378 555 0100", None]])
        uno.refresh_from_db()
        self.assertEqual((uno.telefono, uno.nombre), ("523785550100", "Distribuidora Uno"))

    def test_rfc_de_otro_contacto_es_error_de_fila(self):
        self.crear()
        self.client.force_login(self.jefe)
        r = self.importar([["Otro nombre", "Empresa", RFC_MORAL, "601", "44100", None, None]])
        self.assertContains(r, "Ya hay un contacto con ese RFC", status_code=r.status_code)
        self.assertEqual(Contacto.objects.count(), 1)


class AdminTest(Base):
    def test_changelist(self):
        self.crear()
        admin = User.objects.create_superuser("root", password="x")
        self.client.force_login(admin)
        self.assertContains(self.client.get("/admin/djangom_contactos/contacto/"), "Ejemplo Industrial")


class SobrescribirPlantillaTests(SimpleTestCase):
    def test_dirs_gana_sobre_la_app(self):
        """MaxiFum, 2026-11-15: crm/templates no sobrescribía una plantilla de contactos con crm después en
        INSTALLED_APPS (así es Django). Lo documentado en docs/dominio.md#interfaz: TEMPLATES["DIRS"] gana siempre."""
        import tempfile
        from pathlib import Path

        from django.conf import settings
        from django.template.loader import get_template

        with tempfile.TemporaryDirectory() as carpeta:
            destino = Path(carpeta, "djangom", "contactos")
            destino.mkdir(parents=True)
            (destino / "listado.html").write_text("propia del CRM")
            plantillas = [{**settings.TEMPLATES[0], "DIRS": [carpeta, *settings.TEMPLATES[0]["DIRS"]]}]
            with override_settings(TEMPLATES=plantillas):
                self.assertEqual(get_template("djangom/contactos/listado.html").render(), "propia del CRM")
