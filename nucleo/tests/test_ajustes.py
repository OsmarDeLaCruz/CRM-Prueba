"""Permisos por cuenta encima del rol (nucleo.ajustes): quitar y dar, efecto en vistas, menú y paleta, bitácora y
autoprotección."""

import io
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from djangom import permisos
from djangom.auditoria import historial

from comercial.models import Cotizacion
from nucleo import ajustes, roles
from nucleo.models import AjustePermisos
from nucleo.roles import bandera, puede_accion

from .base import Base


def datos(cuenta, modulos=None, banderas=None) -> dict:
    """Lo que manda la pantalla: lo vigente de la cuenta con los cambios de `modulos` y `banderas`."""
    salida = {}
    for f in ajustes.filas(cuenta):
        letras = (modulos or {}).get(f["clave"], f["vigente"])
        if letras:
            salida[f"m-{f['clave']}"] = list(letras)
    for b in ajustes.filas_banderas(cuenta):
        if (banderas or {}).get(b["clave"], b["activa"]):
            salida[f"b-{b['clave']}"] = "1"
    return salida


def recargar(cuenta):
    return get_user_model().objects.get(pk=cuenta.pk)


class Ajustes(Base):
    def setUp(self):
        self.direccion = self.entrar("direccion")

    def guardar(self, cuenta, **cambios):
        return self.client.post(reverse("configuracion:usuario_permisos", args=[cuenta.pk]), datos(cuenta, **cambios),
                                follow=True)

    def test_quitar_cotizaciones_a_ventas(self):
        ventas = self.usuario("ventas")
        self.assertContains(self.client.get(reverse("configuracion:usuario_editar", args=[ventas.pk])),
                            "Permisos de este usuario")
        self.assertContains(self.guardar(ventas, modulos={"cotizaciones": ""}), "Se guardaron los permisos")
        self.assertEqual(AjustePermisos.objects.get(usuario=ventas).modulos, {"cotizaciones": ""})
        self.client.force_login(ventas)
        self.assertEqual(self.client.get(reverse("comercial:cotizaciones")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("comercial:crm")), reverse("comercial:cotizaciones") + '"')
        self.assertFalse(puede_accion(recargar(ventas), "cotizaciones", "ver"))

    def test_quitar_crear_sin_quitar_ver(self):
        ventas = self.usuario("ventas")
        self.guardar(ventas, modulos={"clientes": "V"})
        cuenta = ajustes.aplicar(recargar(ventas))
        self.assertTrue(permisos.puede(cuenta, "clientes.ver"))
        self.assertFalse(permisos.puede(cuenta, "clientes.editar"))
        self.assertFalse(puede_accion(cuenta, "clientes", "crear"))

    def test_quitar_ordenes_a_taller_y_dar_cotizaciones(self):
        taller = self.usuario("taller")
        self.guardar(taller, modulos={"ordenes_trabajo": "", "cotizaciones": "V"})
        self.client.force_login(taller)
        self.assertEqual(self.client.get(reverse("operacion:ordenes_trabajo")).status_code, 403)
        respuesta = self.client.get(reverse("comercial:cotizaciones"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, reverse("comercial:cotizaciones"))
        self.assertNotContains(respuesta, reverse("operacion:ordenes_trabajo"))

    def test_vendedor_sin_forecast(self):
        ventas = self.usuario("ventas")
        self.guardar(ventas, banderas={"ver_forecast": False})
        self.assertFalse(bandera(recargar(ventas), "ver_forecast"))
        self.client.force_login(ventas)
        self.assertEqual(self.client.get(reverse("comercial:forecast")).status_code, 403)
        respuesta = self.client.get(reverse("comercial:crm"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, reverse("comercial:forecast"))

    def test_bitacora(self):
        ventas = self.usuario("ventas")
        self.guardar(ventas, modulos={"cotizaciones": ""}, banderas={"forecast_completo": True})
        registro = historial(AjustePermisos.objects.get(usuario=ventas)).get()
        self.assertEqual(registro.usuario, self.direccion)
        self.assertEqual(registro.cambios["Cotizaciones"], ["Ver, crear y editar", "Ninguno"])
        self.assertEqual(registro.cambios["Forecast de todos los vendedores"], ["No", "Sí"])
        self.assertContains(self.client.get(reverse("configuracion:usuario_editar", args=[ventas.pk])),
                            "Cambios de permisos")

    def test_cambiar_rol_borra_ajustes(self):
        ventas = self.usuario("ventas")
        self.guardar(ventas, modulos={"cotizaciones": ""})
        self.client.post(reverse("configuracion:usuario_editar", args=[ventas.pk]),
                         {"nombre": "Ven", "correo": ventas.username, "rol": "compras"})
        self.assertEqual(AjustePermisos.objects.get(usuario=ventas).modulos, {})

    def test_formulario_rancio_no_revierte_un_cambio_de_rol(self):
        """Se abrió el formulario cuando era Ventas; mientras, otro administrador la pasó a Compras."""
        ventas = self.usuario("ventas")
        url = reverse("configuracion:usuario_editar", args=[ventas.pk])
        self.assertContains(self.client.get(url), 'name="rol_visto" value="ventas"')
        permisos.asignar_rol(ventas, "compras")
        respuesta = self.client.post(url, {"nombre": "Ven", "correo": ventas.username, "rol": "ventas",
                                           "rol_visto": "ventas"})
        self.assertContains(respuesta, "mientras editabas")
        self.assertEqual(permisos.rol_de_cuenta(recargar(ventas)).clave, "compras")

    def test_direccion_no_se_ajusta(self):
        otra = self.usuario("direccion", "otra@prueba.mx")
        self.assertNotContains(self.client.get(reverse("configuracion:usuario_editar", args=[otra.pk])),
                               "Guardar permisos")
        self.assertContains(self.guardar(otra), "se le cambia el rol")
        self.assertFalse(AjustePermisos.objects.exists())

    def test_sin_usuarios_editar_no_ajusta(self):
        ventas = self.usuario("ventas")
        self.client.force_login(self.usuario("compras"))
        respuesta = self.client.post(reverse("configuracion:usuario_permisos", args=[ventas.pk]), datos(ventas))
        self.assertEqual(respuesta.status_code, 403)

    def test_no_escala_lo_que_no_tiene(self):
        """Administración tiene Configuración con ver y editar, sin crear: no puede darlo."""
        admin = self.usuario("administracion")
        ventas = self.usuario("ventas")
        self.client.force_login(admin)
        self.assertContains(self.guardar(ventas, modulos={"configuracion": "VCE"}), "No puedes dar «crear»")
        self.assertFalse(AjustePermisos.objects.filter(usuario=ventas).exists())
        self.assertContains(self.guardar(ventas, modulos={"configuracion": "V"}), "Se guardaron los permisos")


class Autoproteccion(Base):
    def test_no_se_quita_usuarios_a_si_mismo(self):
        admin = self.entrar("administracion")
        respuesta = self.client.post(reverse("configuracion:usuario_permisos", args=[admin.pk]),
                                     datos(admin, modulos={"usuarios": "V"}), follow=True)
        self.assertContains(respuesta, "Tus propios permisos los ajusta un administrador")
        self.assertFalse(AjustePermisos.objects.filter(usuario=admin).exclude(modulos={}).exists())
        self.assertTrue(permisos.puede(ajustes.aplicar(recargar(admin)), "usuarios.editar"))

    def test_no_se_devuelve_lo_que_le_quitaron(self):
        """Consejo 2026-11-03: Dirección le quita Cotizaciones a Administración; Administración no se lo devuelve sola."""
        admin = self.usuario("administracion")
        direccion = self.usuario("direccion", "dir2@prueba.mx")
        ajustes.guardar(admin, {**{f["clave"]: f["vigente"] for f in ajustes.filas(admin)}, "cotizaciones": ""}, {},
                        direccion)  # fmt: skip
        admin = recargar(admin)
        with self.assertRaisesMessage(ajustes.AjusteInvalido, "Tus propios permisos"):
            ajustes.guardar(admin, {**{f["clave"]: f["vigente"] for f in ajustes.filas(admin)}, "cotizaciones": "VCE"},
                            {}, admin)  # fmt: skip
        self.assertFalse(puede_accion(ajustes.aplicar(recargar(admin)), "cotizaciones", "ver"))

    def test_no_devuelve_a_otro_al_rol_lo_que_el_no_tiene(self):
        """Consejo 2026-11-03: Dirección le quita «Ve el forecast» a un vendedor y a Administración; Administración no
        puede devolvérselo al vendedor regresándolo al valor de su rol (antes no se validaba lo que igualaba al rol)."""
        direccion = self.usuario("direccion", "dir3@prueba.mx")
        admin, ventas = self.usuario("administracion"), self.usuario("ventas")
        for cuenta in (admin, ventas):
            ajustes.guardar(cuenta, {f["clave"]: f["vigente"] for f in ajustes.filas(cuenta)}, {"ver_forecast": False},
                            direccion)  # fmt: skip
        admin, ventas = recargar(admin), recargar(ventas)
        self.assertTrue(roles.bandera_de_rol(ventas, "ver_forecast"))
        modulos = {f["clave"]: f["vigente"] for f in ajustes.filas(ventas)}
        with self.assertRaisesMessage(ajustes.AjusteInvalido, "No puedes dar"):
            ajustes.guardar(ventas, modulos, {"ver_forecast": True}, admin)
        self.assertFalse(bandera(ajustes.aplicar(recargar(ventas)), "ver_forecast"))

    def test_siempre_queda_quien_administre(self):
        """Sin Dirección activa, la única cuenta con usuarios.editar no puede perderlo."""
        unica = self.usuario("administracion")
        ida = self.usuario("direccion")
        ida.is_active = False
        ida.save()
        # Quien guarda es un administrador (la regla probada es la del último que queda, no la de escalar).
        with mock.patch.object(ajustes.permisos, "es_admin", return_value=True), \
                self.assertRaisesMessage(ajustes.AjusteInvalido, "Nadie más podría administrar"):
            ajustes.guardar(unica, {**{f["clave"]: f["vigente"] for f in ajustes.filas(unica)}, "usuarios": "V"}, {
                b["clave"]: b["activa"] for b in ajustes.filas_banderas(unica)}, ida)
        self.assertFalse(AjustePermisos.objects.filter(usuario=unica).exclude(modulos={}).exists())


class ConDemo(Base):
    @classmethod
    def setUpTestData(cls):
        call_command("sembrar_demo", stdout=io.StringIO())

    def test_paleta_respeta_el_ajuste(self):
        vendedor = get_user_model().objects.get(email="vendedor1@demo.coebsa.mx")
        propia = Cotizacion.objects.filter(venta__vendedor=vendedor).first()
        self.client.force_login(vendedor)
        buscar = reverse("djangom_paleta:buscar")
        grupos = {g["clave"] for g in self.client.get(buscar, {"q": propia.folio}).json()["grupos"]}
        self.assertIn("cotizaciones", grupos)
        AjustePermisos.objects.create(usuario=vendedor, modulos={"cotizaciones": ""})
        grupos = {g["clave"] for g in self.client.get(buscar, {"q": propia.folio}).json()["grupos"]}
        self.assertNotIn("cotizaciones", grupos)

    def test_forecast_completo_por_cuenta(self):
        vendedor = get_user_model().objects.get(email="vendedor1@demo.coebsa.mx")
        self.client.force_login(vendedor)
        solo_suyas = self.client.get(reverse("comercial:forecast")).context["resumen"].oportunidades
        AjustePermisos.objects.create(usuario=vendedor, banderas={"forecast_completo": True})
        respuesta = self.client.get(reverse("comercial:forecast"))
        self.assertTrue(respuesta.context["completo"])
        self.assertGreater(respuesta.context["resumen"].oportunidades, solo_suyas)
