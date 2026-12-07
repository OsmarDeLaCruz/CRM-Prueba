"""Pantallas de almacén: permisos por rol, empresa activa y el camino feliz de cada acción."""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Conteo, Movimiento

from almacen import servicios as s
from almacen.models import EstadoApartado, Etapa, Marca, Origen, Ubicacion
from comercial import servicios as comercial
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion.models import EstadoMaterial


class Escenario(Base):
    def setUp(self):
        self.u = self.usuario("almacen", "dueno@prueba.mx")
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("00-1030-55", existencia=5)
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.p, "cantidad": 1}])  # fmt: skip
        self.apartado = s.apartar(self.p, 2, origen=Origen.COTIZACION, razon_social=self.coe, usuario=self.u,
                                  cotizacion=cot, cliente=self.cliente)  # fmt: skip

    def empresa(self, razon):
        sesion = self.client.session
        sesion[SESION_EMPRESA] = razon.pk
        sesion.save()


class Permisos(Escenario):
    PANTALLAS = ["almacen:inventario", "almacen:apartados", "almacen:conteos", "almacen:reporte", "almacen:marcas",
                 "almacen:ubicaciones"]  # fmt: skip

    def test_roles_que_ven(self):
        for rol in ("direccion", "almacen", "ventas", "taller", "compras"):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuario(rol, f"{rol}-v@prueba.mx"))
                for nombre in self.PANTALLAS:
                    self.assertEqual(self.client.get(reverse(nombre)).status_code, 200, nombre)
                kardex = reverse("almacen:producto_kardex", args=[self.p.pk])
                self.assertEqual(self.client.get(kardex).status_code, 200)

    def test_portal_no_entra(self):
        self.entrar("cliente_portal")
        for nombre in [*self.PANTALLAS, "almacen:movimientos", "almacen:ajuste"]:
            self.assertNotEqual(self.client.get(reverse(nombre)).status_code, 200, nombre)

    def test_movimientos_por_permiso(self):
        self.entrar("taller")
        self.assertNotEqual(self.client.get(reverse("almacen:movimientos")).status_code, 200)
        self.client.force_login(self.u)
        r = self.client.get(reverse("almacen:movimientos"))
        self.assertContains(r, "00-1030-55")
        self.assertEqual(self.client.get(reverse("almacen:movimientos") + "?exportar=xlsx").status_code, 200)

    def test_ventas_no_ajusta_ni_ve_costos(self):
        self.entrar("ventas")
        r = self.client.get(reverse("almacen:inventario"))
        self.assertNotContains(r, "Valor del inventario")
        self.assertNotContains(r, reverse("almacen:ajuste"))
        self.assertNotEqual(self.client.get(reverse("almacen:ajuste")).status_code, 200)
        r = self.client.post(reverse("almacen:apartado_avanzar", args=[self.apartado.pk]))
        self.assertNotEqual(r.status_code, 302)


