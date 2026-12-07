"""djangom.catalogo: pantallas, permisos, exportar e importar por la vista, y el JSON de búsqueda para los documentos.

Los modelos, `precio_de` y los servicios están en tests/test_catalogo.py. El JSON de búsqueda sigue a Creativo H18:
un producto sin precio de catálogo no propone $0 (`precio` null y `sin_precio`), el documento lo pide a mano.
"""

import io
import json

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from djangom.auditoria import Evento, Registro, historial
from djangom.catalogo.models import Categoria, ListaPrecios, PrecioEnLista, Producto
from djangom.texto import buscar
from tests.busqueda_base import BusquedaNormalizada
from tests.catalogo_base import AYER, FETCH, Base, D, libro, producto, renglon

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def url(nombre, *args):
    return reverse(f"djangom_catalogo:{nombre}", args=args)


def datos_producto(**cambios):
    datos = {
        "tipo": "producto", "codigo": "N-1", "nombre": "Nuevo", "categoria": "", "unidad": "H87", "unidad_texto": "pieza",
        "clave_prod_serv": "01010101", "precio": "10", "moneda": "MXN", "costo": "", "objeto_impuesto": "02",
        "iva": "16", "ieps_tasa": "", "retiene_iva": "", "retiene_isr": "", "inventariable": "on", "descripcion": "",
    }  # fmt: skip
    datos.update(cambios)
    return {k: v for k, v in datos.items() if v is not None}


