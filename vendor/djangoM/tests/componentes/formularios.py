"""Catálogo: formularios de djangom.ui (campo, ayuda, error por campo, resumen de errores, borrador de sesión vencida y
un solo envío), con su página y su prueba en Chromium.

Plantilla en tests/templates/componentes/formularios.html; documentación en docs/componentes/formularios.md.
"""

import os

from django import forms
from django.contrib.auth import get_user_model
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from djangom.ui import peor_caso
from djangom.web.middleware import respuesta_sin_sesion
from djangom.web.vistas import errores_de, responder
from tests.componentes import Pagina
from tests.navegador_util import Retener, movimiento_reducido

TITULO = "Formularios"
RESUMEN = (
    "Campo con etiqueta, ayuda y error; resumen de errores con enlaces, borrador si la sesión vence y un solo envío."
)

ESTADO = {"envios": 0}
ETIQUETA_LARGA = "Razón social completa como aparece en la constancia de situación fiscal del SAT"
AYUDA_LARGA = (
    "Escríbela igual que en la constancia, con el régimen de capital al final; si cambió el año pasado, "
    "usa la nueva y avisa a facturación."
)
ERROR_LARGO = "Esta razón social no coincide con la del RFC registrado; revisa la constancia o pide que la actualicen."


class MuestraForm(forms.Form):
    nombre = forms.CharField(label="Nombre", max_length=200, help_text="Como aparece en la factura.")
    correo = forms.EmailField(label="Correo", required=False)
    cantidad = forms.IntegerField(label="Cantidad", min_value=1)
    tipo = forms.ChoiceField(label="Tipo", choices=[("", "Elige…"), ("cliente", "Cliente"), ("proveedor", "Proveedor")])
    prioridad = forms.ChoiceField(
        label="Prioridad",
        choices=[("baja", "Baja"), ("normal", "Normal"), ("alta", "Alta")],
        widget=forms.RadioSelect,
        initial="normal",
    )
    notas = forms.CharField(label="Notas", widget=forms.Textarea, required=False)
    avisar = forms.BooleanField(label="Avisar por correo al guardar", required=False)


class BorradorForm(forms.Form):
    nombre = forms.CharField(label="Nombre")
    clave = forms.CharField(label="Contraseña del portal", widget=forms.PasswordInput, required=False)


class LargoForm(forms.Form):
    razon = forms.CharField(label=ETIQUETA_LARGA, help_text=AYUDA_LARGA)


def pagina(request):
    servidor = request.GET.get("estado") == "servidor"
    con_error = MuestraForm(
        {"nombre": "", "correo": "no-es-correo", "cantidad": "0", "prioridad": "normal"}, prefix="e"
    )
    con_error.is_valid()
    largo = LargoForm({"l-razon": peor_caso.RAZON_SOCIAL}, prefix="l")
    largo.is_valid()
    largo.add_error("razon", ERROR_LARGO)
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "form": MuestraForm(),
        "con_error": con_error,
        "borrador": BorradorForm(prefix="b"),
        "largo": largo,
        "servidor": servidor,
    }
    if servidor:
        contexto["form"] = con_error
    return render(request, "componentes/formularios.html", contexto)


@require_POST
def enviar(request):
    form = MuestraForm(request.POST)
    if not form.is_valid():
        return responder(request, request.path, errores_de(form), ok=False, form=form)
    ESTADO["envios"] += 1
    return responder(request, request.path, f"Guardado «{form.cleaned_data['nombre']}».")


@require_POST
def vencer(request):
    """La sesión venció mientras se escribía: el 401 de djangom.web, con el login de pruebas que vuelve a la página."""
    return respuesta_sin_sesion(request, login_url=reverse("formularios_entrar"))


def entrar(request):
    """Login de mentira: la sesión sigue viva, así que solo vuelve a `next` (una ruta del propio sitio)."""
    siguiente = request.GET.get("next") or ""
    return redirect(siguiente if siguiente.startswith("/") and not siguiente.startswith("//") else "/muestra/c/")


urlpatterns = [
    path("", pagina, name="formularios"),
    path("enviar/", enviar, name="formularios_enviar"),
    path("vencer/", vencer, name="formularios_vencer"),
    path("entrar/", entrar, name="formularios_entrar"),
]

ESTILO = """(sel) => { const c = getComputedStyle(document.querySelector(sel));
  return {borde: c.borderColor, sombra: c.boxShadow, duraciones: c.transitionDuration, cursor: c.cursor,
          letra: c.fontSize, alto: c.height}; }"""
ALARGAR = ".dm-campo input { transition-duration: 2000ms !important; }"
DESBORDE = """(sel) => { const e = document.querySelector(sel), r = e.getBoundingClientRect();
  return {sobra: e.scrollWidth - e.clientWidth, derecha: r.right - document.documentElement.clientWidth,
          pagina: document.documentElement.scrollWidth - innerWidth}; }"""


