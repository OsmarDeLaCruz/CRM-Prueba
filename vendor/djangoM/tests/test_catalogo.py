"""djangom.catalogo: modelos, `precio_de` con casos dorados, servicios con su bitácora e importación desde Excel.

En incubación: sin origen en producción. Reglas tomadas de Creativo: precio unitario a 4 decimales (H151, el precio
por pieza de un millar), precio en cero = «sin precio de catálogo» (H18: no se propone $0 ni se ajusta en masa) y el
precio y el costo que se congelan en la partida al vender (PartidaPedido), por eso el catálogo puede cambiar sin tocar
lo vendido. Las pantallas y el JSON de búsqueda se prueban en tests/test_catalogo_vistas.py.
"""

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from djangom.auditoria import Evento, Registro, historial
from djangom.catalogo import precio_con_origen, precio_de, precios_para, servicios
from djangom.catalogo.importacion import ImportarProductos
from djangom.catalogo.models import ListaPrecios, PrecioEnLista, Producto
from djangom.formato import porcentaje as filtro_porcentaje
from djangom.formato import precio as filtro_precio
from djangom.permisos import registro
from tests.catalogo_base import AYER, HOY, MANANA, Base, D, libro, producto, renglon

# --- Modelo -----------------------------------------------------------------------------------------------------


