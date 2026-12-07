"""Pantallas de órdenes de trabajo: permisos por rol, empresa activa, alta, detalle, acciones, taller y PDF."""

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from djangom.inventario import servicios as inventario
from PIL import Image

from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion.models import EquipoOT, EstadoMaterial, EstadoOT, OrdenTrabajo

EO = EstadoOT


def png() -> SimpleUploadedFile:
    salida = io.BytesIO()
    Image.new("RGB", (20, 10), "#888888").save(salida, format="PNG")
    return SimpleUploadedFile("avance.png", salida.getvalue(), content_type="image/png")


class Datos(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.motor = fabrica.producto("00-5010-20", existencia=3)
        self.ot = s.crear_ot(self.dir, razon_social=self.coe,
                             datos={"cliente": self.cliente, "descripcion": "Ensamble Goulds 3196"},
                             equipos=[{"bomba": "Goulds 3196 3x4-10", "cantidad": 2, "dim_bomba_largo": "120.5"}])
        self.otra = s.crear_ot(self.dir, razon_social=self.cdm,
                               datos={"cliente": self.cliente, "descripcion": "Reparación CDM"})

    def url(self, nombre, *args):
        return reverse(f"operacion:{nombre}", args=args or [self.ot.pk])


class Permisos(Datos):
    def test_portal_sin_acceso(self):
        self.entrar("cliente_portal")
        self.assertEqual(self.client.get(reverse("operacion:ordenes_trabajo")).status_code, 403)
        self.assertEqual(self.client.get(self.url("ot_detalle")).status_code, 403)

    def test_ventas_ve_y_crea_pero_no_edita(self):
        vendedor = self.entrar("ventas")
        s.crear_ot(vendedor, razon_social=self.coe, datos={"cliente": self.cliente, "descripcion": "Suya"})
        suya = OrdenTrabajo.objects.get(vendedor=vendedor)
        lista = self.client.get(reverse("operacion:ordenes_trabajo"))
        self.assertContains(lista, suya.folio)
        self.assertNotContains(lista, self.ot.folio)  # la de Dirección no es suya
        self.assertEqual(self.client.get(self.url("ot_detalle")).status_code, 404)
        self.assertEqual(self.client.get(reverse("operacion:ot_nueva")).status_code, 200)
        detalle = self.client.get(self.url("ot_detalle", suya.pk))
        self.assertNotContains(detalle, self.url("ot_editar", suya.pk))
        self.assertEqual(self.client.get(self.url("ot_editar", suya.pk)).status_code, 403)
        self.assertEqual(self.client.post(self.url("ot_estado", suya.pk), {"destino": "en_proceso"}).status_code, 403)

    def test_ventas_crea_ot(self):
        vendedor = self.entrar("ventas")
        datos = {"razon_social": self.coe.pk, "cliente": self.cliente.pk, "tipo": "ensamble", "prioridad": "urgente",
                 "fecha": "2026-10-20", "descripcion": "Dos bombas", "equipos-TOTAL_FORMS": "1",
                 "equipos-INITIAL_FORMS": "0", "equipos-MIN_NUM_FORMS": "1", "equipos-MAX_NUM_FORMS": "1000",
                 "equipos-0-cantidad": "2", "equipos-0-bomba": "DPUMPS 2L"}
        respuesta = self.client.post(reverse("operacion:ot_nueva"), datos)
        ot = OrdenTrabajo.objects.get(descripcion="Dos bombas")
        self.assertRedirects(respuesta, self.url("ot_detalle", ot.pk))
        self.assertEqual((ot.vendedor, ot.cantidad, ot.equipos.get().bomba), (vendedor, 2, "DPUMPS 2L"))

    def test_agregar_equipo_no_guarda(self):
        self.entrar("direccion")
        datos = {"razon_social": self.coe.pk, "equipos-TOTAL_FORMS": "1", "equipos-INITIAL_FORMS": "0",
                 "agregar_equipo": "1"}
        respuesta = self.client.post(reverse("operacion:ot_nueva"), datos)
        self.assertContains(respuesta, "Equipo 2")
        self.assertEqual(OrdenTrabajo.objects.count(), 2)

    def test_taller_entra_por_su_tablero_y_no_crea(self):
        self.entrar("taller")
        self.assertRedirects(self.client.get(reverse("operacion:ordenes_trabajo")), reverse("operacion:ot_taller"))
        self.assertEqual(self.client.get(reverse("operacion:ordenes_trabajo") + "?lista=1").status_code, 200)
        self.assertEqual(self.client.get(reverse("operacion:ot_nueva")).status_code, 403)
        tablero = self.client.get(reverse("operacion:ot_taller"))
        self.assertContains(tablero, self.ot.folio)
        self.assertContains(tablero, "Goulds 3196 3x4-10")
        self.assertNotContains(tablero, "$")


class Listado(Datos):
    def test_empresa_activa_filtra(self):
        self.client.force_login(self.dir)
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        respuesta = self.client.get(reverse("operacion:ordenes_trabajo"))
        self.assertContains(respuesta, self.otra.folio)
        self.assertNotContains(respuesta, self.ot.folio)
        self.assertContains(respuesta, f'href="{self.url("ot_detalle", self.otra.pk)}"')

    def test_filtros_y_periodo(self):
        self.client.force_login(self.dir)
        base = reverse("operacion:ordenes_trabajo")
        self.assertNotContains(self.client.get(base + "?estado=cancelada"), self.ot.folio)
        self.assertContains(self.client.get(base + f"?q={self.ot.folio}"), self.ot.folio)
        hoy = self.ot.fecha
        self.assertContains(self.client.get(base + f"?periodo=mes&mes={hoy.month}&anio={hoy.year}"), self.ot.folio)
        self.assertNotContains(self.client.get(base + "?periodo=rango&desde=2020-01-01&hasta=2020-01-31"),
                               self.ot.folio)


class Acciones(Datos):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.dir)

    def test_detalle_y_pdf(self):
        respuesta = self.client.get(self.url("ot_detalle"))
        self.assertContains(respuesta, "Goulds 3196 3x4-10")
        self.assertContains(respuesta, "120.5")
        self.assertNotContains(respuesta, "<h1></h1>")
        self.assertEqual(respuesta.content.decode().count("<h1"), 1)  # el folio, en la cabecera de la ficha
        html = self.client.get(self.url("ot_pdf") + "?html=1")
        self.assertContains(html, "Orden de trabajo")
        self.assertContains(html, "COE S.A. de C.V.")
        self.assertContains(html, "Revisó y liberó")

    def test_editar_cabecera(self):
        datos = {"cliente": self.cliente.pk, "tipo": "reparacion", "prioridad": "normal", "fecha": "2026-10-01",
                 "fecha_compromiso": "2026-10-05", "descripcion": "Nuevo texto"}
        self.assertRedirects(self.client.post(self.url("ot_editar"), datos), self.url("ot_detalle"))
        self.ot.refresh_from_db()
        self.assertEqual((self.ot.tipo, self.ot.descripcion), ("reparacion", "Nuevo texto"))

    def test_equipos_duplicar_quitar_guardar(self):
        equipo = self.ot.equipos.get()
        self.client.post(self.url("ot_equipo_duplicar", self.ot.pk, equipo.pk))
        self.assertEqual(self.ot.equipos.count(), 2)
        copia = self.ot.equipos.get(orden=2)
        self.assertEqual(copia.bomba, "Goulds 3196 3x4-10")
        self.client.post(self.url("ot_equipo_guardar", self.ot.pk, copia.pk),
                         {f"eq{copia.pk}-cantidad": "1", f"eq{copia.pk}-bomba": "Otra bomba"})
        copia.refresh_from_db()
        self.assertEqual(copia.bomba, "Otra bomba")
        self.client.post(self.url("ot_equipo_quitar", self.ot.pk, equipo.pk))
        self.assertEqual(list(self.ot.equipos.values_list("orden", "bomba")), [(1, "Otra bomba")])
        self.client.post(self.url("ot_equipo_quitar", self.ot.pk, copia.pk))
        self.assertEqual(self.ot.equipos.count(), 1)
        self.client.post(self.url("ot_equipo_nuevo"), {"eqnuevo-cantidad": "3", "eqnuevo-bomba": "Nueva"})
        self.assertEqual(EquipoOT.objects.get(orden_trabajo=self.ot, orden=2).cantidad, 3)

    def test_material_terminar_acta_y_cerrar(self):
        self.client.post(self.url("ot_material"), {"producto": self.motor.pk, "cantidad": "2"})
        material = self.ot.materiales.get()
        self.client.post(self.url("ot_material_apartar", self.ot.pk, material.pk))
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.APARTADO)
        self.client.post(self.url("ot_estado"), {"destino": "en_proceso"})
        equipo = self.ot.equipos.get()
        self.client.post(self.url("ot_terminar"), {f"series_{equipo.pk}": "SN-1"})
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.EN_PROCESO)
        self.client.post(self.url("ot_terminar"), {f"series_{equipo.pk}": "SN-1, SN-2"})
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.TERMINADA)
        self.assertEqual(inventario.existencia(self.motor), 1)
        self.assertEqual(self.ot.actas.get().series_bomba, "SN-1, SN-2")  # se generó al terminar
        self.client.post(self.url("ot_estado"), {"destino": "cerrada"})
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.CERRADA)

    def test_cancelar_con_motivo_y_quitar_material(self):
        self.client.post(self.url("ot_material"), {"descripcion": "Placa 1/2", "cantidad": "1"})
        material = self.ot.materiales.get()
        self.client.post(self.url("ot_material_cancelar", self.ot.pk, material.pk))
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.CANCELADO)
        self.client.post(self.url("ot_cancelar"), {"motivo": ""})
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.ABIERTA)
        self.client.post(self.url("ot_cancelar"), {"motivo": "El cliente se arrepintió"})
        self.ot.refresh_from_db()
        self.assertEqual((self.ot.estado, self.ot.motivo_cancelacion), (EO.CANCELADA, "El cliente se arrepintió"))

    def test_bitacora_nota_y_foto(self):
        self.client.post(self.url("ot_nota"), {"texto": "Base soldada"})
        self.client.post(self.url("ot_foto"), {"foto": png()})
        respuesta = self.client.get(self.url("ot_detalle"))
        self.assertContains(respuesta, "Base soldada")
        self.assertContains(respuesta, "Avance del taller")
        foto = respuesta.context["fotos"][0]
        self.assertEqual(self.client.get(self.url("ot_foto_ver", self.ot.pk, foto.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.url("ot_foto_ver", self.otra.pk, foto.pk)).status_code, 404)

    def test_taller_una_accion_principal_por_columna(self):
        self.client.force_login(self.usuario("direccion", "dir-taller@prueba.mx"))
        aqui = reverse("operacion:ot_taller")
        r = self.client.get(aqui)
        self.assertContains(r, ">Empezar</button>")
        self.assertNotContains(r, "Ver orden")
        self.assertNotContains(r, "Nada aquí")
        self.assertContains(r, "En proceso: 0 órdenes")
        self.client.post(self.url("ot_estado"), {"destino": "en_proceso", "next": aqui})
        r = self.client.get(aqui)
        self.assertContains(r, f'data-dm-abrir="ot-terminar-{self.ot.pk}"')
        self.assertContains(r, reverse("operacion:ot_terminar", args=[self.ot.pk]))

    def test_taller_inicia_y_pide_material(self):
        taller = self.usuario("taller", "taller@prueba.mx")
        self.client.force_login(taller)
        aqui = reverse("operacion:ot_taller")
        self.assertRedirects(self.client.post(self.url("ot_estado"), {"destino": "en_proceso", "next": aqui}), aqui)
        self.client.post(self.url("ot_estado"), {"destino": "esperando_material"})
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.ESPERANDO_MATERIAL)
        self.assertEqual(self.client.post(self.url("ot_cancelar"), {"motivo": "x"}).status_code, 403)