class FormulariosTests(Pagina):
    """Carga limpia, teclado, errores por campo y resumen, un solo envío, borrador, caso largo, movimiento y capturas."""

    componente = "formularios"
    # El 400 de los errores y el 401 de la sesión vencida son la prueba, no una falla de la página.
    tolerar = (r"Failed to load resource: the server responded with a status of 40[01]",)

    def setUp(self):
        super().setUp()
        ESTADO["envios"] = 0

    def estilo(self, selector, pagina=None):
        return (pagina or self.pagina).evaluate(ESTILO, selector)

    def activo(self, p):
        return p.evaluate("() => document.activeElement.dataset.caso || document.activeElement.id || ''")

    def llenar(self, p):
        p.fill("#id_nombre", "Ferretería La Luz")
        p.fill("#id_cantidad", "3")
        p.select_option("#id_tipo", "cliente")

    def test_estados_presentes_y_contrato(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "error", "deshabilitado", "foco", "borrador", "largo"):
            self.assertIn(estado, estados)
        # La ayuda está ligada al control (Django pone aria-describedby).
        self.assertIn("id_nombre_helptext", p.get_attribute("#id_nombre", "aria-describedby"))
        # Error del servidor: control marcado, su texto ligado y borde de error.
        error = p.locator("[data-estado=error] #id_e-nombre")
        self.assertEqual(error.get_attribute("aria-invalid"), "true")
        self.assertIn("id_e-nombre_error", error.get_attribute("aria-describedby"))
        tinta = p.evaluate("() => getComputedStyle(document.querySelector('.dm-errores')).color")
        self.assertEqual(self.estilo("[data-estado=error] #id_e-nombre")["borde"], tinta)
        # Deshabilitado: sin cursor de texto.
        self.assertEqual(self.estilo("[data-caso=deshabilitado]")["cursor"], "not-allowed")
        # Ningún resumen enfoca en la página principal (eso pasa en ?estado=servidor).
        self.assertEqual(p.locator("[data-dm-resumen-errores]").count(), 0)

    def test_teclado_foco_visible(self):
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        reposo = self.estilo("[data-caso=foco]")
        p.locator("[data-caso=foco-antes]").focus()
        p.keyboard.press("Tab")
        self.assertEqual(self.activo(p), "foco")
        foco = self.estilo("[data-caso=foco]")
        self.assertNotEqual(reposo["borde"], foco["borde"], "el foco no cambia el borde")
        self.assertNotEqual(foco["sombra"], "none", "el foco no lleva anillo")

    def test_errores_por_campo_y_resumen(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=guardar]").click()
        resumen = p.locator("#alta .dm-resumen-errores")
        resumen.wait_for()
        self.assertEqual(resumen.get_attribute("role"), "alert")
        self.assertEqual(p.evaluate("() => document.activeElement.className"), "dm-resumen-errores")
        self.assertIn("Revisa estos 3 datos", resumen.text_content())
        for campo in ("#id_nombre", "#id_cantidad", "#id_tipo"):
            self.assertEqual(p.get_attribute(campo, "aria-invalid"), "true", campo)
            ids = p.get_attribute(campo, "aria-describedby")
            self.assertRegex(ids, r"dm-error-\d+", campo)
        # El ayuda sigue ligada además del error.
        self.assertIn("id_nombre_helptext", p.get_attribute("#id_nombre", "aria-describedby"))
        # El enlace del resumen lleva el foco al campo.
        resumen.locator("a[href='#id_cantidad']").click()
        self.assertEqual(self.activo(p), "id_cantidad")
        # Corregir un campo quita su error y su renglón del resumen.
        p.keyboard.type("4")
        self.assertIsNone(p.get_attribute("#id_cantidad", "aria-invalid"))
        self.assertIn("Revisa estos 2 datos", resumen.text_content())
        self.assertEqual(p.locator("#alta .dm-campo:has(#id_cantidad) [data-dm-error]").count(), 0)
        self.assertEqual(ESTADO["envios"], 0)
        # Con todo bien, Enter guarda y el resumen se va.
        self.llenar(p)
        p.locator("#id_nombre").press("Enter")
        p.locator(".dm-toast").wait_for()
        self.assertEqual(ESTADO["envios"], 1)
        self.assertEqual(p.locator("#alta [data-dm-error]").count(), 0)

    def test_un_solo_envio(self):
        p = self.abrir_pagina()
        self.llenar(p)
        retener = Retener(p, r"/muestra/c/formularios/enviar/")
        p.locator("[data-caso=guardar]").dblclick()
        self.assertTrue(retener.esperar(), "el POST no salió")
        self.assertEqual(p.get_attribute("#alta", "aria-busy"), "true")
        p.evaluate("() => document.querySelector('#alta').requestSubmit()")
        p.wait_for_timeout(100)
        self.assertEqual(len(retener.retenidas), 1, "el doble clic mandó dos POST")
        retener.soltar()
        p.locator(".dm-toast").wait_for()
        p.wait_for_function("() => !document.querySelector('#alta').hasAttribute('aria-busy')")
        self.assertEqual(ESTADO["envios"], 1)

    def test_resumen_del_servidor_recibe_el_foco(self):
        p = self.abrir_pagina("?estado=servidor")
        resumen = p.locator("#alta [data-dm-resumen-errores]")
        self.assertTrue(
            resumen.evaluate("(r) => r === document.activeElement"), "el resumen del servidor no tomó el foco"
        )
        resumen.locator("a").first.click()
        self.assertEqual(self.activo(p), "id_e-nombre")

    def test_borrador_vuelve_tras_la_sesion_vencida(self):
        usuario = get_user_model().objects.create_user("catalogo", password="x")
        p = self.abrir_pagina(usuario=usuario)
        p.fill("#id_b-nombre", "Lo que escribí antes de que venciera")
        p.fill("#id_b-clave", "secreta")
        with p.expect_navigation(url=lambda u: u.endswith("/muestra/c/formularios/"), timeout=10000):
            p.locator("[data-caso=borrador-guardar]").click()
            p.wait_for_function("() => Object.keys(sessionStorage).some((k) => k.startsWith('dm:borrador:'))")
            guardado = p.evaluate(
                "() => Object.entries(sessionStorage).filter(([k]) => k.startsWith('dm:borrador:'))[0][1]"
            )
        self.assertNotIn("secreta", guardado, "la contraseña nunca va al borrador")
        aviso = p.locator(".dm-aviso-borrador")
        aviso.wait_for()
        self.assertIn("Recuperamos lo que escribiste", aviso.text_content())
        self.assertEqual(p.input_value("#id_b-nombre"), "Lo que escribí antes de que venciera")
        self.assertEqual(p.input_value("#id_b-clave"), "")
        self.assertEqual(
            p.evaluate("() => Object.keys(sessionStorage).filter((k) => k.startsWith('dm:borrador:'))"), []
        )

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            self.assertEqual(p.input_value("#id_l-razon"), peor_caso.RAZON_SOCIAL, "el caso largo llega sin su valor")
            for sel in ("[data-estado=largo]", "#id_l-razon", "#alta"):
                medida = p.evaluate(DESBORDE, sel)
                if sel != "#id_l-razon":  # un valor largo se desplaza dentro del control: ahí sobra es lo normal
                    self.assertLessEqual(medida["sobra"], 0, (ancho, sel, "el contenido se sale de su caja"))
                self.assertLessEqual(medida["derecha"], 0.5, (ancho, sel, "la caja se sale de la pantalla"))
                self.assertLessEqual(medida["pagina"], 0, (ancho, sel, "la página se desborda a lo ancho"))
            # Etiqueta, ayuda y error largos se parten en renglones, no se cortan.
            for sel in (
                "[data-estado=largo] label",
                "[data-estado=largo] .dm-ayuda",
                "[data-estado=largo] .dm-errores",
            ):
                self.assertLessEqual(p.evaluate(DESBORDE, sel)["sobra"], 0, (ancho, sel))

    def test_movimiento_a_media_transicion_y_reducido(self):
        """Foco con la transición alargada a 2 s: a media transición el borde está entre reposo y destino, sin moverse."""
        p = self.abrir_pagina()
        sel = "[data-caso=foco]"
        p.locator(sel).scroll_into_view_if_needed()  # que el foco no desplace la página y la medida sea del campo
        reposo, antes = self.estilo(sel), self.caja(sel)
        self.assertTrue(all(d == "0.15s" for d in reposo["duraciones"].split(", ")), reposo)
        alargado = p.add_style_tag(content=ALARGAR)
        p.locator("[data-caso=foco-antes]").focus()
        p.keyboard.press("Tab")
        p.wait_for_timeout(250)
        medio = self.estilo(sel)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator("[data-estado=foco]").screenshot(path=os.path.join(carpeta, "formularios-foco-medio.png"))
        p.wait_for_timeout(2000)
        destino = self.estilo(sel)
        self.assertNotIn(medio["borde"], (reposo["borde"], destino["borde"]), "no hubo transición intermedia")
        self.assertEqual(antes, self.caja(sel), "el foco movió o cambió de tamaño el campo")
        alargado.evaluate("(e) => e.remove()")
        movimiento_reducido(p, "reduce")
        self.assertTrue(all(d == "0s" for d in self.estilo(sel)["duraciones"].split(", ")))

    def test_toque_letra_de_16_y_casilla_de_44(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/formularios/")
            self.assertEqual(self.esperar_arranque(p), [])
            # Safari en iPhone acerca la página con letra de menos de 16 px.
            for sel in ("#id_nombre", "#id_tipo", "#id_notas"):
                self.assertEqual(self.estilo(sel, p)["letra"], "16px", sel)
            self.assertGreaterEqual(self.caja("label:has(> #id_avisar)", p)["height"], 44)
            p.locator("label:has(> #id_avisar)").tap()
            self.assertTrue(p.is_checked("#id_avisar"), "tocar el renglón de la casilla la marca")
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
        self.assertEqual(len(self.capturas("?estado=servidor")), 3)