class ProductoTests(Base):
    def test_valores_por_defecto_del_sat(self):
        p = self.crear()
        self.assertEqual(
            (p.unidad, p.clave_prod_serv, p.objeto_impuesto, p.iva, p.moneda), ("H87", "01010101", "02", "16", "MXN")
        )
        self.assertTrue(p.sin_precio)
        self.assertEqual(p.unidad_legible, "Pieza")

    def test_clave_sat_invalida(self):
        for campo, valor in (
            ("clave_prod_serv", "123"),
            ("clave_prod_serv", "1234567a"),
            ("unidad", "H8!"),
            ("unidad", "X"),
        ):
            with self.subTest(campo=campo, valor=valor), self.assertRaises(ValidationError) as error:
                self.crear(codigo=f"C-{valor}", **{campo: valor})
            self.assertIn(campo, error.exception.message_dict)
        self.assertFalse(Producto.objects.exists())

    def test_codigo_unico_sin_importar_mayusculas(self):
        self.crear(codigo="abc-1")
        with self.assertRaises(ValidationError) as error:
            self.crear(codigo=" ABC-1 ")
        self.assertEqual(error.exception.message_dict["codigo"], ["Ya hay un producto con el código «abc-1»."])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Producto.objects.create(codigo="ABC-1", nombre="Directo")  # la base también lo impide

    def test_un_servicio_no_es_inventariable(self):
        with self.assertRaises(ValidationError) as error:
            self.crear(tipo="servicio", inventariable=True)
        self.assertIn("inventariable", error.exception.message_dict)
        self.assertFalse(self.crear(tipo="servicio", inventariable=False).inventariable)

    def test_tasas_como_fraccion(self):
        with self.assertRaises(ValidationError) as error:
            self.crear(ieps_tasa=D("8"))
        self.assertIn("ieps_tasa", error.exception.message_dict)

    def test_config_impuestos_con_los_nombres_de_djangom_impuestos(self):
        p = self.crear(
            iva="8", ieps_tasa=D("0.08"), retiene_iva=D("0.106667"), retiene_isr=D("0.0125"), objeto_impuesto="02"
        )
        p.refresh_from_db()
        self.assertEqual(p.config_impuestos(), {
            "objeto_impuesto": "02", "iva": "8", "ieps_tasa": D("0.080000"), "retiene_iva": D("0.106667"),
            "retiene_isr": D("0.012500"),
        })  # fmt: skip
        self.assertEqual(self.crear(codigo="B-1").config_impuestos()["ieps_tasa"], None)

    def test_djangom_impuestos_calcula_la_partida_del_producto(self):
        """config_impuestos() es el `fiscal` que acepta djangom.impuestos.Partida, leído de la base (Decimal a 6)."""
        from djangom.impuestos import Partida, calcular

        p = self.crear(
            tipo="servicio", inventariable=False, precio=D("10000"), retiene_iva=D("0.106667"), retiene_isr=D("0.10")
        )
        p.refresh_from_db()
        documento = calcular([Partida(D("1"), precio_de(p), p.config_impuestos())])
        self.assertEqual(documento.total, D("9533.33"))

    def test_categoria_sin_circulos(self):
        self.papeleria.padre = self.tarjetas
        with self.assertRaises(ValidationError):
            self.papeleria.full_clean()
        self.assertEqual(str(self.tarjetas), "Papelería › Tarjetas")

    def test_descuento_solo_en_la_moneda_del_producto(self):
        dolares = self.lista("Dólares", moneda="USD")
        p = producto()
        r = PrecioEnLista(lista=dolares, producto=p, descuento=D("10"))
        with self.assertRaises(ValidationError) as error:
            r.full_clean()
        self.assertIn("descuento", error.exception.message_dict)
        PrecioEnLista(lista=dolares, producto=p, precio=D("5.50")).full_clean()  # fijo sí

    def test_fijo_o_descuento_uno_de_los_dos(self):
        p, lista = producto(), self.lista()
        for precio, descuento in ((None, None), (D("1"), D("1"))):
            with (
                self.subTest(precio=precio, descuento=descuento),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                PrecioEnLista.objects.create(lista=lista, producto=p, precio=precio, descuento=descuento)

    def test_una_sola_lista_por_defecto(self):
        self.lista("A", por_defecto=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.lista("B", por_defecto=True)

    def test_admin_registrado(self):
        for modelo in (Producto, ListaPrecios):
            self.assertIn(modelo, admin.site._registry)

    def test_registra_su_modulo_de_permisos_al_arrancar(self):
        self.assertIn("catalogo", registro.modulos)

    def test_filtros_de_plantilla(self):
        self.assertEqual(filtro_precio(D("1020")), "$1,020.00")
        self.assertEqual(filtro_precio(D("0.9358")), "$0.9358")  # Creativo H151
        self.assertEqual(filtro_precio(D("12.5000"), "USD"), "$12.50 USD")
        self.assertEqual(filtro_precio(D("-3.5")), "-$3.50")
        self.assertEqual(filtro_precio(None), "—")
        self.assertEqual(filtro_porcentaje(D("0.106667"), 4), "10.6667 %")
        self.assertEqual(filtro_porcentaje(D("0.160000"), 4), "16 %")


# --- precio_de: casos dorados ----------------------------------------------------------------------------------


class PrecioDeTests(Base):
    def setUp(self):
        self.p = producto(precio="100")
        self.mayoreo = self.lista("Mayoreo")

    def test_sin_listas_el_precio_base(self):
        self.assertEqual(precio_de(self.p), D("100"))
        self.assertEqual(precio_con_origen(self.p).origen, "base")

    def test_la_lista_por_defecto_cuando_no_se_pide_otra(self):
        publico = self.lista("Público", por_defecto=True)
        renglon(publico, self.p, precio="95")
        self.assertEqual(precio_de(self.p), D("95"))
        self.assertEqual(precio_de(self.p, self.mayoreo), D("100"))  # la pedida vigente manda aunque no lo traiga

    def test_descuento_por_cantidad_minima(self):
        renglon(self.mayoreo, self.p, descuento="10")
        renglon(self.mayoreo, self.p, descuento="15", desde="10")
        casos = {"1": D("90.0000"), "9.5": D("90.0000"), "10": D("85.0000"), "500": D("85.0000")}
        for cantidad, esperado in casos.items():
            with self.subTest(cantidad=cantidad):
                self.assertEqual(precio_de(self.p, self.mayoreo, cantidad), esperado)

    def test_debajo_de_toda_cantidad_minima_no_aplica_la_lista(self):
        renglon(self.mayoreo, self.p, precio="70", desde="12")
        self.assertEqual(precio_de(self.p, self.mayoreo, 11), D("100"))
        self.assertEqual(precio_de(self.p, self.mayoreo, 12), D("70"))

    def test_gana_el_escalon_mas_alto_aunque_sea_descuento(self):
        renglon(self.mayoreo, self.p, precio="80", desde="50")
        renglon(self.mayoreo, self.p, descuento="30", desde="100")
        self.assertEqual(precio_de(self.p, self.mayoreo, 120), D("70.0000"))
        self.assertEqual(precio_de(self.p, self.mayoreo, 60), D("80"))
        self.assertEqual(precio_de(self.p, self.mayoreo, 10), D("100"))  # ninguno alcanza

    def test_fijo_desde_uno_no_anula_el_descuento_por_volumen(self):
        renglon(self.mayoreo, self.p, precio="95", desde="1")
        renglon(self.mayoreo, self.p, descuento="10", desde="100")
        self.assertEqual(precio_de(self.p, self.mayoreo, 100), D("90.0000"))
        self.assertEqual(precio_de(self.p, self.mayoreo, 50), D("95"))

    def test_a_igual_cantidad_minima_el_fijo_gana(self):
        """La base no deja dos renglones del mismo escalón; la regla de desempate se prueba sobre elegir_renglon."""
        from djangom.catalogo.precios import elegir_renglon

        fijo = PrecioEnLista(lista=self.mayoreo, producto=self.p, precio=D("99"), cantidad_minima=D("10"))
        descuento = PrecioEnLista(lista=self.mayoreo, producto=self.p, descuento=D("50"), cantidad_minima=D("10"))
        self.assertIs(elegir_renglon([descuento, fijo], D("10"), "MXN", "MXN"), fijo)

    def test_entre_fijos_la_cantidad_mas_alta_que_aplique(self):
        renglon(self.mayoreo, self.p, precio="80", desde="50")
        renglon(self.mayoreo, self.p, precio="70", desde="100")
        self.assertEqual(precio_de(self.p, self.mayoreo, 99), D("80"))
        self.assertEqual(precio_de(self.p, self.mayoreo, 100), D("70"))

    def test_lista_vencida_futura_o_inactiva_se_salta(self):
        publico = self.lista("Público", por_defecto=True)
        renglon(publico, self.p, precio="95")
        for nombre, datos in (
            ("Vencida", {"hasta": AYER}),
            ("Futura", {"desde": MANANA}),
            ("Inactiva", {"activa": False}),
        ):
            with self.subTest(nombre):
                otra = self.lista(nombre, **datos)
                renglon(otra, self.p, precio="50")
                self.assertEqual(precio_de(self.p, otra), D("95"))
        vencida = ListaPrecios.objects.get(nombre="Vencida")
        self.assertEqual(precio_de(self.p, vencida, fecha=AYER), D("50"))  # el día que sí estaba vigente

    def test_vigencia_incluye_los_dos_extremos(self):
        temporada = self.lista("Temporada", desde=HOY, hasta=HOY)
        renglon(temporada, self.p, precio="60")
        self.assertEqual(precio_de(self.p, temporada), D("60"))

    def test_vencida_y_sin_lista_por_defecto_el_base(self):
        vencida = self.lista("Vencida", hasta=AYER)
        renglon(vencida, self.p, precio="50")
        self.assertEqual(precio_de(self.p, vencida), D("100"))

    def test_moneda_de_la_lista(self):
        dolares = self.lista("Dólares", moneda="USD")
        renglon(dolares, self.p, precio="5.50")
        precio = precio_con_origen(self.p, dolares)
        self.assertEqual((precio.monto, precio.moneda, precio.origen), (D("5.50"), "USD", "fijo"))
        self.assertEqual(precio_con_origen(self.p).moneda, "MXN")

    def test_descuento_en_otra_moneda_se_ignora(self):
        """El modelo no deja guardarlo; esto cubre el producto que cambió de moneda después."""
        dolares = self.lista("Dólares", moneda="USD")
        renglon(dolares, self.p, descuento="10")
        precio = precio_con_origen(self.p, dolares)
        self.assertEqual((precio.monto, precio.moneda), (D("100"), "MXN"))

    def test_descuento_redondeado_a_cuatro_decimales(self):
        casos = [("0.9358", "10", D("0.8422")), ("33.33", "33.33", D("22.2211")), ("1020", "12.5", D("892.5000"))]
        for i, (base, descuento, esperado) in enumerate(casos):
            with self.subTest(base=base, descuento=descuento):
                p = producto(f"R-{i}", base)
                renglon(self.mayoreo, p, descuento=descuento)
                self.assertEqual(precio_de(p, self.mayoreo), esperado)

    def test_sin_precio_sigue_sin_precio(self):
        """Creativo H18: un descuento sobre cero da cero, y cero es «sin precio» (el documento lo pide)."""
        p = producto("S-1", "0")
        renglon(self.mayoreo, p, descuento="10")
        self.assertEqual(precio_de(p, self.mayoreo), D("0"))

    def test_precios_para_da_lo_mismo_con_menos_consultas(self):
        publico = self.lista("Público", por_defecto=True)
        productos = [self.p] + [producto(f"M-{i}", str(10 + i)) for i in range(5)]
        renglon(self.mayoreo, productos[1], descuento="10")
        renglon(publico, productos[2], precio="1")
        renglon(self.mayoreo, productos[3], precio="2", desde="5")
        with self.assertNumQueries(1):  # los renglones de la lista que aplica, no uno por producto
            juntos = precios_para(productos, self.mayoreo, 5)
        for p in productos:
            self.assertEqual(juntos[p.pk].monto, precio_de(p, self.mayoreo, 5))


# --- Servicios y bitácora --------------------------------------------------------------------------------------


class ServiciosTests(Base):
    def test_alta_con_registro(self):
        p = self.crear(precio=D("10"))
        r = historial(p).get()
        self.assertEqual((r.evento, r.usuario), (Evento.CREADO, self.captura))
        self.assertEqual(r.cambios["codigo"], [None, "A-1"])

    def test_cambiar_precio_con_antes_y_despues(self):
        p = self.crear(precio=D("100"))
        servicios.cambiar_precio(p, "120.50", self.captura, nota="Aumento del proveedor")
        r = historial(p).first()
        self.assertEqual(r.evento, Evento.CAMPO)
        self.assertEqual([D(v) for v in r.cambios["precio"]], [D("100"), D("120.50")])
        self.assertEqual(r.nota, "Aumento del proveedor")

    def test_guardar_sin_cambios_no_ensucia_la_bitacora(self):
        p = self.crear(precio=D("100"))
        servicios.actualizar_producto(p, {"precio": D("100.0000"), "nombre": "Artículo"}, self.captura)
        self.assertEqual(historial(p).count(), 1)

    def test_archivar_y_reactivar(self):
        p = self.crear()
        servicios.archivar_producto(p, self.captura)
        servicios.archivar_producto(p, self.captura)  # dos veces: un solo registro
        p.refresh_from_db()
        self.assertFalse(p.activo)
        self.assertEqual(historial(p).filter(evento=Evento.ARCHIVADO).count(), 1)
        servicios.reactivar_producto(p, self.captura)
        self.assertEqual(historial(p).first().evento, Evento.ESTADO)

    def test_un_campo_invalido_no_deja_nada(self):
        p = self.crear(precio=D("10"))
        with self.assertRaises(ValidationError):
            servicios.actualizar_producto(p, {"precio": D("20"), "clave_prod_serv": "x"}, self.captura)
        p.refresh_from_db()
        self.assertEqual(p.precio, D("10"))
        self.assertEqual(historial(p).count(), 1)

    def test_no_escribe_campos_fuera_de_la_lista(self):
        with self.assertRaises(ValueError):
            servicios.actualizar_producto(self.crear(), {"creado": None}, self.captura)

    def test_renglones_en_el_historial_del_producto_y_de_la_lista(self):
        p, lista = self.crear(precio=D("10")), self.lista()
        r = servicios.poner_precio(lista, p, self.captura, precio="9")
        servicios.poner_precio(lista, p, self.captura, precio="8.5")
        servicios.quitar_precio(r, self.captura)
        self.assertFalse(PrecioEnLista.objects.exists())
        eventos = [x.evento for x in servicios.historial_de_producto(p)]
        self.assertEqual(eventos, [Evento.BORRADO, Evento.CAMPO, Evento.CREADO, Evento.CREADO])
        self.assertEqual([x.evento for x in servicios.historial_de_lista(lista)][:3], eventos[:3])
        borrado = servicios.historial_de_producto(p).first()
        self.assertEqual([D(v) if v else v for v in borrado.cambios["precio"]], [D("8.5"), None])
        self.assertIn("Mayoreo · A-1", borrado.nota)

    def test_tabla_todo_o_nada(self):
        lista = self.lista()
        a, b = self.crear(codigo="A-1", precio=D("10")), self.crear(codigo="B-1", precio=D("10"))
        ra = servicios.poner_precio(lista, a, self.captura, precio="9")
        rb = servicios.poner_precio(lista, b, self.captura, descuento="5")
        filas = [
            {"renglon": ra.pk, "precio": D("8"), "descuento": None, "cantidad_minima": D("1")},
            {"renglon": rb.pk, "precio": None, "descuento": None, "cantidad_minima": D("1")},
        ]
        with self.assertRaises(ValidationError) as error:
            servicios.guardar_tabla(lista, filas, self.captura)
        self.assertIn(str(rb.pk), error.exception.message_dict)
        ra.refresh_from_db()
        self.assertEqual(ra.precio, D("9"))
        filas[1] = {"renglon": rb.pk, "quitar": True}
        self.assertEqual(servicios.guardar_tabla(lista, filas, self.captura), {"cambiados": 1, "quitados": 1})
        ra.refresh_from_db()
        self.assertEqual(ra.precio, D("8"))

    def test_tabla_no_repite_escalon(self):
        lista, p = self.lista(), self.crear(precio=D("10"))
        servicios.poner_precio(lista, p, self.captura, precio="9")
        r = servicios.poner_precio(lista, p, self.captura, precio="8", cantidad_minima="10")
        fila = {"renglon": r.pk, "precio": D("8"), "descuento": None, "cantidad_minima": D("1")}
        with self.assertRaises(ValidationError):
            servicios.guardar_tabla(lista, [fila], self.captura)

    def test_lista_por_defecto_pasa_de_una_a_otra(self):
        a = servicios.guardar_lista({"nombre": "A", "por_defecto": True}, self.captura)
        b = servicios.guardar_lista({"nombre": "B", "por_defecto": True}, self.captura)
        a.refresh_from_db()
        self.assertFalse(a.por_defecto)
        self.assertTrue(b.por_defecto)
        self.assertIn("Ahora la lista por defecto es «B»", historial(a).first().nota)

    def test_vigencia_al_reves(self):
        with self.assertRaises(ValidationError):
            servicios.guardar_lista({"nombre": "X", "desde": HOY, "hasta": AYER}, self.captura)

    def test_copiar_lista(self):
        origen = self.lista("Mayoreo 2026", moneda="MXN")
        p = self.crear(precio=D("10"))
        servicios.poner_precio(origen, p, self.captura, precio="9")
        servicios.poner_precio(origen, p, self.captura, descuento="20", cantidad_minima="100")
        copia = servicios.copiar_lista(origen, "  Mayoreo   2027 ", self.captura)
        self.assertEqual(copia.nombre, "Mayoreo 2027")
        self.assertFalse(copia.por_defecto)
        self.assertEqual(copia.precios.count(), 2)
        self.assertIn("Copia de «Mayoreo 2026» con 2 precios", historial(copia).get().nota)


# --- Ajuste masivo ---------------------------------------------------------------------------------------------


class AjusteMasivoTests(Base):
    def setUp(self):
        self.cuaderno = producto("PAP-1", "100.00", categoria=self.papeleria)
        self.tarjeta = producto("TAR-1", "33.33", categoria=self.tarjetas)
        self.sin_precio = producto("TAR-2", "0", categoria=self.tarjetas)
        self.archivado = producto("PAP-9", "50", categoria=self.papeleria, activo=False)
        self.otro = producto("SER-1", "200", categoria=self.servicios_cat)

    def precios(self):
        return dict(Producto.objects.values_list("codigo", "precio"))

    def test_casos_dorados_de_redondeo(self):
        casos = [
            ("5", "centavos", {"PAP-1": D("105.00"), "TAR-1": D("35.00")}),  # 34.9965 → 35.00
            ("5", "pesos", {"PAP-1": D("105"), "TAR-1": D("35")}),
            ("-3", "pesos", {"PAP-1": D("97"), "TAR-1": D("32")}),  # 32.3301 → 32
            ("2.5", "centavos", {"PAP-1": D("102.50"), "TAR-1": D("34.16")}),  # 34.16325 → 34.16
            ("1.5", "pesos", {"PAP-1": D("102"), "TAR-1": D("34")}),  # 101.5 → 102: medio hacia arriba
        ]
        for porcentaje, redondeo, esperado in casos:
            with self.subTest(porcentaje=porcentaje, redondeo=redondeo):
                previa = {
                    a.producto.codigo: a.despues for a in servicios.previa_ajuste(self.papeleria, porcentaje, redondeo)
                }
                self.assertEqual(previa, esperado)

    def test_aplica_solo_lo_que_toca_y_lo_audita(self):
        servicios.aplicar_ajuste(self.papeleria, "10", "centavos", self.jefe)
        precios = self.precios()
        self.assertEqual(precios["PAP-1"], D("110.00"))
        self.assertEqual(precios["TAR-1"], D("36.66"))  # 36.663
        self.assertEqual(precios["TAR-2"], D("0"))  # sin precio: no se toca (Creativo H18)
        self.assertEqual(precios["PAP-9"], D("50"))  # archivado
        self.assertEqual(precios["SER-1"], D("200"))  # otra categoría
        registros = Registro.objects.filter(origen="ajuste_masivo")
        self.assertEqual(registros.count(), 2)
        r = historial(self.cuaderno).first()
        self.assertEqual(r.cambios, {"precio": ["100.0000", "110.00"]})
        self.assertEqual(r.nota, "Ajuste masivo +10 %, redondeo a centavos, categoría «Papelería»")

    def test_sin_subcategorias(self):
        ajustes = servicios.previa_ajuste(self.papeleria, "10", subcategorias=False)
        self.assertEqual([a.producto.codigo for a in ajustes], ["PAP-1"])

    def test_todo_el_catalogo(self):
        ajustes = servicios.previa_ajuste(None, "10")
        self.assertEqual([a.producto.codigo for a in ajustes], ["PAP-1", "SER-1", "TAR-1"])

    def test_la_previa_no_escribe(self):
        antes = self.precios()
        servicios.previa_ajuste(self.papeleria, "10")
        self.assertEqual(self.precios(), antes)
        self.assertFalse(Registro.objects.filter(origen="ajuste_masivo").exists())

    def test_porcentaje_fuera_de_rango(self):
        for porcentaje in ("0", "-100", "1000.01"):
            with self.subTest(porcentaje=porcentaje), self.assertRaises(ValidationError):
                servicios.previa_ajuste(self.papeleria, porcentaje)

    def test_firma_vieja_no_aplica_nada(self):
        firma = servicios.firma_de(servicios.previa_ajuste(self.papeleria, "10"))
        servicios.cambiar_precio(self.tarjeta, "40", self.captura)
        with self.assertRaises(servicios.PreciosCambiaron):
            servicios.aplicar_ajuste(self.papeleria, "10", "centavos", self.jefe, firma=firma)
        self.assertEqual(self.precios()["PAP-1"], D("100"))


# --- Importar desde Excel --------------------------------------------------------------------------------------

ENCABEZADOS = [
    "Código",
    "Nombre",
    "Tipo",
    "Categoría",
    "Clave SAT",
    "Clave de unidad SAT",
    "Precio",
    "IEPS %",
    "Inventariable",
]


class ImportarTests(Base):
    def importar(self, filas, encabezados=ENCABEZADOS, aplicar=True):
        return ImportarProductos(usuario=self.captura).importar(libro(filas, encabezados), aplicar=aplicar)

    def test_alta_con_conversiones(self):
        resultado, conteo = self.importar([
            ["T-1", "Tarjeta de presentación", "Producto", "Tarjetas", 1010101, "XPK", "1,020.50", 8, "sí"],
            ["D-1", "Diseño", "servicio", "papeleria > tarjetas", "81141601", "E48", 300, None, "sí"],
        ])  # fmt: skip
        self.assertEqual(conteo, {"nuevos": 2, "actualizados": 0, "sin_cambios": 0})
        t, d = Producto.objects.get(codigo="T-1"), Producto.objects.get(codigo="D-1")
        self.assertEqual(
            (t.clave_prod_serv, t.precio, t.ieps_tasa, t.categoria),
            ("01010101", D("1020.50"), D("0.08"), self.tarjetas),
        )
        self.assertEqual((d.tipo, d.inventariable, d.categoria), ("servicio", False, self.tarjetas))
        r = historial(t).get()
        self.assertEqual((r.evento, r.origen, r.usuario), (Evento.CREADO, "importacion", self.captura))

    def test_actualiza_por_codigo_sin_mayusculas_y_sin_borrar_lo_vacio(self):
        p = self.crear(codigo="ABC-1", nombre="Viejo", precio=D("10"), descripcion="Se queda")
        resultado, conteo = self.importar([["abc-1", "Nuevo", None, None, None, None, 12, None, None]])
        self.assertEqual(conteo["actualizados"], 1)
        p.refresh_from_db()
        self.assertEqual((p.codigo, p.nombre, p.precio, p.descripcion), ("ABC-1", "Nuevo", D("12"), "Se queda"))
        cambio = historial(p).first()
        self.assertEqual((cambio.origen, sorted(cambio.cambios)), ("importacion", ["nombre", "precio"]))

    def test_errores_por_fila(self):
        Producto.objects.create(codigo="X", nombre="X")
        resultado, _ = self.importar([
            ["E-1", "Mala clave", None, None, "0101-01", None, 1, None, None],
            ["E-2", "Sin categoría", None, "Juguetes", None, None, 1, None, None],
            ["E-3", "Unidad", None, None, None, "H8!", 1, None, None],
        ], aplicar=False)  # fmt: skip
        errores = " ".join(resultado.lista_de_errores())
        self.assertIn("Fila 2, Clave SAT", errores)
        self.assertIn("No hay una categoría «Juguetes»", errores)
        self.assertIn("Fila 4, Clave de unidad SAT", errores)
        self.assertEqual(Producto.objects.count(), 1)

    def test_categoria_ambigua_pide_la_ruta(self):
        from djangom.catalogo.models import Categoria

        Categoria.objects.create(nombre="Tarjetas", padre=self.servicios_cat)
        resultado, _ = self.importar([["A-9", "Algo", None, "Tarjetas", None, None, 1, None, None]], aplicar=False)
        self.assertIn("escribe la ruta completa", " ".join(resultado.lista_de_errores()))