class Vistas(Datos):
    """Pestañas de djangom.vistas: el número de cada una es el del listado con esa consulta."""

    def test_contar_coincide_con_la_lista(self):
        from django.http import QueryDict
        from djangom.vistas import lista_de

        usuario = self.entrar("direccion")
        self.ot.asignado_a = usuario
        self.ot.save(update_fields=["asignado_a"])
        lista = lista_de("operacion:ordenes_trabajo")
        for consulta in ("", "estado=abiertas", "asignado=yo&estado=abiertas", "asignado=sin", "estado=cerrada"):
            respuesta = self.client.get(reverse("operacion:ordenes_trabajo") + "?lista=1&" + consulta)
            numero = lista.contar(respuesta.wsgi_request, QueryDict(consulta))
            self.assertEqual(numero, respuesta.context["pagina"].paginator.count, consulta)
        self.assertEqual(lista.contar(respuesta.wsgi_request, QueryDict("asignado=yo")), 1)

    def test_pestanas_y_chips(self):
        self.entrar("direccion")
        respuesta = self.client.get(reverse("operacion:ordenes_trabajo") + "?lista=1&estado=abiertas")
        self.assertContains(respuesta, "En taller")
        self.assertContains(respuesta, "Quitar filtro Estado")
        self.assertContains(respuesta, 'data-dm-resultados="ot-filtros"')
