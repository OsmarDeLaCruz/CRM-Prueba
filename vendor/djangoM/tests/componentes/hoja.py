"""Catálogo: hoja de edición por celda (djangom.hoja), con su página y su prueba en Chromium.

La hoja viva está en `viva/` (`hoja.html` no tiene gancho de plantilla y la hoja pide sesión, así que no lleva el
marco del catálogo); la página del catálogo la presenta y enlaza. Usa el modelo de las pruebas del módulo
(`tests.app_prueba.models.Cuenta`, el de tests/hoja_urls.py) sin módulo de permisos: edita quien tiene sesión. El recorrido largo de teclado, conflicto 409, FK con búsqueda
y masivo con Mayús+clic ya está en tests/test_hoja_js.py y no se repite; esto cubre ratón, guardando, error de celda
con su texto, el destello, masivo con teclado, caso largo y teléfono. Doc: docs/componentes/hoja.md.
"""

import os
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.shortcuts import render
from django.urls import path

from djangom.hoja import Columna, Hoja
from tests.app_prueba.models import Cuenta, Estado
from tests.componentes import Pagina
from tests.navegador_util import Retener, congelar_en, movimiento_reducido

TITULO = "Hoja de edición por celda"
RESUMEN = (
    "Tabla que se edita celda por celda como hoja de cálculo: guardando, destello, error junto a la celda y masivo."
)
# El nombre más largo que admite Cuenta.nombre (max_length=60): con 61, Postgres lo rechaza y SQLite no.
LARGO = "Distribuidora de Materiales para Construcción del Bajío S.A."


class HojaCatalogo(Hoja):
    modelo = Cuenta
    titulo = TITULO
    nombre = "hoja_catalogo"
    columnas = [
        Columna("nombre", ancho=20),
        Columna("telefono", solo_lectura=True),
        Columna("cantidad"),
        Columna("saldo", editor="dinero"),
        Columna("estado"),
        Columna("activa"),
    ]
    orden = "nombre"


def pagina(request):
    return render(request, "componentes/hoja.html", {"titulo": TITULO, "resumen": RESUMEN})


urlpatterns = [path("", pagina, name="hoja"), path("viva/", HojaCatalogo.urls())]

ALARGAR = ".dm-hoja-guardado { animation-duration: 8s !important; }"
FONDO = "(el) => getComputedStyle(el).backgroundColor"
CELDA_SALDO = '[data-dm-hoja] tbody tr[data-titulo="Ánfora"] td[data-campo="saldo"]'


