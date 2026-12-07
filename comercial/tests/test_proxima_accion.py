"""Catálogo de próxima acción (punto 20 de las pruebas del 5 nov): configurable, y lo capturado antes se conserva."""

from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from comercial import servicios as s
from comercial.formularios_crm import DatosForm, SeguimientoForm
from comercial.models import FichaOportunidad, ProximaAccion
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Escenario(Base):
    def setUp(self):
        self.etapas = fabrica.etapas()
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.manana = timezone.localdate() + timedelta(days=1)
        self.o = s.crear_oportunidad(
            self.vendedor, razon_social=self.coe,
            datos={"titulo": "Bomba", "contacto": self.cliente, "monto": D("80000"), "etapa": self.etapas["Primera llamada"]},
            ficha={"proxima_accion": "Texto libre de antes", "fecha_proxima_accion": self.manana},
        )  # fmt: skip
        self.detalle = reverse("comercial:oportunidad_detalle", args=[self.o.pk])
        self.editar = reverse("comercial:oportunidad_editar", args=[self.o.pk])

    def datos(self, **extra):
        return {"titulo": "Bomba", "monto": "80000", "moneda": "MXN", "categoria_forecast": "potencial",
                "proxima_accion": "Texto libre de antes", "fecha_proxima_accion": self.manana.isoformat(), **extra}  # fmt: skip

    def accion(self):
        return FichaOportunidad.objects.get(pk=self.o.pk).proxima_accion


class EnLaOportunidad(Escenario):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def test_se_siembran_opciones_de_uso_comun(self):
        self.assertIn("Llamar al cliente", ProximaAccion.objects.values_list("nombre", flat=True))

    def test_el_texto_de_antes_se_muestra_y_se_conserva_al_guardar(self):
        r = self.client.get(self.detalle)
        self.assertContains(r, "Texto libre de antes")
        self.assertContains(r, '<option value="Llamar al cliente">')
        self.assertRedirects(self.client.post(self.editar, self.datos(titulo="Bomba grande")), self.detalle)
        self.assertEqual(self.accion(), "Texto libre de antes")

    def test_elige_del_catalogo(self):
        self.client.post(self.editar, self.datos(proxima_accion="Agendar reunión"))
        self.assertEqual(self.accion(), "Agendar reunión")

    def test_texto_fuera_del_catalogo_se_rechaza_en_el_servidor(self):
        r = self.client.post(self.editar, self.datos(proxima_accion="Inventada"))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.accion(), "Texto libre de antes")
        seguimiento = reverse("comercial:oportunidad_seguimiento", args=[self.o.pk])
        r = self.client.post(seguimiento, {"seg-tipo": "llamada", "seg-descripcion": "Hablamos",
                                           "seg-proxima_accion": "Inventada",
                                           "seg-fecha_proxima_accion": self.manana.isoformat()})  # fmt: skip
        self.assertEqual(r.status_code, 422)

    def test_una_opcion_desactivada_no_se_ofrece_pero_quien_la_tiene_la_conserva(self):
        opcion = ProximaAccion.objects.get(nombre="Agendar reunión")
        s.editar_oportunidad(self.o, self.vendedor, ficha={"proxima_accion": opcion.nombre})
        opcion.activo = False
        opcion.save()
        self.assertNotIn(opcion.nombre, dict(SeguimientoForm().fields["proxima_accion"].choices))
        self.assertNotIn(opcion.nombre, dict(DatosForm().fields["proxima_accion"].choices))
        self.assertIn(opcion.nombre, dict(DatosForm(accion_actual=opcion.nombre).fields["proxima_accion"].choices))
        self.client.post(self.editar, self.datos(proxima_accion=opcion.nombre))
        self.assertEqual(self.accion(), opcion.nombre)


class EnConfiguracion(Escenario):
    def test_alta_edicion_y_baja(self):
        self.client.force_login(self.usuario("direccion", "dir@prueba.mx"))
        embudo = reverse("comercial:embudo")
        self.assertContains(self.client.get(embudo), "Próximas acciones")
        r = self.client.post(reverse("comercial:proxima_accion_nueva"), {"nombre": "Enviar muestra", "orden": "20", "activo": "on"})
        self.assertRedirects(r, embudo)
        opcion = ProximaAccion.objects.get(nombre="Enviar muestra")
        self.assertIn("Enviar muestra", dict(SeguimientoForm().fields["proxima_accion"].choices))
        r = self.client.post(reverse("comercial:proxima_accion_nueva"), {"nombre": "enviar MUESTRA", "orden": "21"})
        self.assertEqual(r.status_code, 422)
        self.client.post(reverse("comercial:proxima_accion_editar", args=[opcion.pk]), {"nombre": "Enviar muestra", "orden": "20"})
        opcion.refresh_from_db()
        self.assertFalse(opcion.activo)
        s.editar_oportunidad(self.o, self.vendedor, ficha={"proxima_accion": opcion.nombre})
        self.client.post(reverse("comercial:proxima_accion_eliminar", args=[opcion.pk]))
        self.assertTrue(ProximaAccion.objects.filter(pk=opcion.pk).exists())
        s.editar_oportunidad(self.o, self.vendedor, ficha={"proxima_accion": ""})
        self.client.post(reverse("comercial:proxima_accion_eliminar", args=[opcion.pk]))
        self.assertFalse(ProximaAccion.objects.filter(pk=opcion.pk).exists())

    def test_ventas_no_entra_ni_escribe(self):
        self.client.force_login(self.vendedor)
        nueva = reverse("comercial:proxima_accion_nueva")
        self.assertEqual(self.client.get(nueva).status_code, 403)
        self.assertEqual(self.client.post(nueva, {"nombre": "X", "orden": "1", "activo": "on"}).status_code, 403)
        opcion = ProximaAccion.objects.first()
        self.assertEqual(self.client.post(reverse("comercial:proxima_accion_eliminar", args=[opcion.pk])).status_code, 403)
        self.assertFalse(ProximaAccion.objects.filter(nombre="X").exists())
