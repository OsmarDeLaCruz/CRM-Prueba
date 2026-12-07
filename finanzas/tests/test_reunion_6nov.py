"""Acuerdo de la reunión del 6 de noviembre: el botón «Cerrar periodo» de Comisiones está a la vista. Con el mes en
curso va deshabilitado y dice por qué (la regla no cambió: solo se cierra un mes terminado)."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from nucleo.tests import fabrica
from nucleo.tests.base import Base


class CerrarPeriodo(Base):
    def setUp(self):
        fabrica.razon("COE")

    def test_mes_en_curso_boton_deshabilitado_con_su_explicacion(self):
        self.entrar("direccion")
        r = self.client.get(reverse("finanzas:comisiones"))
        self.assertContains(r, '<button class="dm-btn" type="button" disabled aria-describedby="fi-cierre-nota">Cerrar periodo</button>')
        self.assertContains(r, "Se puede cerrar cuando termine el mes")
        self.assertNotContains(r, reverse("finanzas:comisiones_cerrar"))

    def test_mes_terminado_boton_que_cierra(self):
        self.entrar("direccion")
        anterior = (timezone.localdate().replace(day=1) - timedelta(days=1)).replace(day=1)
        r = self.client.get(reverse("finanzas:comisiones"), {"mes": f"{anterior:%Y-%m}"})
        self.assertContains(r, reverse("finanzas:comisiones_cerrar"))
        self.assertContains(r, 'type="submit" data-confirmar="¿Cerrar')
        r = self.client.post(reverse("finanzas:comisiones_cerrar"), {"periodo": f"{anterior:%Y-%m-%d}"}, follow=True)
        self.assertContains(r, "Cerrado")

    def test_el_mes_en_curso_sigue_sin_poder_cerrarse(self):
        self.entrar("direccion")
        hoy = timezone.localdate().replace(day=1)
        r = self.client.post(reverse("finanzas:comisiones_cerrar"), {"periodo": f"{hoy:%Y-%m-%d}"}, follow=True)
        self.assertContains(r, "Solo se cierra un mes que ya terminó")

    def test_ventas_no_ve_el_cierre(self):
        self.entrar("ventas")
        self.assertNotContains(self.client.get(reverse("finanzas:comisiones")), "Cerrar periodo")