class HojaTests(Pagina):
    """Carga limpia, ratón, guardando, error de celda, destello, masivo con teclado, caso largo, teléfono y capturas."""

    componente = "hoja"
    ancho = 1300
    # Chromium anota en la consola el 400 de un valor que no pasa: es a propósito.
    tolerar = (r"Failed to load resource: the server responded with a status of 400",)

    def setUp(self):
        super().setUp()
        self.ana = get_user_model().objects.create_user("ana")
        Cuenta.objects.create(nombre="Ánfora", telefono="3312345678", cantidad=4, saldo=Decimal("100"))
        Cuenta.objects.create(nombre="Bruma", estado=Estado.EN_PROCESO, saldo=Decimal("9876543.21"))
        Cuenta.objects.create(nombre=LARGO, telefono="+52 33 1234 5678", cantidad=999, saldo=Decimal("987654321098.76"))

    def abrir_hoja(self, pagina=None):
        p = self.abrir_pagina("viva/", usuario=self.ana, pagina=pagina)
        return p, self.esperar_listo("[data-dm-hoja]", "hoja/hoja", pagina=p)

    def celda(self, fila, campo):
        return self.pagina.locator(f'[data-dm-hoja] tbody tr[data-titulo="{fila}"] td[data-campo="{campo}"]')

    def esperar(self, js, celda):
        self.pagina.wait_for_function(js, arg=celda.element_handle())

    def test_raton_guardando_y_destello(self):
        p, hoja = self.abrir_hoja()
        saldo = self.celda("Ánfora", "saldo")
        self.assertEqual(self.celda("Ánfora", "telefono").get_attribute("aria-readonly"), "true")
        saldo.click()
        editor = hoja.locator(".dm-hoja-editor")
        self.assertTrue(editor.evaluate("(e) => e === document.activeElement"), "un clic edita")
        editor.fill("250")
        retener = Retener(p, r"/celda/")
        p.keyboard.press("Enter")
        self.assertTrue(retener.esperar(), "el guardado no salió")
        self.assertIn("dm-hoja-guardando", saldo.get_attribute("class"))
        self.assertEqual(saldo.locator(".dm-hoja-valor").evaluate("(v) => getComputedStyle(v).opacity"), "0.6")
        giro = saldo.evaluate("(td) => getComputedStyle(td, '::after').animationName")
        self.assertEqual(giro, "dm-girar")
        # La base (SQLite en memoria compartida con el servidor en vivo) se lee solo con la respuesta ya entregada:
        # consultarla mientras el servidor escribe da «table is locked».
        with p.expect_response(lambda r: "/celda/" in r.url and r.request.method == "POST"):
            retener.soltar()
        self.esperar("(td) => td.dataset.original === '250.00' && td.classList.contains('dm-hoja-guardado')", saldo)
        self.assertEqual(saldo.text_content().strip(), "$250.00")
        self.assertEqual(Cuenta.objects.get(nombre="Ánfora").saldo, Decimal("250"))

    def test_error_de_celda_con_su_texto(self):
        """El error del servidor queda junto a la celda con lo elegido; su texto se ve con foco o con el puntero."""
        p, hoja = self.abrir_hoja()
        estado = self.celda("Ánfora", "estado")
        estado.focus()
        p.keyboard.press("Enter")
        # Un editor reabierto por el error no despliega su lista (en Linux y Windows el primer Escape la cerraría a ella, no a él).
        p.evaluate(
            "() => { window.__listas = 0; HTMLSelectElement.prototype.showPicker = () => { window.__listas++; }; }"
        )
        hoja.locator(".dm-hoja-editor").select_option("cerrada")  # con saldo: el clean del modelo lo niega
        self.esperar("(td) => td.classList.contains('dm-hoja-error')", estado)
        texto = estado.locator(".dm-hoja-error-texto")
        self.assertIn("No se puede cerrar con saldo pendiente.", texto.text_content())
        self.assertTrue(texto.is_visible())
        self.assertEqual(p.evaluate("() => window.__listas"), 0, "el error reabrió la lista")
        p.keyboard.press("Escape")
        self.assertEqual(estado.text_content().strip(), "Abierta")
        self.assertEqual(Cuenta.objects.get(nombre="Ánfora").estado, Estado.ABIERTA)
        # Un valor que no pasa, por teclado: queda lo tecleado y el anillo de error; el puntero encima muestra el texto.
        saldo = self.celda("Bruma", "saldo")
        saldo.focus()
        p.keyboard.type("abc")
        p.keyboard.press("Tab")
        self.esperar("(td) => td.classList.contains('dm-hoja-error')", saldo)
        self.assertIn("2px", saldo.evaluate("(td) => getComputedStyle(td).boxShadow"))
        self.celda("Bruma", "nombre").focus()
        saldo.hover()
        self.assertTrue(saldo.locator(".dm-hoja-error-texto").is_visible())

    def test_masivo_con_teclado(self):
        p, hoja = self.abrir_hoja()
        marca = hoja.locator('tbody tr[data-titulo="Ánfora"] [data-dm-hoja-marca]').first
        self.celda("Ánfora", "nombre").focus()
        p.keyboard.press("Home")
        self.assertTrue(p.evaluate("() => document.activeElement.classList.contains('dm-hoja-marca')"))
        p.keyboard.press("Space")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Shift+Space")
        barra = hoja.locator("[data-dm-hoja-barra]")
        barra.wait_for()
        self.assertEqual(barra.locator("[data-dm-hoja-conteo]").text_content(), "2 filas elegidas")
        self.assertTrue(marca.is_visible())
        barra.locator("[data-dm-hoja-campo]").select_option("activa")
        barra.locator("[data-dm-hoja-valor] select").select_option("no")
        barra.locator("[data-dm-hoja-aplicar]").focus()
        p.keyboard.press("Enter")
        dialogo = p.locator("dialog.dm-confirmar[open]")
        dialogo.wait_for()
        dialogo.locator("[data-dm-confirmar-si]").focus()
        # La vista previa ya respondió; se retiene el POST que aplica para ver que la barra sigue ahí hasta que el
        # servidor responda, y se lee la base solo con la respuesta entregada (SQLite en memoria compartida).
        retener = Retener(p, r"/masivo/")
        p.keyboard.press("Enter")
        self.assertTrue(retener.esperar(), "el cambio masivo no salió")
        self.assertTrue(barra.is_visible(), "la barra se ocultó antes de que el servidor respondiera")
        with p.expect_response(lambda r: "/masivo/" in r.url and r.request.method == "POST"):
            retener.soltar()
        barra.wait_for(state="hidden")
        self.assertEqual(Cuenta.objects.filter(activa=False).count(), 2)

    def test_caso_largo_y_telefono(self):
        self.assertEqual(len(LARGO), Cuenta._meta.get_field("nombre").max_length, "el caso largo es el tope del campo")
        p, _ = self.abrir_hoja()
        # Siete dígitos caben en la columna de dinero por defecto (12 caracteres); lo que no cabe se corta con «…» y
        # lleva el valor completo en title.
        medir = """(td) => ({texto: td.textContent.trim(), cortado: td.scrollWidth > td.clientWidth,
          title: td.getAttribute('title'), puntos: getComputedStyle(td).textOverflow,
          alto: td.getBoundingClientRect().height, fila: td.parentElement.getBoundingClientRect().height})"""
        siete = self.celda("Bruma", "saldo").evaluate(medir)
        self.assertEqual((siete["texto"], siete["cortado"]), ("$9,876,543.21", False))
        for campo, texto in (("saldo", "$987,654,321,098.76"), ("nombre", LARGO)):
            m = self.celda(LARGO, campo).evaluate(medir)
            self.assertEqual(
                (m["texto"], m["cortado"], m["title"], m["puntos"]), (texto, True, texto, "ellipsis"), campo
            )
            self.assertEqual(m["alto"], m["fila"], "la fila no crece con el caso largo")
        self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0)
        for ancho in (320, 390):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p, hoja = self.abrir_hoja()
            self.celda(LARGO, "saldo").click()
            self.assertEqual(hoja.locator(".dm-hoja-editor").count(), 0, (ancho, "en el teléfono no se edita"))
            self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0, ancho)
            self.assertEqual(self.celda(LARGO, "saldo").text_content().strip(), "$987,654,321,098.76")

    def test_movimiento_del_destello(self):
        """`dm-hoja-guardado`: fondo verde que se va. Alargado a 8 s: a media animación el fondo está entre el verde y
        el reposo y la celda no se mueve ni cambia de ancho; con movimiento reducido no hay destello."""
        p, hoja = self.abrir_hoja()
        p.add_style_tag(content=ALARGAR)
        saldo = self.celda("Ánfora", "saldo")
        sel = '[data-dm-hoja] tbody tr[data-titulo="Ánfora"] td[data-campo="saldo"]'
        reposo, antes = saldo.evaluate(FONDO), self.caja(sel)
        # hoja.js quita la clase del destello con un setTimeout de 1.5 s que congelar_en no detiene: en un runner lento la
        # animación desaparecía antes de la lectura. Se retiene ese temporizador y se suelta a mano al final
        # (catálogo, Límites, 2026-11-26).
        p.evaluate(
            """() => { const real = window.setTimeout, retenidos = [];
              window.setTimeout = (f, ms, ...a) => ms === 1500 ? retenidos.push(() => f(...a)) && 0 : real(f, ms, ...a);
              window.__soltarDestello = () => { window.setTimeout = real; retenidos.splice(0).forEach((f) => f()); }; }"""
        )
        saldo.focus()
        p.keyboard.press("Enter")
        hoja.locator(".dm-hoja-editor").fill("300")
        p.keyboard.press("Enter")
        self.esperar("(td) => td.classList.contains('dm-hoja-guardado')", saldo)
        anim = saldo.evaluate(
            "(td) => [getComputedStyle(td).animationName, getComputedStyle(td).animationTimingFunction]"
        )
        self.assertEqual(anim, ["dm-hoja-destello", "ease-out"])
        self.assertEqual(congelar_en(p, CELDA_SALDO, 100), 1, "la celda no tiene su animación")
        inicio = saldo.evaluate(FONDO)
        congelar_en(p, CELDA_SALDO, 900)
        medio = saldo.evaluate(FONDO)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator('[data-dm-hoja] tbody tr[data-titulo="Ánfora"]').screenshot(
                path=os.path.join(carpeta, "hoja-destello-medio.png")
            )
        self.assertNotIn(medio, (inicio, reposo), "el destello no se desvanece poco a poco")
        self.assertEqual(antes["x"], self.caja(sel)["x"])
        self.assertEqual(antes["width"], self.caja(sel)["width"], "la celda cambió de ancho al guardar")
        p.evaluate("() => window.__soltarDestello()")
        self.esperar("(td) => !td.classList.contains('dm-hoja-guardado')", saldo)
        self.assertEqual(saldo.evaluate(FONDO), reposo, "al quitar la clase el fondo vuelve al de reposo")
        movimiento_reducido(p, "reduce")
        bruma = self.celda("Bruma", "cantidad")
        bruma.focus()
        p.keyboard.press("Enter")
        hoja.locator(".dm-hoja-editor").fill("7")
        p.keyboard.press("Enter")
        self.esperar("(td) => td.dataset.original === '7'", bruma)
        self.assertEqual(bruma.evaluate("(td) => getComputedStyle(td).animationName"), "none")

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.abrir_hoja()  # deja la sesión en el contexto
        self.assertEqual(len(self.capturas("viva/")), 3)