class Inventario(Escenario):
    def test_lista_cifras_filtros_y_excel(self):
        self.client.force_login(self.usuario("direccion"))
        s.fijar_minimo(self.p, 10)
        fabrica.producto("SIN-MINIMO")
        r = self.client.get(reverse("almacen:inventario"))
        self.assertEqual(r.context["cifras"]["bajo_minimo"], 1)
        self.assertEqual(r.context["cifras"]["con_apartado"], 1)
        self.assertContains(r, "Valor del inventario")
        r = self.client.get(reverse("almacen:inventario") + "?modo=bajo_minimo")
        self.assertEqual([p.codigo for p in r.context["pagina"]], ["00-1030-55"])
        marca = s.guardar_marca({"nombre": "Wilden"})
        r = self.client.get(reverse("almacen:inventario") + f"?marca={marca.pk}")
        self.assertEqual(len(r.context["pagina"].object_list), 0)
        r = self.client.get(reverse("almacen:inventario") + "?exportar=xlsx")
        self.assertIn("spreadsheet", r["Content-Type"])

    def test_bandeja_surtir_por_empresa(self):
        self.client.force_login(self.u)
        fabrica.existencia(self.p, self.cdm, 3)
        ot = operacion.crear_ot(self.u, razon_social=self.cdm, datos={"cliente": self.cliente, "descripcion": "Reparar"})
        material = operacion.agregar_material(ot, self.u, cantidad=1, producto=self.p, solicitado_almacen=True)
        url = reverse("almacen:inventario") + "?pestana=material"
        self.assertEqual(len(self.client.get(url).context["materiales"]), 1)
        self.empresa(self.coe)
        self.assertEqual(len(self.client.get(url).context["materiales"]), 0)
        self.assertEqual(self.client.post(reverse("almacen:material_surtir", args=[material.pk])).status_code, 404)
        self.empresa(self.cdm)
        self.client.post(reverse("almacen:material_surtir", args=[material.pk]))
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.SURTIDO)
        # Sale del almacén de CDM Pumps (la empresa de la OT); el de COEBSA no se toca.
        self.assertEqual(inventario.existencia(self.p, s.almacen_de(self.cdm)), 2)
        self.assertEqual(inventario.existencia(self.p, s.almacen_de(self.coe)), 5)

    def test_bandeja_sin_cliente_para_almacen(self):
        """Revisión del PR #4: Almacén no ve al cliente final; ve la referencia de la OT o, sin ella, su folio."""
        fabrica.existencia(self.p, self.cdm, 3)
        con_ref = operacion.crear_ot(self.u, razon_social=self.cdm, datos={
            "cliente": self.cliente, "descripcion": "Reparar", "referencia": "Bomba pozo 3"})  # fmt: skip
        sin_ref = operacion.crear_ot(self.u, razon_social=self.cdm, datos={"cliente": self.cliente, "descripcion": "Otra"})
        for ot in (con_ref, sin_ref):
            operacion.agregar_material(ot, self.u, cantidad=1, producto=self.p, solicitado_almacen=True)
        url = reverse("almacen:inventario") + "?pestana=material"
        self.client.force_login(self.u)
        r = self.client.get(url)
        self.assertNotContains(r, self.cliente.nombre)
        self.assertNotContains(r, '<th scope="col">Cliente</th>')
        self.assertContains(r, '<th scope="col">Referencia</th>')
        self.assertContains(r, "Bomba pozo 3")
        ot_url = reverse("operacion:ot_detalle", args=[sin_ref.pk])
        self.assertContains(r, f'class="co-fila-titulo" href="{ot_url}">{sin_ref.folio}</a>')
        self.client.force_login(self.usuario("direccion", "dir-material@prueba.mx"))
        r = self.client.get(url)
        self.assertContains(r, self.cliente.nombre)
        self.assertContains(r, '<th scope="col">Cliente</th>')

    def test_ajuste_manual_sin_negativos_con_motivo(self):
        self.client.force_login(self.u)
        url = reverse("almacen:ajuste")
        datos = {"producto": "00-1030-55", "empresa": self.coe.pk, "modo": "nueva", "cantidad": "8"}
        r = self.client.post(url, {**datos, "motivo": ""})
        self.assertEqual(r.status_code, 422)
        # Con «Todas» el ajuste exige elegir la empresa.
        r = self.client.post(url, {**datos, "empresa": "", "motivo": "Conteo"})
        self.assertEqual(r.status_code, 422)
        r = self.client.post(url, {**datos, "motivo": "Conteo"})
        self.assertRedirects(r, reverse("almacen:producto_kardex", args=[self.p.pk]), fetch_redirect_response=False)
        self.assertEqual(inventario.existencia(self.p), 8)
        r = self.client.post(url, {**datos, "modo": "diferencia", "cantidad": "-9", "motivo": "x"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(inventario.existencia(self.p), 8)

    def test_kardex_y_movimientos_documento(self):
        self.client.force_login(self.u)
        s.consumir(self.apartado, self.u)
        r = self.client.get(reverse("almacen:producto_kardex", args=[self.p.pk]))
        etiquetas = [m.etiqueta for m in r.context["renglones"]]
        self.assertIn("Salida por venta", etiquetas)
        r = self.client.get(reverse("almacen:movimientos") + "?tipo=salidas")
        self.assertEqual([m.resultante for m in r.context["pagina"]], [D("3")])


class Apartados(Escenario):
    def test_avanzar_entregar_liberar(self):
        self.client.force_login(self.u)
        for _ in range(2):
            self.client.post(reverse("almacen:apartado_avanzar", args=[self.apartado.pk]))
        self.apartado.refresh_from_db()
        self.assertEqual(self.apartado.etapa, Etapa.LISTO_ENVIO)
        self.client.post(reverse("almacen:apartado_entregar", args=[self.apartado.pk]))
        self.apartado.refresh_from_db()
        self.assertEqual(self.apartado.estado, EstadoApartado.ACTIVO)  # es de un cliente: sale con su remisión
        otro = s.apartar(self.p, 1, origen=Origen.COTIZACION, razon_social=self.coe, usuario=self.u,
                         cotizacion=self.apartado.cotizacion)  # fmt: skip
        url = reverse("almacen:apartado_liberar", args=[otro.pk])
        self.assertEqual(self.client.post(url, {"motivo": ""}).status_code, 422)
        self.client.post(url, {"motivo": "Se canceló"})
        otro.refresh_from_db()
        self.assertEqual((otro.estado, otro.motivo_liberacion), (EstadoApartado.LIBERADO, "Se canceló"))

    def test_filtra_por_empresa_y_vencidos_visibles(self):
        self.client.force_login(self.u)
        self.empresa(self.cdm)
        self.assertEqual(len(self.client.get(reverse("almacen:apartados")).context["pagina"].object_list), 0)
        self.assertEqual(self.client.post(reverse("almacen:apartado_avanzar", args=[self.apartado.pk])).status_code, 404)
        self.empresa(self.coe)
        self.apartado.fecha_limite = timezone.localdate() - timedelta(days=1)
        self.apartado.save()
        r = self.client.get(reverse("almacen:apartados"))
        self.assertTrue(r.context["pagina"][0].vencido_fecha)


class InventarioFisico(Escenario):
    def test_conteo_completo(self):
        self.client.force_login(self.u)
        r = self.client.post(reverse("almacen:conteos"), {"empresa": self.coe.pk, "notas": "Anual"})
        conteo = Conteo.objects.get()
        self.assertRedirects(r, reverse("almacen:conteo", args=[conteo.pk]), fetch_redirect_response=False)
        url = reverse("almacen:conteo_capturar", args=[conteo.pk])
        self.client.post(url, {"clave": "00-1030-55", "contado": "7"})
        self.client.post(url, {"clave": "NO-EXISTE", "contado": "1"})
        r = self.client.get(reverse("almacen:conteo", args=[conteo.pk]) + "?vista=diferencias")
        self.assertEqual(len(r.context["pagina"].object_list), 1)
        self.client.post(reverse("almacen:conteo_aplicar", args=[conteo.pk]))
        self.assertEqual(inventario.existencia(self.p), 7)
        conteo.refresh_from_db()
        self.assertFalse(conteo.abierto)


class Reporte(Escenario):
    def test_existencias_a_fecha_iguala_al_saldo(self):
        fabrica.producto("B-2", costo="10", existencia=4)
        inventario.entrada(self.p, None, 5, D("80"))
        filas = {f["producto"].codigo: f for f in s.existencias_a_fecha(timezone.localdate())}
        self.assertEqual(filas["00-1030-55"]["existencia"], 10)
        self.assertEqual(filas["00-1030-55"]["costo_unitario"], D("70.0000"))
        self.assertEqual(filas["00-1030-55"]["costo_total"], D("700.00"))
        self.assertEqual(s.existencias_a_fecha(timezone.localdate() - timedelta(days=1)), [])

    def test_pantalla_y_excel(self):
        self.client.force_login(self.usuario("direccion"))
        hoy = timezone.localdate()
        r = self.client.get(reverse("almacen:reporte") + f"?mes={hoy.month}&anio={hoy.year}")
        self.assertEqual(len(r.context["filas"]), 1)
        r = self.client.get(reverse("almacen:reporte") + f"?mes={hoy.month}&anio={hoy.year}&exportar=xlsx")
        self.assertIn("spreadsheet", r["Content-Type"])


class Catalogos(Escenario):
    def test_marca_y_ubicacion(self):
        self.client.force_login(self.u)
        self.client.post(reverse("almacen:marcas"), {"nombre": " Goulds ", "activa": "on"})
        self.assertEqual(Marca.objects.get().nombre, "Goulds")
        r = self.client.post(reverse("almacen:marcas"), {"nombre": "goulds", "activa": "on"})
        self.assertEqual(r.status_code, 422)
        self.client.post(reverse("almacen:ubicaciones"), {"almacen": fabrica.almacen().pk, "clave": "a 03"})
        self.assertEqual(Ubicacion.objects.get().clave, "A03")
        self.entrar("ventas")
        self.assertNotEqual(self.client.post(reverse("almacen:marcas"), {"nombre": "Otra"}).status_code, 302)
        self.assertEqual(Movimiento.objects.filter(producto=self.p).count(), 1)


class VistasYSeleccion(Escenario):
    """Pestañas de djangom.vistas (número = lista) y «Exportar las elegidas» (solo dentro de los filtros)."""

    def contar(self, ruta, consultas, entrar="almacen"):
        from django.http import QueryDict
        from djangom.vistas import lista_de

        self.client.force_login(self.usuario(entrar, f"{entrar}-vistas@prueba.mx"))
        for consulta in consultas:
            r = self.client.get(reverse(ruta) + "?" + consulta)
            numero = lista_de(ruta).contar(r.wsgi_request, QueryDict(consulta))
            self.assertEqual(numero, r.context["pagina"].paginator.count, (ruta, consulta))
        return r

    def test_inventario_contar(self):
        fabrica.producto("00-1030-56", existencia=0)
        r = self.contar("almacen:inventario", ["", "modo=con", "modo=apartados", "modo=bajo_minimo", "q=1030-56"])
        self.assertContains(r, "Quitar filtro Buscar")

    def test_inventario_exportar_elegidas_respeta_filtros(self):
        from io import BytesIO

        from openpyxl import load_workbook

        otro = fabrica.producto("00-1030-56", existencia=0)
        tercero = fabrica.producto("00-1030-57", existencia=1)
        self.client.force_login(self.u)
        self.assertContains(self.client.get(reverse("almacen:inventario")), "Exportar las elegidas")
        url = reverse("almacen:inventario") + "?modo=con&exportar=xlsx"
        r = self.client.post(url, {"ids": [self.p.pk, otro.pk]})
        self.assertEqual(r.status_code, 200)
        texto = " ".join(str(c.value) for fila in load_workbook(BytesIO(r.content)).active.iter_rows() for c in fila)
        self.assertIn(self.p.codigo, texto)
        self.assertNotIn(otro.codigo, texto)  # sin existencia: fuera del filtro aunque venga marcado
        self.assertNotIn(tercero.codigo, texto)  # con existencia pero no elegido

    def test_movimientos_contar(self):
        r = self.contar("almacen:movimientos", ["", "tipo=entradas", "tipo=salidas", "periodo=mes_pasado",
                                                f"producto={self.p.pk}"], entrar="direccion")  # fmt: skip
        self.assertContains(r, "Quitar filtro Producto")

    def test_apartados_contar(self):
        self.empresa(self.coe)
        r = self.contar("almacen:apartados", ["", "estado=todos", "etapa=pendiente", "estado=vencido", "q=1030"])
        self.assertContains(r, "Quitar filtro Buscar")

    def test_conteos_contar(self):
        r = self.contar("almacen:conteos", ["", "estado=abierto", "estado=aplicado"])
        self.assertContains(r, 'data-dm-resultados="con-filtros"')