class PermisosTests(Base):
    def test_sin_sesion_al_login(self):
        r = self.client.get(url("productos"))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/entrar/"))

    def test_sin_rol_403(self):
        self.client.force_login(self.usuario("nadie"))
        self.assertEqual(self.client.get(url("productos")).status_code, 403)

    def test_consulta_ve_pero_no_edita(self):
        self.client.force_login(self.consulta)
        r = self.client.get(url("productos"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Nuevo producto")
        self.assertEqual(self.client.post(url("producto_nuevo"), datos_producto()).status_code, 403)
        self.assertEqual(self.client.get(url("importar")).status_code, 403)
        self.assertFalse(Producto.objects.exists())

    def test_el_ajuste_masivo_es_de_administrar(self):
        self.client.force_login(self.captura)
        self.assertEqual(self.client.get(url("ajuste")).status_code, 403)
        self.client.force_login(self.jefe)
        self.assertEqual(self.client.get(url("ajuste")).status_code, 200)

    @override_settings(DJANGOM={"CATALOGO_PERMISO_BUSCAR": "adjuntos.editar"})
    def test_el_permiso_de_buscar_se_configura(self):
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.get(url("buscar"), {"q": "x"}).status_code, 403)
        self.client.force_login(self.captura)  # captura tiene adjuntos.editar
        self.assertEqual(self.client.get(url("buscar"), {"q": "x"}).status_code, 200)


class ListadoTests(Base):
    def setUp(self):
        self.client.force_login(self.consulta)
        self.cafe = producto("CAF-1", "120", nombre="Café de grano", categoria=self.tarjetas)
        self.te = producto("TE-1", "80", nombre="Té verde", categoria=self.servicios_cat)
        self.diseno = producto("SRV-1", "0", nombre="Diseño", tipo="servicio", inventariable=False)
        self.viejo = producto("OLD-1", "5", nombre="Café viejo", activo=False)

    def codigos(self, **params):
        r = self.client.get(url("productos"), params)
        self.assertEqual(r.status_code, 200)
        return [p.codigo for p in r.context["pagina"]]

    def test_busca_sin_acentos_por_codigo_y_nombre(self):
        self.assertEqual(self.codigos(q="cafe"), ["CAF-1"])
        self.assertEqual(self.codigos(q="DISENO"), ["SRV-1"])
        self.assertEqual(self.codigos(q="te-1"), ["TE-1"])

    def test_filtros(self):
        self.assertEqual(self.codigos(categoria=self.papeleria.pk), ["CAF-1"])  # incluye subcategorías
        self.assertEqual(self.codigos(tipo="servicio"), ["SRV-1"])
        self.assertEqual(self.codigos(estado="archivados"), ["OLD-1"])
        self.assertEqual(self.codigos(estado="todos", q="cafe"), ["CAF-1", "OLD-1"])

    def test_pinta_la_tabla_y_sin_precio(self):
        r = self.client.get(url("productos"))
        self.assertContains(r, 'data-etiqueta="Precio base"')
        self.assertContains(r, "$120.00")
        self.assertContains(r, "Sin precio")
        self.assertContains(r, "Papelería › Tarjetas")

    def test_vacio_con_filtros(self):
        self.assertContains(self.client.get(url("productos"), {"q": "zzz"}), "Sin resultados")

    def test_exportar_e_importar_el_mismo_archivo(self):
        r = self.client.get(url("productos"), {"q": "cafe", "exportar": "xlsx"})
        self.assertEqual(r["Content-Type"], XLSX)
        hoja = openpyxl.load_workbook(io.BytesIO(r.content)).active
        filas = [[c.value for c in fila] for fila in hoja.iter_rows()]
        encabezados = next(f for f in filas if f and f[0] == "Código")
        self.assertIn("Clave SAT", encabezados)
        self.assertIn("CAF-1", [f[0] for f in filas])
        from djangom.catalogo.importacion import ImportarProductos

        resultado = ImportarProductos().validar(io.BytesIO(r.content))
        self.assertEqual(resultado.lista_de_errores(), [])
        self.assertEqual(resultado.conteo["sin_cambios"], 1)


class DetalleTests(Base):
    def setUp(self):
        self.client.force_login(self.captura)
        self.p = producto("A-1", "100", nombre="Artículo", retiene_iva=D("0.106667"))
        self.lista_ = self.lista("Mayoreo")
        renglon(self.lista_, self.p, descuento="10")

    def test_datos_listas_e_historial(self):
        r = self.client.get(url("producto", self.p.pk))
        self.assertContains(r, "10.6667 %")
        self.assertContains(r, "Mayoreo")
        self.assertContains(r, "$90.00")
        self.assertContains(r, "dm-auditoria")
        self.assertNotContains(r, "dm-adjuntos")

    @override_settings(DJANGOM={"ADJUNTOS_MODELOS": ["djangom_catalogo.producto"]})
    def test_adjuntos_si_el_proyecto_los_habilita(self):
        self.assertContains(self.client.get(url("producto", self.p.pk)), "Imagen y ficha técnica")

    def test_inexistente_404(self):
        self.assertEqual(self.client.get(url("producto", 999)).status_code, 404)

    def test_cambiar_precio_por_fetch(self):
        r = self.client.post(url("producto_precio", self.p.pk), {"precio": "110", "nota": "Proveedor"}, **FETCH)
        self.assertEqual(r.json()["ok"], True)
        self.p.refresh_from_db()
        self.assertEqual(self.p.precio, D("110"))
        r = self.client.post(url("producto_precio", self.p.pk), {"precio": "-1"}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("precio", r.json()["errores"])

    def test_archivar_y_reactivar(self):
        self.client.post(url("producto_archivar", self.p.pk))
        self.p.refresh_from_db()
        self.assertFalse(self.p.activo)
        self.assertContains(self.client.get(url("producto", self.p.pk)), "Reactivar producto")
        self.client.post(url("producto_archivar", self.p.pk))
        self.p.refresh_from_db()
        self.assertTrue(self.p.activo)


class FormularioTests(Base):
    def setUp(self):
        self.client.force_login(self.captura)

    def test_alta_va_al_detalle_y_audita(self):
        r = self.client.post(url("producto_nuevo"), datos_producto(ieps_tasa="8", retiene_isr="1.25"))
        p = Producto.objects.get()
        self.assertRedirects(r, url("producto", p.pk))
        self.assertEqual((p.ieps_tasa, p.retiene_isr), (D("0.08"), D("0.0125")))
        self.assertEqual(historial(p).get().evento, Evento.CREADO)

    def test_clave_sat_invalida_vuelve_con_el_error(self):
        r = self.client.post(url("producto_nuevo"), datos_producto(clave_prod_serv="123", unidad="!!"))
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "8 dígitos", status_code=422)
        self.assertContains(r, "2 o 3 letras", status_code=422)
        self.assertContains(r, 'value="Nuevo"', status_code=422)  # lo escrito no se pierde
        self.assertFalse(Producto.objects.exists())

    def test_servicio_se_guarda_sin_inventario(self):
        self.client.post(url("producto_nuevo"), datos_producto(tipo="servicio", unidad="E48"))
        self.assertFalse(Producto.objects.get().inventariable)

    def test_edicion_por_fetch_con_errores_por_campo(self):
        p = producto("E-1", "10", nombre="Editable", ieps_tasa=D("0.08"))
        r = self.client.get(url("producto_editar", p.pk))
        self.assertContains(r, 'name="ieps_tasa" value="8"')  # en por ciento, como se escribe
        self.assertContains(r, 'list="dm-cat-unidades"')
        r = self.client.post(
            url("producto_editar", p.pk), datos_producto(codigo="E-1", nombre="Editado", ieps_tasa="8"), **FETCH
        )
        self.assertEqual(r.json(), {"ok": True, "mensaje": "Cambios guardados."})
        p.refresh_from_db()
        self.assertEqual((p.nombre, p.ieps_tasa), ("Editado", D("0.08")))
        r = self.client.post(url("producto_editar", p.pk), datos_producto(codigo="E-1", nombre=""), **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("nombre", r.json()["errores"])

    def test_codigo_repetido(self):
        producto("abc", "1")
        r = self.client.post(url("producto_nuevo"), datos_producto(codigo="ABC"))
        self.assertContains(r, "Ya hay un producto con el código", status_code=422)


class CategoriasTests(Base):
    def setUp(self):
        self.client.force_login(self.captura)

    def test_arbol_y_alta(self):
        r = self.client.get(url("categorias"))
        self.assertContains(r, "--nivel: 1")
        r = self.client.post(
            url("categorias"), {"nombre": "Sellos", "padre": self.papeleria.pk, "orden": 0, "activo": "on"}
        )
        self.assertRedirects(r, url("categorias"))
        self.assertEqual(Categoria.objects.get(nombre="Sellos").padre, self.papeleria)

    def test_no_puede_quedar_dentro_de_su_hija(self):
        r = self.client.post(
            url("categoria_editar", self.papeleria.pk), {"nombre": "Papelería", "padre": self.tarjetas.pk, "orden": 1}
        )
        self.assertEqual(r.status_code, 422)
        self.papeleria.refresh_from_db()
        self.assertIsNone(self.papeleria.padre)

    def test_consulta_no_crea(self):
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.post(url("categorias"), {"nombre": "X", "orden": 0}).status_code, 403)


class ListasTests(Base):
    def setUp(self):
        self.client.force_login(self.captura)
        self.a = producto("A-1", "100", nombre="Artículo A")
        self.b = producto("B-1", "50", nombre="Artículo B")
        self.mayoreo = self.lista("Mayoreo")
        self.ra = renglon(self.mayoreo, self.a, precio="90")
        self.rb = renglon(self.mayoreo, self.b, descuento="10")

    def test_listado_y_alta(self):
        self.lista("Vieja", hasta=AYER)
        r = self.client.get(url("listas"))
        self.assertContains(r, "Vencida")
        r = self.client.post(
            url("lista_nueva"), {"nombre": "Distribuidores", "moneda": "MXN", "activa": "on", "por_defecto": "on"}
        )
        nueva = ListaPrecios.objects.get(nombre="Distribuidores")
        self.assertRedirects(r, url("lista", nueva.pk))
        self.assertTrue(nueva.por_defecto)

    def test_detalle_con_tabla_editable(self):
        r = self.client.get(url("lista", self.mayoreo.pk))
        self.assertContains(r, f'name="{self.ra.pk}-precio"')
        self.assertContains(r, "$45.00")  # 50 con 10 % de descuento

    def test_guardar_tabla(self):
        datos = {
            "renglon": [self.ra.pk, self.rb.pk], f"{self.ra.pk}-precio": "85", f"{self.ra.pk}-cantidad_minima": "1",
            f"{self.rb.pk}-descuento": "10", f"{self.rb.pk}-cantidad_minima": "1", f"{self.rb.pk}-quitar": "on",
        }  # fmt: skip
        r = self.client.post(url("lista_tabla", self.mayoreo.pk), datos)
        self.assertRedirects(r, url("lista", self.mayoreo.pk))
        self.ra.refresh_from_db()
        self.assertEqual(self.ra.precio, D("85"))
        self.assertFalse(PrecioEnLista.objects.filter(pk=self.rb.pk).exists())

    def test_tabla_con_error_no_guarda_nada(self):
        datos = {
            "renglon": [self.ra.pk, self.rb.pk], f"{self.ra.pk}-precio": "85",
            f"{self.rb.pk}-precio": "1", f"{self.rb.pk}-descuento": "5",
        }  # fmt: skip
        r = self.client.post(url("lista_tabla", self.mayoreo.pk), datos)
        self.assertContains(r, "uno de los dos", status_code=422)
        self.ra.refresh_from_db()
        self.assertEqual(self.ra.precio, D("90"))
        r = self.client.post(url("lista_tabla", self.mayoreo.pk), datos, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("B-1", r.json()["error"])

    def test_agregar_por_codigo(self):
        c = producto("C-1", "10")
        r = self.client.post(
            url("lista_agregar", self.mayoreo.pk),
            {"nuevo-codigo": "c-1", "nuevo-precio": "9", "nuevo-cantidad_minima": "12"},
        )
        self.assertRedirects(r, url("lista", self.mayoreo.pk))
        self.assertEqual(PrecioEnLista.objects.get(producto=c).cantidad_minima, D("12"))
        r = self.client.post(
            url("lista_agregar", self.mayoreo.pk), {"nuevo-codigo": "ZZZ", "nuevo-precio": "9"}, **FETCH
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("nuevo-codigo", r.json()["errores"])

    def test_copiar(self):
        r = self.client.post(url("lista_copiar", self.mayoreo.pk), {"copiar-nombre": "Mayoreo 2027"})
        copia = ListaPrecios.objects.get(nombre="Mayoreo 2027")
        self.assertRedirects(r, url("lista", copia.pk))
        self.assertEqual(copia.precios.count(), 2)

    def test_historial_de_la_lista_muestra_los_renglones(self):
        from djangom.catalogo import servicios

        servicios.poner_precio(self.mayoreo, self.a, self.captura, precio="70", cantidad_minima="10")
        self.assertContains(self.client.get(url("lista", self.mayoreo.pk)), "Mayoreo · A-1, desde 10")


class AjusteVistaTests(Base):
    def setUp(self):
        self.client.force_login(self.jefe)
        self.p = producto("PAP-1", "100", categoria=self.papeleria)

    def datos(self, **extra):
        return {"categoria": self.papeleria.pk, "porcentaje": "5", "redondeo": "pesos", "subcategorias": "on", **extra}

    def test_previa_luego_aplicar(self):
        r = self.client.post(url("ajuste"), self.datos(accion="previa"))
        self.assertContains(r, "Vista previa")
        self.assertContains(r, "$105.00")
        self.p.refresh_from_db()
        self.assertEqual(self.p.precio, D("100"))
        r = self.client.post(url("ajuste"), self.datos(accion="aplicar", firma=r.context["firma"]))
        self.assertRedirects(r, url("productos"), fetch_redirect_response=False)
        self.p.refresh_from_db()
        self.assertEqual(self.p.precio, D("105"))

    def test_firma_vieja_vuelve_a_la_previa(self):
        r = self.client.post(url("ajuste"), self.datos(accion="previa"))
        Producto.objects.filter(pk=self.p.pk).update(precio=D("200"))
        r = self.client.post(url("ajuste"), self.datos(accion="aplicar", firma=r.context["firma"]))
        self.assertContains(r, "cambiaron", status_code=409)
        self.assertContains(r, "$210.00", status_code=409)
        self.assertFalse(Registro.objects.filter(origen="ajuste_masivo").exists())

    def test_porcentaje_cero(self):
        r = self.client.post(url("ajuste"), self.datos(porcentaje="0"))
        self.assertContains(r, "no cambia nada", status_code=422)


class BuscarJsonTests(Base):
    def setUp(self):
        self.client.force_login(self.consulta)
        self.cafe = producto("CAF-1", "120", nombre="Café de grano", unidad="KGM", ieps_tasa=D("0.08"))
        self.caf10 = producto("CAF-10", "10", nombre="Cafetera")
        self.sello = producto("SEL-1", "0", nombre="Sello de café")
        producto("OLD-1", "5", nombre="Café viejo", activo=False)

    def buscar(self, **params):
        r = self.client.get(url("buscar"), params)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_vacio_sin_q(self):
        self.assertEqual(self.buscar(q=" ")["resultados"], [])

    def test_sin_acentos_solo_activos_y_codigo_exacto_primero(self):
        codigos = [x["codigo"] for x in self.buscar(q="cafe")["resultados"]]
        self.assertEqual(codigos, ["CAF-1", "CAF-10", "SEL-1"])
        self.assertEqual([x["codigo"] for x in self.buscar(q="caf-10")["resultados"]][0], "CAF-10")

    def test_campos_y_montos_como_texto(self):
        cafe = self.buscar(q="CAF-1")["resultados"][0]
        self.assertEqual(cafe["id"], self.cafe.pk)
        self.assertEqual((cafe["precio"], cafe["moneda"], cafe["origen"]), ("120.0000", "MXN", "base"))
        self.assertEqual((cafe["unidad"], cafe["unidad_texto"]), ("KGM", "Kilogramo"))
        self.assertEqual(cafe["impuestos"], {
            "objeto_impuesto": "02", "iva": "16", "ieps_tasa": "0.080000", "retiene_iva": None, "retiene_isr": None,
        })  # fmt: skip

    def test_sin_precio_no_propone_cero(self):
        sello = self.buscar(q="sello")["resultados"][0]
        self.assertEqual((sello["precio"], sello["sin_precio"]), (None, True))

    def test_precio_segun_lista_y_cantidad(self):
        mayoreo = self.lista("Mayoreo")
        renglon(mayoreo, self.cafe, descuento="10", desde="5")
        uno = self.buscar(q="CAF-1", lista=mayoreo.pk)["resultados"][0]
        cinco = self.buscar(q="CAF-1", lista=mayoreo.pk, cantidad="5")["resultados"][0]
        self.assertEqual((uno["precio"], cinco["precio"], cinco["lista"]), ("120.0000", "108.0000", mayoreo.pk))
        raro = self.buscar(q="CAF-1", lista="abc", cantidad="-3")["resultados"][0]  # se ignora lo que no sirve
        self.assertEqual(raro["precio"], "120.0000")

    def test_limite(self):
        for i in range(25):
            producto(f"Z-{i:02}", "1", nombre="Zeta")
        respuesta = self.buscar(q="zeta")
        self.assertEqual((len(respuesta["resultados"]), respuesta["mas"]), (20, True))


class ImportarVistaTests(Base):
    def test_subir_revisar_y_confirmar(self):
        self.client.force_login(self.captura)
        archivo = libro([["V-1", "Desde la vista", 25]], ["Código", "Nombre", "Precio"])
        r = self.client.post(
            url("importar"), {"archivo": SimpleUploadedFile("catalogo.xlsx", archivo, content_type=XLSX)}
        )
        self.assertEqual(r.status_code, 200)
        token = r.context["token"]
        r = self.client.post(url("importar"), {"accion": "confirmar", "token": token})
        self.assertRedirects(r, url("productos"), fetch_redirect_response=False)
        p = Producto.objects.get(codigo="V-1")
        self.assertEqual(p.precio, D("25"))
        self.assertEqual(historial(p).get().usuario, self.captura)

    def test_columnas_esperadas_en_la_pagina(self):
        self.client.force_login(self.captura)
        r = self.client.get(url("importar"))
        self.assertContains(r, "Clave de unidad SAT")
        self.assertContains(r, "IEPS %")


class JsonSerializableTests(Base):
    def test_la_respuesta_es_json_valido_con_acentos(self):
        self.client.force_login(self.consulta)
        producto("Ñ-1", "1", nombre="Ñandú")
        r = self.client.get(url("buscar"), {"q": "nandu"})
        self.assertEqual(json.loads(r.content)["resultados"][0]["nombre"], "Ñandú")


class BusquedaNormalizadaTests(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: el listado, el autocompletar y la tabla de una lista de precios recalculaban código y
    nombre sin acentos en cada fila. Ahora buscan en Producto.busqueda (columna generada)."""

    CONSULTAS = ["acido", "ÁCIDO", "ta-01", "TA-01 tornillo", "acido ta-01", "nada", "tornillo ruedas"]

    def setUp(self):
        self.acido = producto("TA-01", nombre="Tornillo ácido")
        self.rueda = producto("RU-9", nombre="Rueda Tornillo")

    def test_mismos_resultados_que_por_campos_sueltos(self):
        from djangom.catalogo.vistas import CAMPOS_BUSQUEDA, busqueda

        qs = Producto.objects.all()
        self.assertMismosResultados(qs, ["codigo", "nombre"], CAMPOS_BUSQUEDA, self.CONSULTAS)
        resultados, _ = busqueda("tornillo TA-01", None, D("1"))
        self.assertEqual([r["codigo"] for r in resultados], ["TA-01"])
        self.assertSinCalculoPorFila(buscar(qs, "acido ta", CAMPOS_BUSQUEDA))

    def test_renglones_de_una_lista(self):
        from djangom.catalogo.vistas_listas import renglones_de

        lista = self.lista()
        renglon(lista, self.acido, precio="10")
        renglon(lista, self.rueda, precio="10")
        self.assertEqual([r.producto for r in renglones_de(lista, "ÁCIDO tornillo")], [self.acido])
        self.assertEqual(len(renglones_de(lista, "tornillo")), 2)
        self.assertSinCalculoPorFila(renglones_de(lista, "acido"))
