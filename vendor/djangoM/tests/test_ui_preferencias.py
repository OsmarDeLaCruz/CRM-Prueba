"""Preferencias de la persona con vencimiento (T2-15, Creativo 2f73608, hatch-crm crm/vista_lista.py)."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase
from django.utils import timezone

from djangom.ui.models import Preferencia
from djangom.ui.preferencias import fijar_preferencia, olvidar_preferencia, preferencia


class PreferenciasTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.ana = User.objects.create_user("ana", password="x")
        self.beto = User.objects.create_user("beto", password="x")
        self.request = RequestFactory().get("/")
        self.request.user = self.ana

    def test_sin_guardar_da_el_defecto(self):
        self.assertEqual(preferencia(self.request, "contactos.vista", "tabla"), "tabla")

    def test_fijar_y_leer_por_request_o_usuario(self):
        fijar_preferencia(self.request, "contactos.vista", {"modo": "tarjetas", "por_pagina": 25})
        self.assertEqual(preferencia(self.ana, "contactos.vista"), {"modo": "tarjetas", "por_pagina": 25})
        self.assertIsNone(preferencia(self.beto, "contactos.vista"), "la preferencia es de cada persona")

    def test_fijar_otra_vez_reescribe_la_misma_fila(self):
        fijar_preferencia(self.ana, "contactos.vista", "tabla")
        fijar_preferencia(self.ana, "contactos.vista", "tarjetas")
        self.assertEqual(Preferencia.objects.filter(usuario=self.ana).count(), 1)
        self.assertEqual(preferencia(self.ana, "contactos.vista"), "tarjetas")

    def test_vencida_es_como_si_no_existiera(self):
        fijar_preferencia(self.ana, "aviso.cfdi", "pospuesto", vence=timedelta(days=7))
        self.assertEqual(preferencia(self.ana, "aviso.cfdi", "ver"), "pospuesto")
        Preferencia.objects.filter(clave="aviso.cfdi").update(vence=timezone.now() - timedelta(seconds=1))
        self.assertEqual(preferencia(self.ana, "aviso.cfdi", "ver"), "ver")
        fijar_preferencia(self.ana, "aviso.cfdi", "otra vez", vence=timezone.now() + timedelta(hours=1))
        self.assertEqual(preferencia(self.ana, "aviso.cfdi"), "otra vez")
        self.assertEqual(Preferencia.objects.filter(usuario=self.ana).count(), 1)

    def test_valores_falsos_se_conservan(self):
        fijar_preferencia(self.ana, "panel.abierto", False)
        fijar_preferencia(self.ana, "lista.pagina", 0)
        self.assertIs(preferencia(self.ana, "panel.abierto", True), False)
        self.assertEqual(preferencia(self.ana, "lista.pagina", 1), 0)

    def test_olvidar_vuelve_al_defecto(self):
        fijar_preferencia(self.ana, "contactos.vista", "tarjetas")
        olvidar_preferencia(self.ana, "contactos.vista")
        self.assertEqual(preferencia(self.ana, "contactos.vista", "tabla"), "tabla")

    def test_sin_sesion_no_guarda_ni_falla(self):
        anonimo = RequestFactory().get("/")
        anonimo.user = AnonymousUser()
        self.assertIsNone(fijar_preferencia(anonimo, "contactos.vista", "tarjetas"))
        self.assertEqual(preferencia(anonimo, "contactos.vista", "tabla"), "tabla")
        self.assertFalse(Preferencia.objects.exists())

    def test_la_base_no_admite_dos_filas_por_clave(self):
        fijar_preferencia(self.ana, "contactos.vista", "tabla")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Preferencia.objects.create(usuario=self.ana, clave="contactos.vista", valor="tarjetas")
