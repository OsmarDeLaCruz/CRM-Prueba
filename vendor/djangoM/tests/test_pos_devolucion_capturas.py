"""Capturas de la pantalla de referencia de devolver una parte, a 320, 390 y 1200 px, en Chromium con Playwright. Corren
con DJANGOM_NAVEGADOR=1 y DJANGOM_CAPTURAS=<carpeta>."""

import os
import uuid
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import override_settings

from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import Caja
from djangom.pruebas.navegador import EnNavegador
from tests.navegador_util import capturar
from tests.pos_base import AJUSTES_POS

CARPETA = os.environ.get("DJANGOM_CAPTURAS", "")
D = Decimal


@skipUnless(CARPETA, "Capturas: DJANGOM_CAPTURAS=<carpeta>")
@override_settings(ROOT_URLCONF="tests.pos_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES_POS)
class Capturas(EnNavegador):
    def setUp(self):
        super().setUp()
        self.ana = get_user_model().objects.create_superuser("ana", password="x")
        tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        publico = Contacto.objects.create(nombre="Público en general")
        tornillo = Producto.objects.create(
            codigo="T-1", nombre="Tornillo con un nombre largo para ver cómo parte", precio=D("100")
        )
        libro = Producto.objects.create(codigo="L-1", nombre="Libro", precio=D("50"), iva="0")
        inventario.entrada(tornillo, tienda, 10, D("60"), usuario=self.ana)
        inventario.entrada(libro, tienda, 10, D("20"), usuario=self.ana)
        caja = Caja.objects.create(nombre="Caja 1", almacen=tienda, cliente=publico)
        turno = pos.abrir_turno(caja, self.ana, "500")
        self.hecha = pos.vender(
            turno, self.ana, [pos.Linea(tornillo, D("3")), pos.Linea(libro, D("2"))], [Recibido("01", D("448"))],
            clave=uuid.uuid4(),
        )  # fmt: skip
        primera = self.hecha.venta.partidas.order_by("orden").first()
        pos.devolver_parcial(self.hecha, self.ana, {primera.pk: D("1")}, "No le quedó", clave=uuid.uuid4())

    def test_capturas(self):
        pk = self.hecha.pk
        for ruta, base in ((f"/pos/ventas/{pk}/devolver-parte/", "devolver-parte"), (f"/pos/ventas/{pk}/", "venta")):
            self.abrir(ruta, self.ana)  # carga limpia, sin errores de JS
            for ancho in (1200, 390, 320):
                capturar(self, ruta, ancho, Path(CARPETA) / f"{base}-{ancho}.png", alto=1100)
