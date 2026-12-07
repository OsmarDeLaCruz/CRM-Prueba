"""djangom.catalogo por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en productos, categorías, listas de precios y el ajuste masivo lo hace
un agente por `acciones.ejecutar`, con el mismo permiso (CATALOGO_MODULO), las mismas reglas de los formularios
(un servicio sin existencias, precio fijo o descuento, nombre de copia único, firma de la vista previa) y los mismos
filtros del listado y de la búsqueda. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.catalogo import acciones as acciones_catalogo
from djangom.catalogo import servicios, vistas, vistas_listas
from djangom.catalogo.models import ListaPrecios, PrecioEnLista, Producto
from tests.catalogo_base import Base, D, producto, renglon
from tests.paginas import recorrer

CONTRATO = {
    "catalogo.aplicar_ajuste": ("escribe", "catalogo.administrar"),
    "catalogo.archivar_producto": ("destructiva", "catalogo.editar"),
    "catalogo.buscar": ("lee", "catalogo.ver"),
    "catalogo.cambiar_precio": ("escribe", "catalogo.editar"),
    "catalogo.categorias": ("lee", "catalogo.ver"),
    "catalogo.copiar_lista": ("configuracion", "catalogo.editar"),
    "catalogo.crear_categoria": ("configuracion", "catalogo.editar"),
    "catalogo.crear_lista": ("configuracion", "catalogo.editar"),
    "catalogo.crear_producto": ("escribe", "catalogo.editar"),
    "catalogo.editar_categoria": ("configuracion", "catalogo.editar"),
    "catalogo.editar_lista": ("configuracion", "catalogo.editar"),
    "catalogo.editar_producto": ("escribe", "catalogo.editar"),
    "catalogo.guardar_tabla": ("destructiva", "catalogo.editar"),
    "catalogo.historial_lista": ("lee", "catalogo.ver"),
    "catalogo.historial_producto": ("lee", "catalogo.ver"),
    "catalogo.lista": ("lee", "catalogo.ver"),
    "catalogo.listas": ("lee", "catalogo.ver"),
    "catalogo.poner_precio": ("configuracion", "catalogo.editar"),
    "catalogo.previa_ajuste": ("lee", "catalogo.administrar"),
    "catalogo.producto": ("lee", "catalogo.ver"),
    "catalogo.productos": ("lee", "catalogo.ver"),
    "catalogo.quitar_precio": ("destructiva", "catalogo.editar"),
    "catalogo.reactivar_producto": ("escribe", "catalogo.editar"),
}


def url(nombre, *args):
    return reverse(f"djangom_catalogo:{nombre}", args=args)


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_catalogo.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_listas):
            with self.subTest(vistas=modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("catalogo.")}
        self.assertEqual(propias, CONTRATO)


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos=None, **opciones):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp", **opciones)

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def test_crear_y_editar_producto(self):
        datos = {"codigo": "S-1", "nombre": "Instalación", "tipo": "servicio", "precio": "350.50",
                 "categoria": self.servicios_cat.pk}  # fmt: skip
        hecho = self.correr("catalogo.crear_producto", self.captura, datos)
        p = hecho.valor
        self.assertEqual((p.inventariable, p.precio, p.categoria), (False, D("350.50"), self.servicios_cat))
        self.assertEqual(self.bitacora(hecho, "catalogo.producto_creado").object_id, str(p.pk))
        hecho = self.correr("catalogo.editar_producto", self.captura, {"id": p.pk, "nombre": "Instalación en sitio"})
        p.refresh_from_db()
        self.assertEqual((p.nombre, p.precio, p.categoria), ("Instalación en sitio", D("350.50"), self.servicios_cat))
        self.bitacora(hecho, "catalogo.producto_editado")
        hecho = self.correr("catalogo.editar_producto", self.captura, {"id": p.pk, "categoria": None})
        self.assertIsNone(hecho.valor.categoria)

    def test_reglas_de_producto(self):
        self.crear(codigo="A-1")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya hay un producto con el código «A-1»"):
            self.correr("catalogo.crear_producto", self.captura, {"codigo": "a-1", "nombre": "Otro"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esa categoría no existe"):
            self.correr("catalogo.crear_producto", self.captura, {"codigo": "B-1", "nombre": "B", "categoria": 99999})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("catalogo.crear_producto", self.captura, {"codigo": "B-1", "nombre": "B", "activo": False})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("catalogo.crear_producto", self.consulta, {"codigo": "B-1", "nombre": "B"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("catalogo.editar_producto", self.captura, {"id": 99999, "nombre": "X"})
        self.assertEqual(Producto.objects.count(), 1)

    def test_cambiar_precio_archivar_y_reactivar(self):
        p = self.crear(precio=D("100"))
        hecho = self.correr("catalogo.cambiar_precio", self.captura, {"id": p.pk, "precio": "120", "nota": "Proveedor"})
        self.assertEqual(hecho.valor.precio, D("120"))
        self.bitacora(hecho, "catalogo.precio_cambiado")
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("catalogo.cambiar_precio", self.captura, {"id": p.pk, "precio": "-1"})
        self.assertEqual(caso.exception.errores[0]["campo"], "precio")
        hecho = self.correr("catalogo.archivar_producto", self.captura, {"id": p.pk})
        self.assertFalse(Producto.objects.get(pk=p.pk).activo)
        self.bitacora(hecho, "catalogo.producto_archivado")
        hecho = self.correr("catalogo.reactivar_producto", self.captura, {"id": p.pk})
        self.assertTrue(Producto.objects.get(pk=p.pk).activo)
        self.bitacora(hecho, "catalogo.producto_reactivado")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("catalogo.archivar_producto", self.consulta, {"id": p.pk})

    def test_categorias(self):
        hecho = self.correr("catalogo.crear_categoria", self.captura, {"nombre": "Sellos", "padre": self.papeleria.pk})
        sellos = hecho.valor
        self.assertEqual(sellos.ruta, "Papelería › Sellos")
        self.bitacora(hecho, "catalogo.categoria_creada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "se haría un círculo"):
            self.correr("catalogo.editar_categoria", self.captura, {"id": self.papeleria.pk, "padre": sellos.pk})
        hecho = self.correr("catalogo.editar_categoria", self.captura, {"id": sellos.pk, "padre": None})
        self.assertEqual((hecho.valor.padre, hecho.valor.nombre), (None, "Sellos"))
        self.bitacora(hecho, "catalogo.categoria_editada")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("catalogo.crear_categoria", self.consulta, {"nombre": "Otra"})

    def test_listas_y_renglones(self):
        general = self.lista("General", por_defecto=True)
        hecho = self.correr("catalogo.crear_lista", self.captura, {"nombre": "Mayoreo", "por_defecto": True})
        mayoreo = hecho.valor
        general.refresh_from_db()
        self.assertEqual((mayoreo.por_defecto, general.por_defecto), (True, False))
        self.bitacora(hecho, "catalogo.lista_creada")
        hecho = self.correr("catalogo.editar_lista", self.captura, {"id": mayoreo.pk, "notas": "Desde 10 piezas"})
        self.assertEqual((hecho.valor.notas, hecho.valor.por_defecto), ("Desde 10 piezas", True))
        p = producto("A-1", "100")
        hecho = self.correr(
            "catalogo.poner_precio", self.captura, {"id": mayoreo.pk, "codigo": "a-1", "descuento": "10"}
        )
        r = hecho.valor
        self.assertEqual((r.producto, r.descuento, r.cantidad_minima), (p, D("10"), D("1")))
        self.bitacora(hecho, "catalogo.precio_puesto")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "uno de los dos"):
            self.correr("catalogo.poner_precio", self.captura, {"id": mayoreo.pk, "codigo": "A-1", "precio": "1",
                                                               "descuento": "5"})  # fmt: skip
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No hay un producto con el código «Z-9»"):
            self.correr("catalogo.poner_precio", self.captura, {"id": mayoreo.pk, "codigo": "Z-9", "precio": "1"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya hay una lista con ese nombre"):
            self.correr("catalogo.copiar_lista", self.captura, {"id": mayoreo.pk, "nombre": "general"})
        hecho = self.correr("catalogo.copiar_lista", self.captura, {"id": mayoreo.pk, "nombre": "Mayoreo 2027"})
        self.assertEqual((hecho.valor.precios.count(), hecho.valor.por_defecto), (1, False))
        self.bitacora(hecho, "catalogo.lista_copiada")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("catalogo.crear_lista", self.consulta, {"nombre": "Otra"})

    def test_guardar_tabla_todo_o_nada_y_quitar(self):
        mayoreo = self.lista()
        a, b = renglon(mayoreo, producto("A-1"), precio="90"), renglon(mayoreo, producto("B-1"), descuento="5")
        filas = [{"renglon": a.pk, "precio": "80"}, {"renglon": b.pk, "precio": "1", "descuento": "5"}]
        with self.assertRaises(acciones.ReglaDeNegocio) as caso:
            self.correr("catalogo.guardar_tabla", self.captura, {"id": mayoreo.pk, "filas": filas})
        self.assertEqual(caso.exception.errores[0]["campo"], str(b.pk))
        self.assertEqual(PrecioEnLista.objects.get(pk=a.pk).precio, D("90"))
        filas = [{"renglon": a.pk, "precio": "80"}, {"renglon": b.pk, "quitar": True}]
        hecho = self.correr("catalogo.guardar_tabla", self.captura, {"id": mayoreo.pk, "filas": filas})
        self.assertEqual(hecho.salida, {"cambiados": 1, "quitados": 1})
        self.assertEqual(list(mayoreo.precios.values_list("precio", flat=True)), [D("80")])
        self.bitacora(hecho, "catalogo.tabla_guardada")
        hecho = self.correr("catalogo.quitar_precio", self.captura, {"id": a.pk})
        self.assertFalse(mayoreo.precios.exists())
        self.assertEqual(self.bitacora(hecho, "catalogo.precio_quitado").object_id, str(a.pk))
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("catalogo.quitar_precio", self.captura, {"id": a.pk})

    def test_ajuste_con_vista_previa_y_firma(self):
        p = producto("PAP-1", "100", categoria=self.tarjetas)
        producto("SRV-1", "50", categoria=self.servicios_cat)
        datos = {"categoria": self.papeleria.pk, "porcentaje": "5", "redondeo": "pesos"}
        previa = self.correr("catalogo.previa_ajuste", self.jefe, datos).salida
        self.assertEqual(
            [(a["codigo"], a["antes"], a["despues"]) for a in previa["ajustes"]], [("PAP-1", "100.0000", "105")]
        )
        simulada = self.correr("catalogo.aplicar_ajuste", self.jefe, datos, simular=True)
        self.assertEqual((simulada.simulada, simulada.salida["cambiados"]), (True, 1))
        self.assertEqual(Producto.objects.get(pk=p.pk).precio, D("100"))
        Producto.objects.filter(pk=p.pk).update(precio=D("200"))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "cambiaron"):
            self.correr("catalogo.aplicar_ajuste", self.jefe, {**datos, "firma": previa["firma"]})
        self.assertEqual(Ejecucion.objects.order_by("-pk").first().resultado, Resultado.RECHAZADA)
        previa = self.correr("catalogo.previa_ajuste", self.jefe, datos).salida
        hecho = self.correr("catalogo.aplicar_ajuste", self.jefe, {**datos, "firma": previa["firma"]})
        self.assertEqual(Producto.objects.get(pk=p.pk).precio, D("210"))
        self.bitacora(hecho, "catalogo.ajuste_aplicado")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no cambia nada"):
            self.correr("catalogo.previa_ajuste", self.jefe, {**datos, "porcentaje": "0"})
        for nombre in ("catalogo.previa_ajuste", "catalogo.aplicar_ajuste"):
            with self.subTest(nombre=nombre), self.assertRaises(acciones.SinPermiso):
                self.correr(nombre, self.captura, datos)

    def test_la_pantalla_pasa_por_el_ejecutor(self):
        p = self.crear()
        self.client.force_login(self.captura)
        self.client.post(url("producto_precio", p.pk), {"precio": "12", "nota": ""})
        ejecucion = Ejecucion.objects.get(accion="catalogo.cambiar_precio")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.captura, Resultado.OK))


class LecturaTests(Base):
    def setUp(self):
        self.a = producto("A-1", "100", nombre="Tarjeta mate", categoria=self.tarjetas)
        self.b = producto("B-1", "0", nombre="Sello", categoria=self.papeleria)
        self.c = producto("C-1", "50", nombre="Diseño", tipo="servicio", inventariable=False,
                          categoria=self.servicios_cat)  # fmt: skip
        self.d = producto("D-1", "10", nombre="Tarjeta vieja", activo=False, categoria=self.tarjetas)
        self.mayoreo = self.lista()
        renglon(self.mayoreo, self.a, precio="80", desde="10")
        renglon(self.mayoreo, self.c, descuento="10")

    def por_vista(self, params):
        self.client.force_login(self.consulta)
        return [p.codigo for p in self.client.get(url("productos"), params).context["pagina"]]

    def test_productos_da_lo_mismo_que_la_vista(self):
        casos = [
            ({}, {}),
            ({"estado": "todos"}, {"estado": "todos"}),
            ({"estado": "archivados"}, {"estado": "archivados"}),
            ({"categoria": self.papeleria.pk}, {"categoria": self.papeleria.pk}),
            ({"tipo": "servicio"}, {"tipo": "servicio"}),
            ({"q": "tarjeta", "estado": "todos"}, {"q": "tarjeta", "estado": "todos"}),
        ]
        for params, datos in casos:
            with self.subTest(params=params):
                salida = acciones.ejecutar("catalogo.productos", self.consulta, datos, via="mcp").salida
                self.assertEqual([p["codigo"] for p in salida["productos"]], self.por_vista(params))
        salida = acciones.ejecutar("catalogo.productos", self.consulta, {"limite": 1, "pagina": 2}).salida
        self.assertEqual(
            ([p["codigo"] for p in salida["productos"]], salida["total"], salida["ocultas"]), (["B-1"], 3, 1)
        )
        self.assertEqual(salida["productos"][0]["categoria"]["ruta"], "Papelería")
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("catalogo.productos", self.consulta, {"categoria": 99999})

    def test_buscar_da_lo_mismo_que_el_json(self):
        self.client.force_login(self.consulta)
        for datos in ({"q": "tarjeta"}, {"q": "c-1", "lista": self.mayoreo.pk}, {"q": "a-1", "lista": self.mayoreo.pk,
                                                                                    "cantidad": "10"}):  # fmt: skip
            with self.subTest(datos=datos):
                vista = self.client.get(url("buscar"), datos).json()
                salida = acciones.ejecutar("catalogo.buscar", self.consulta, datos, via="mcp").salida
                self.assertEqual(salida, vista)
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("catalogo.buscar", self.usuario("nadie"), {"q": "a"}, via="mcp")

    def test_categorias_y_listas(self):
        self.client.force_login(self.consulta)
        arbol = self.client.get(url("categorias")).context["arbol"]
        salida = acciones.ejecutar("catalogo.categorias", self.consulta, via="mcp").salida
        self.assertEqual([(c["id"], c["nivel"], c["productos"]) for c in salida["categorias"]],
                         [(c.pk, nivel, n) for c, nivel, n in arbol])  # fmt: skip
        salida = acciones.ejecutar("catalogo.listas", self.consulta, via="mcp").salida
        self.assertEqual(
            [(x["nombre"], x["precios"], x["estado"]) for x in salida["listas"]], [("Mayoreo", 2, "Vigente")]
        )

    def test_lista_y_producto_como_sus_pantallas(self):
        self.client.force_login(self.consulta)
        filas = self.client.get(url("lista", self.mayoreo.pk)).context["filas"]
        salida = acciones.ejecutar("catalogo.lista", self.consulta, {"id": self.mayoreo.pk}, via="mcp").salida
        self.assertEqual(
            [(r["id"], r["resultado"]) for r in salida["renglones"]], [(f.pk, str(f.resultado)) for f in filas]
        )
        solo = acciones.ejecutar("catalogo.lista", self.consulta, {"id": self.mayoreo.pk, "q": "diseño"}).salida
        self.assertEqual([r["producto"]["codigo"] for r in solo["renglones"]], ["C-1"])
        salida = acciones.ejecutar("catalogo.producto", self.consulta, {"id": self.c.pk}, via="mcp").salida
        self.assertEqual((salida["tipo"], salida["renglones"][0]["resultado"]), ("servicio", "45.0000"))
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("catalogo.lista", self.consulta, {"id": 99999})

    def test_paginas(self):
        recorrer(self, "catalogo.productos", self.consulta, {}, "productos")
        recorrer(self, "catalogo.categorias", self.consulta, {}, "categorias")
        self.lista("Menudeo")
        recorrer(self, "catalogo.listas", self.consulta, {}, "listas")
        recorrer(self, "catalogo.lista", self.consulta, {"id": self.mayoreo.pk}, "renglones")
        servicios.cambiar_precio(self.a, "110", self.captura)
        servicios.cambiar_precio(self.a, "120", self.captura)
        recorrer(self, "catalogo.historial_producto", self.consulta, {"id": self.a.pk}, "registros")
        servicios.poner_precio(self.mayoreo, self.a, self.captura, precio="70", cantidad_minima="20")
        servicios.poner_precio(self.mayoreo, self.a, self.captura, precio="60", cantidad_minima="30")
        recorrer(self, "catalogo.historial_lista", self.consulta, {"id": self.mayoreo.pk}, "registros")

    def test_historiales(self):
        servicios.cambiar_precio(self.a, "110", self.captura, nota="Proveedor")
        servicios.poner_precio(self.mayoreo, self.a, self.captura, precio="70", cantidad_minima="20")
        salida = acciones.ejecutar("catalogo.historial_producto", self.consulta, {"id": self.a.pk}, via="mcp").salida
        self.assertEqual([r["evento"] for r in salida["registros"]], ["creado", "campo"])
        self.assertEqual(salida["registros"][1]["nota"], "Proveedor")
        lista = ListaPrecios.objects.get(pk=self.mayoreo.pk)
        salida = acciones.ejecutar("catalogo.historial_lista", self.consulta, {"id": lista.pk, "limite": 1}).salida
        self.assertEqual((salida["total"], salida["ocultas"]), (1, 0))
