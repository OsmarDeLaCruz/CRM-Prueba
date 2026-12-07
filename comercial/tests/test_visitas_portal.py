"""Visitas pedidas desde el portal: alta por el cliente, bandeja interna, campana y conversión con un clic."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from djangom.embudo.models import Oportunidad
from djangom.web.contrasena_temporal import quitar_contrasena_temporal

from comercial import servicios as s
from comercial import visitas_portal as v
from comercial.models import EstadoSolicitudPortal, Levantamiento, SolicitudPortal
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Visitas(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.admin = self.usuario("direccion")
        self.vende = self.usuario("ventas")
        self.cliente = fabrica.cliente()
        self.cliente.responsable = self.vende
        self.cliente.save()
        s.activar_portal(self.cliente, self.admin)
        cuenta = s.alta_cuenta_portal(self.cliente, self.admin, nombre="Ana", apellidos="", correo="ana@cliente.mx",
                                      contrasena="x-temporal-123")  # fmt: skip
        self.cuenta = cuenta.usuario
        quitar_contrasena_temporal(self.cuenta)
        self.url = reverse("portal:inicio") + "?pestana=visita"

    def pedir(self, **extra):
        datos = {"tipo_visita": "revision_tecnica", "prioridad": "urgente", "mensaje": "La bomba 2 vibra",
                 "contacto_nombre": "Ana", "contacto_telefono": "3312345678", **extra}  # fmt: skip
        return self.client.post(self.url, datos)

    def visita(self, cliente=None, **extra):
        return SolicitudPortal.objects.create(cliente=cliente or self.cliente, clase="visita", tipo_visita="capacitacion",
                                              prioridad="urgente", mensaje="Capacitar operadores", **extra)  # fmt: skip

    def test_cliente_pide_visita_y_ve_su_estado(self):
        self.client.force_login(self.cuenta)
        self.assertContains(self.client.get(self.url), "Enviar solicitud de visita")
        r = self.pedir()
        self.assertRedirects(r, reverse("portal:inicio") + "?pestana=solicitudes")
        visita = SolicitudPortal.objects.get(clase="visita")
        self.assertEqual((visita.cliente, visita.usuario, visita.producto), (self.cliente, self.cuenta, None))
        r = self.client.get(reverse("portal:inicio"), {"pestana": "solicitudes"})
        self.assertContains(r, "Visita · Revisión técnica (urgente)")
        self.assertContains(r, "Recibida")

    def test_programada_exige_fecha_futura_y_un_contacto(self):
        self.client.force_login(self.cuenta)
        r = self.pedir(prioridad="programada")
        self.assertContains(r, "Indica la fecha preferida", status_code=422)
        ayer = timezone.localdate() - timedelta(days=1)
        self.assertContains(self.pedir(prioridad="programada", fecha_preferida=ayer.isoformat()), "no puede ser pasada",
                            status_code=422)  # fmt: skip
        self.assertContains(self.pedir(contacto_telefono=""), "teléfono o un correo", status_code=422)
        self.assertFalse(SolicitudPortal.objects.exists())
        manana = timezone.localdate() + timedelta(days=1)
        self.pedir(prioridad="programada", fecha_preferida=manana.isoformat())
        self.assertEqual(SolicitudPortal.objects.get().fecha_preferida, manana)

    def test_solo_cuentas_del_portal_crean(self):
        with self.assertRaises(ValidationError):
            v.solicitar_visita(self.vende, tipo="capacitacion", prioridad="urgente", descripcion="x",
                               contacto_telefono="1")  # fmt: skip
        self.client.force_login(self.vende)
        self.assertEqual(self.pedir().status_code, 403)
        self.assertFalse(SolicitudPortal.objects.exists())

    def test_la_tabla_no_acepta_visita_sin_tipo_ni_pieza_sin_producto(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            SolicitudPortal.objects.create(cliente=self.cliente, clase="visita", prioridad="urgente")
        with self.assertRaises(IntegrityError), transaction.atomic():
            SolicitudPortal.objects.create(cliente=self.cliente, cantidad=1)

    def test_vendedor_ve_las_de_sus_clientes_filtra_por_tipo_y_campana(self):
        mia = self.visita()
        SolicitudPortal.objects.create(cliente=fabrica.cliente("Otro cliente"), clase="visita",
                                       tipo_visita="proyecto_nuevo", prioridad="urgente", mensaje="Ajena")  # fmt: skip
        self.client.force_login(self.vende)
        url = reverse("comercial:solicitudes_portal")
        r = self.client.get(url, {"clase": "visita", "estado": "todas"})
        self.assertContains(r, "Capacitar operadores")
        self.assertNotContains(r, "Ajena")
        self.assertContains(r, 'name="tipo"')
        r = self.client.get(url, {"tipo": "revision_tecnica", "estado": "todas"})
        self.assertNotContains(r, "Capacitar operadores")
        from djangom.vistas.registro import lista_de

        self.assertIn("Visitas", [p.nombre for p in lista_de("comercial:solicitudes_portal").predefinidas])
        r = self.client.get(reverse("avisos"))
        self.assertContains(r, "Visita pedida desde el portal")
        mia.estado = EstadoSolicitudPortal.ATENDIDA
        mia.save()
        self.assertNotContains(self.client.get(reverse("avisos")), "desde el portal")

    def test_crear_oportunidad_y_levantamiento_con_un_clic(self):
        visita = self.visita()
        self.client.force_login(self.vende)
        url = reverse("comercial:solicitud_portal_visita", args=[visita.pk])
        r = self.client.post(url, {"destino": "oportunidad"})
        o = Oportunidad.objects.get()
        self.assertRedirects(r, reverse("comercial:oportunidad_detalle", args=[o.pk]), fetch_redirect_response=False)
        self.assertEqual((o.contacto, o.responsable), (self.cliente, self.vende))
        self.client.post(url, {"destino": "oportunidad"})
        self.assertEqual(Oportunidad.objects.count(), 1)
        self.client.post(url, {"destino": "levantamiento"})
        visita.refresh_from_db()
        lev = Levantamiento.objects.get()
        self.assertEqual((visita.oportunidad, visita.levantamiento, visita.estado),
                         (o, lev, EstadoSolicitudPortal.ATENDIDA))  # fmt: skip
        self.assertEqual(lev.cliente, self.cliente)
        self.assertIn("Capacitar operadores", lev.observaciones_tecnicas)

    def test_no_atiende_visitas_de_clientes_ajenos_ni_las_cotiza(self):
        ajena = self.visita(cliente=fabrica.cliente("Otro cliente"))
        self.client.force_login(self.vende)
        r = self.client.post(reverse("comercial:solicitud_portal_visita", args=[ajena.pk]), {"destino": "oportunidad"})
        self.assertEqual(r.status_code, 404)
        self.client.force_login(self.admin)
        r = self.client.post(reverse("comercial:solicitudes_portal_accion"), {"unica": ajena.pk})
        ajena.refresh_from_db()
        self.assertEqual(ajena.estado, EstadoSolicitudPortal.NUEVA)
        self.assertFalse(Oportunidad.objects.exists())

    def test_telefono_con_espacios_y_correo_valido(self):
        """Consejo 2026-11-03: un teléfono de puros espacios tumbaba una solicitud con correo válido; None no truena."""
        visita = v.solicitar_visita(self.cuenta, tipo="capacitacion", prioridad="urgente", descripcion="Curso",
                                    contacto_telefono="   ", contacto_correo=" a@b.mx ", contacto_nombre=None)
        self.assertEqual((visita.contacto_telefono, visita.contacto_correo), ("", "a@b.mx"))

    def test_cliente_portal_no_entra_a_lo_interno(self):
        visita = self.visita()
        self.client.force_login(self.cuenta)
        r = self.client.post(reverse("comercial:solicitud_portal_visita", args=[visita.pk]), {"destino": "oportunidad"})
        self.assertEqual(r.status_code, 403)
