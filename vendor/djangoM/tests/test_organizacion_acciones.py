"""djangom.organizacion por acciones: paridad con la UI y, sobre todo, que lo ajeno es 404 también por vía de agente."""

from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento
from djangom.organizacion import acciones as acciones_organizacion
from djangom.organizacion import servicios, vistas
from djangom.organizacion.activa import SESION
from djangom.organizacion.models import ActivaDeAgente, Membresia, Organizacion
from djangom.pagos.fuentes import ref_de
from djangom.pagos.models import Pago
from djangom.ventas.models import Venta

from .organizacion_base import ACTIVA, DosOrganizaciones, SinOrganizaciones, organizacion

CONTRATO = {
    "organizacion.agregar_miembro": ("configuracion", "organizacion.administrar"),
    "organizacion.asignar_huerfanos": ("configuracion", "organizacion.administrar"),
    "organizacion.crear": ("configuracion", "organizacion.administrar"),
    "organizacion.desactivar": ("destructiva", "organizacion.administrar"),
    "organizacion.detalle": ("lee", "organizacion.ver"),
    "organizacion.editar": ("configuracion", "organizacion.administrar"),
    "organizacion.elegir": ("escribe", "organizacion.ver"),
    "organizacion.listado": ("lee", "organizacion.ver"),
    "organizacion.quitar_miembro": ("destructiva", "organizacion.administrar"),
    "organizacion.reactivar": ("configuracion", "organizacion.administrar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_organizacion.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {
            a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("organizacion.")
        }
        self.assertEqual(propias, CONTRATO)


def mcp(nombre, usuario, datos=None, token="t1"):
    return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp", token_id=token)


class AjenoPorAgenteTests(DosOrganizaciones):
    """El criterio del encargo: con dos organizaciones, lo ajeno da «no encontrado» por todas las acciones."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.venta_a = cls.pedido_en(cls.a)
        cls.venta_b = cls.pedido_en(cls.b)
        cls.orden_b = cls.orden_en(cls.b)
        cls.pago_b = cls.cobro([(cls.venta_b, None)])[0]

    def test_ventas(self):
        self.assertEqual(mcp("ventas.detalle", self.uno, {"id": self.venta_a.pk}).salida["id"], self.venta_a.pk)
        with self.assertRaises(acciones.NoEncontrado):
            mcp("ventas.detalle", self.uno, {"id": self.venta_b.pk})
        with self.assertRaises(acciones.NoEncontrado):
            mcp("ventas.cancelar", self.uno, {"id": self.venta_b.pk, "motivo": "x"})
        self.venta_b.refresh_from_db()
        self.assertEqual(self.venta_b.estado, "aceptada")
        self.assertEqual([v["id"] for v in mcp("ventas.listado", self.uno).salida["ventas"]], [self.venta_a.pk])

    def test_compras(self):
        with self.assertRaises(acciones.NoEncontrado):
            mcp("compras.orden", self.uno, {"id": self.orden_b.pk})
        with self.assertRaises(acciones.NoEncontrado):
            mcp("compras.enviar", self.uno, {"id": self.orden_b.pk})

    def test_pagos(self):
        with self.assertRaises(acciones.NoEncontrado):
            mcp("pagos.revertir", self.uno, {"id": self.pago_b.pk, "motivo": "x"})
        datos = {"cliente": self.cliente.pk, "monto": "10", "forma_pago": "03",
                 "documentos": [{"documento": ref_de(self.venta_b), "monto": "10"}]}  # fmt: skip
        with self.assertRaises(acciones.NoEncontrado):
            mcp("pagos.registrar_cobro", self.uno, datos)
        self.assertEqual(Pago.objects.count(), 1)

    def test_cobro_por_agente_que_cruza_organizaciones(self):
        datos = {"cliente": self.cliente.pk, "forma_pago": "03"}
        misma = [{"documento": ref_de(self.pedido_en(self.a))}, {"documento": ref_de(self.venta_a)}]
        hecho = mcp("pagos.registrar_cobro", self.ambos, {**datos, "monto": "200", "documentos": misma})
        self.assertEqual(len(hecho.salida["filas"]), 2)
        cruzado = [{"documento": ref_de(self.pedido_en(self.a))}, {"documento": ref_de(self.pedido_en(self.b))}]
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "distintas organizaciones"):
            mcp("pagos.registrar_cobro", self.jefa, {**datos, "monto": "200", "documentos": cruzado})

    def test_organizacion_ajena(self):
        with self.assertRaises(acciones.NoEncontrado):
            mcp("organizacion.detalle", self.uno, {"id": self.b.pk})
        with self.assertRaises(acciones.NoEncontrado):
            mcp("organizacion.elegir", self.uno, {"id": self.b.pk})
        self.assertEqual([o["id"] for o in mcp("organizacion.listado", self.uno).salida["organizaciones"]], [self.a.pk])


class AgenteEligeTests(DosOrganizaciones):
    def test_por_credencial_y_las_listas_y_el_alta_la_siguen(self):
        a, b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.assertEqual(mcp("ventas.listado", self.ambos).salida["total"], 2)
        datos = {"cliente": self.cliente.pk}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige"):
            mcp("ventas.crear", self.ambos, datos)
        mcp("organizacion.elegir", self.ambos, {"id": self.b.pk}, token="t1")
        self.assertEqual(mcp("organizacion.listado", self.ambos).salida["activa"], self.b.pk)
        self.assertEqual([v["id"] for v in mcp("ventas.listado", self.ambos).salida["ventas"]], [b.pk])
        creada = mcp("ventas.crear", self.ambos, datos).valor
        self.assertEqual(creada.organizacion, self.b)
        # Otra credencial de la misma cuenta no se entera.
        self.assertEqual(mcp("ventas.listado", self.ambos, token="t2").salida["total"], 3)
        self.assertEqual(a.organizacion, self.a)

    def test_null_vuelve_a_todas(self):
        mcp("organizacion.elegir", self.ambos, {"id": self.a.pk})
        self.assertTrue(ActivaDeAgente.objects.exists())
        mcp("organizacion.elegir", self.ambos, {"id": None})
        self.assertFalse(ActivaDeAgente.objects.exists())

    def test_quien_solo_tiene_una_no_elige(self):
        creada = mcp("ventas.crear", self.uno, {"cliente": self.cliente.pk}).valor
        self.assertEqual(creada.organizacion, self.a)

    def test_elegir_sirve_en_el_mismo_lote(self):
        hechos = acciones.lote(
            [("organizacion.elegir", {"id": self.b.pk}), ("ventas.crear", {"cliente": self.cliente.pk})],
            self.ambos, via="mcp", token_id="t1",
        )  # fmt: skip
        self.assertEqual(hechos[1].valor.organizacion, self.b)

    def test_si_le_quitan_la_membresia_la_eleccion_ya_no_vale(self):
        mcp("organizacion.elegir", self.ambos, {"id": self.b.pk})
        self.ambos.membresias.filter(organizacion=self.b).delete()
        self.assertEqual(mcp("organizacion.listado", self.ambos).salida["activa"], self.a.pk)

    def test_escritura_deja_ejecucion_y_evento(self):
        hecho = mcp("organizacion.elegir", self.ambos, {"id": self.a.pk})
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).via, "mcp")
        self.assertTrue(Evento.objects.filter(nombre="organizacion.elegida", ejecucion=hecho.ejecucion).exists())


class AdministrarTests(SinOrganizaciones):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin_org = cls.usuario("admin_org", "administra")

    def test_crear_editar_y_ciclo(self):
        creada = mcp("organizacion.crear", self.admin_org, {"nombre": "Alfa", "rfc": "alf010101ab1", "regimen": "601"})
        pk = creada.salida["id"]
        self.assertEqual(creada.salida["rfc"], "ALF010101AB1")
        self.assertTrue(Membresia.objects.filter(usuario=self.admin_org, organizacion_id=pk).exists())
        editada = mcp("organizacion.editar", self.admin_org, {"id": pk, "razon_social": "Alfa SA", "regimen": None})
        self.assertEqual(editada.salida["razon_social"], "Alfa SA")
        self.assertEqual(Organizacion.objects.get(pk=pk).regimen, "")
        self.assertFalse(mcp("organizacion.desactivar", self.admin_org, {"id": pk}).salida["activo"])
        self.assertTrue(mcp("organizacion.reactivar", self.admin_org, {"id": pk}).salida["activo"])
        detalle = mcp("organizacion.detalle", self.admin_org, {"id": pk}).salida
        self.assertEqual(detalle["miembros"][0]["usuario"], "admin_org")

    def test_reglas_y_permisos(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            mcp("organizacion.crear", self.admin_org, {"nombre": "X", "rfc": "MALO"})
        self.assertIn("rfc", {e["campo"] for e in error.exception.errores})
        with self.assertRaises(acciones.SinPermiso):
            mcp("organizacion.crear", self.uno, {"nombre": "X"})
        with self.assertRaises(acciones.SinPermiso):
            mcp("organizacion.listado", self.vendedor)

    def test_contencion_nadie_da_lo_que_no_tiene(self):
        a = organizacion("Alfa")
        b = organizacion("Beta")
        Membresia.objects.create(usuario=self.admin_org, organizacion=a)
        mcp("organizacion.agregar_miembro", self.admin_org, {"id": a.pk, "usuario": self.uno.pk})
        self.assertTrue(Membresia.objects.filter(usuario=self.uno, organizacion=a).exists())
        with self.assertRaises(acciones.NoEncontrado):
            mcp("organizacion.agregar_miembro", self.admin_org, {"id": b.pk, "usuario": self.uno.pk})
        mcp("organizacion.quitar_miembro", self.admin_org, {"id": a.pk, "usuario": self.uno.pk})
        self.assertFalse(Membresia.objects.filter(usuario=self.uno).exists())
        with self.assertRaises(acciones.NoEncontrado):
            mcp("organizacion.agregar_miembro", self.jefa, {"id": a.pk, "usuario": 99999})

    def test_asignar_huerfanos(self):
        venta = self.pedido_en(None)
        pago = self.cobro([(venta, None)])[0]
        orden = self.orden_en(None)
        a = organizacion("Alfa")
        ya = self.pedido_en(a)
        salida = mcp("organizacion.asignar_huerfanos", self.jefa, {"id": a.pk}).salida
        self.assertEqual(salida["asignados"]["djangom_ventas.venta"], 1)
        for objeto in (venta, pago, orden):
            objeto.refresh_from_db()
            self.assertEqual(objeto.organizacion, a)
        self.assertEqual(Venta.objects.filter(organizacion=a).count(), 2)
        self.assertEqual(ya.organizacion, a)
        self.assertEqual(pago.monto, 100)


class PantallasTests(DosOrganizaciones):
    def test_listado_alta_edicion_y_miembros(self):
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get(reverse("djangom_organizacion:listado")), "Alfa")
        respuesta = self.client.post(reverse("djangom_organizacion:nueva"), {"nombre": "Gama", "rfc": "MALO"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Organizacion.objects.filter(nombre="Gama").exists())
        respuesta = self.client.post(reverse("djangom_organizacion:nueva"), {"nombre": "Gama", "rfc": "GAM010101AB1"})
        gama = Organizacion.objects.get(nombre="Gama")
        self.assertRedirects(respuesta, reverse("djangom_organizacion:detalle", args=[gama.pk]))
        url = reverse("djangom_organizacion:editar", args=[gama.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"nombre": "Gama", "razon_social": "Gama SA"})
        gama.refresh_from_db()
        self.assertEqual(gama.razon_social, "Gama SA")
        miembros = reverse("djangom_organizacion:miembros", args=[gama.pk])
        self.client.post(miembros, {"usuario": self.uno.pk})
        self.assertTrue(Membresia.objects.filter(usuario=self.uno, organizacion=gama).exists())
        self.client.post(miembros, {"usuario": self.uno.pk, "quitar": "1"})
        self.assertFalse(Membresia.objects.filter(usuario=self.uno, organizacion=gama).exists())
        self.client.post(reverse("djangom_organizacion:activo", args=[gama.pk]))
        gama.refresh_from_db()
        self.assertFalse(gama.activo)
        self.assertContains(self.client.get(reverse("djangom_organizacion:detalle", args=[gama.pk])), "Reactivar")

    def test_ajena_404_y_sin_permiso_403(self):
        self.client.force_login(self.uno)
        self.assertEqual(self.client.get(reverse("djangom_organizacion:detalle", args=[self.b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("djangom_organizacion:nueva")).status_code, 403)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_organizacion:listado")).status_code, 403)

    def test_elegir_guarda_en_la_sesion(self):
        self.client.force_login(self.ambos)
        with override_settings(**ACTIVA):
            self.client.post(reverse("djangom_organizacion:elegir"), {"organizacion": self.b.pk})
            self.assertEqual(self.client.session[SESION], self.b.pk)
            self.assertEqual(self.client.get(reverse("djangom_organizacion:listado")).context["activa"], self.b.pk)
