"""Capturas de las pantallas de referencia de la bandeja, en Chromium con Playwright, a 1200, 390 y 320 px.
`DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=<carpeta> uv run python runtests.py tests.test_bandeja_capturas`."""

import os
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import override_settings

from djangom import permisos
from djangom.bandeja import canales, entrada, servicios
from djangom.bandeja.models import Bandeja, Cambio, Conversacion
from djangom.permisos import registro
from djangom.pruebas.navegador import EnNavegador
from tests.bandeja_base import AJUSTES, CanalDoble
from tests.navegador_util import capturar

CARPETA = os.environ.get("DJANGOM_CAPTURAS", "")


@skipUnless(CARPETA, "Capturas: DJANGOM_CAPTURAS=<carpeta>")
@override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/", DJANGOM={**AJUSTES, "BANDEJA_SSE": False})
class Capturas(EnNavegador):
    def setUp(self):
        super().setUp()
        canales.registrar(CanalDoble)
        self.addCleanup(canales.quitar, CanalDoble.slug)
        self.addCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("b_jefe", "Jefe", {"bandeja": "administrar", "contactos": "ver"})
        permisos.sincronizar()
        self.ana = get_user_model().objects.create_superuser("ana", password="x")
        bandeja = Bandeja.objects.create(nombre="Ventas", canal="doble", credencial="doble")
        bandeja.agentes.add(self.ana)
        nombres = [
            "María de los Ángeles Hernández",
            "Pedro",
            "+52 33 1234 5678 con un nombre visible muy largo sin espacios",
        ]
        # Como en producción, donde el procesador de eventos de entrada.py abre la transacción: Postgres niega su
        # select_for_update fuera de una (EnNavegador es un TransactionTestCase, sin transacción alrededor de la prueba).
        for i, nombre in enumerate(nombres):
            with transaction.atomic():
                entrada.aplicar_entrante(bandeja, canales.EntranteNormalizado(
                    id_externo=f"m{i}", id_identidad=f"p{i}", nombre=nombre, cuerpo=f"Hola, quiero informes {i}"
                ))  # fmt: skip
        self.c = Conversacion.objects.first()
        servicios.anotar(self.ana, self.c, "Cliente frecuente: ofrecer el paquete anual.")
        servicios.responder(self.ana, self.c, "Claro, con gusto.")

    def test_capturas(self):
        for ruta, base in (("/bandeja/", "lista"), (f"/bandeja/{self.c.pk}/", "conversacion")):
            self.abrir(ruta, self.ana)  # carga limpia, sin errores de JS
            for ancho in (1200, 390, 320):
                capturar(self, ruta, ancho, Path(CARPETA) / f"{base}-{ancho}.png")

    @override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE": False, "BANDEJA_SONDEO_SEGUNDOS": 1})
    def test_aviso_de_sesion_vencida(self):
        """Aviso de sesión vencida (decisión del usuario, 2026-11-26) a 1200, 390 y 320 px: sin desborde horizontal."""
        pagina = self.abrir(f"/bandeja/{self.c.pk}/", self.ana)
        self.esperar_listo("[data-bandeja-cambios]", "bandeja/bandeja")
        pagina.fill("#dm-bandeja-texto", "Lo que va escribiendo")
        self.contexto.clear_cookies()
        Cambio.anotar(self.c, "mensaje")
        pagina.locator(".dm-bandeja-aviso").get_by_text("Tu sesión venció").wait_for(timeout=8000)
        for ancho in (1200, 390, 320):
            pagina.set_viewport_size({"width": ancho, "height": 900})
            pagina.wait_for_timeout(200)
            self.assertLessEqual(pagina.evaluate("() => document.documentElement.scrollWidth"), ancho)
            pagina.screenshot(path=str(Path(CARPETA) / f"aviso-sesion-{ancho}.png"))
