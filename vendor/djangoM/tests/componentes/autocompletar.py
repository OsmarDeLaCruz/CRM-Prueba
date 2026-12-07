"""Catálogo: combobox de autocompletar de djangom.ui (`autocompletar.js`, widget `djangom.ui.widgets.Autocompletar`),
con su página y su prueba en Chromium. La plantilla, en tests/templates/componentes/autocompletar.html; la
documentación, en docs/componentes/autocompletar.md.
"""

import os
import unicodedata
from urllib.parse import parse_qs, urlsplit

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse_lazy
from django.views.decorators.http import require_POST

from djangom.ui import peor_caso
from djangom.ui.widgets import Autocompletar
from tests.componentes import Pagina
from tests.navegador_util import Retener

TITULO = "Autocompletar"
RESUMEN = (
    "Campo que busca en el servidor y guarda el id elegido: teclado completo, alta al vuelo, sin resultados y error."
)

CLIENTES = [
    (1, "Ferretería del Centro", "Guadalajara"),
    (2, "Constructora Álamo", "Zapopan"),
    (3, "Servicios Integrales Lerma", "Toluca"),
    (4, "Transportes Pino", "Monterrey"),
    (5, "Distribuidora Ocote", "Puebla"),
    (6, "Cafetería La Esquina", "Querétaro"),
    (7, "Carpintería Hermanos Ruiz", "León"),
]
OPCIONES = [(i, n) for i, n, _ in CLIENTES]
ESTADO: dict = {"recibido": None}
NUEVOS: list[tuple[int, str, str]] = []  # los que da de alta «Agregar» en la página; setUp los vacía
PERMISO_ALTA = "auth.add_group"  # de pruebas: en un CRM es el permiso de la acción de alta (contactos.crear)


def _clave(texto: str) -> str:
    sin_acentos = unicodedata.normalize("NFD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_acentos.lower().split())


class Formulario(forms.Form):
    cliente = forms.ChoiceField(
        choices=OPCIONES, required=False, widget=Autocompletar(reverse_lazy("autocompletar_buscar"))
    )
    con_valor = forms.ChoiceField(
        choices=OPCIONES, required=False, widget=Autocompletar(reverse_lazy("autocompletar_buscar"))
    )
    bloqueado = forms.ChoiceField(
        choices=OPCIONES,
        required=False,
        widget=Autocompletar(reverse_lazy("autocompletar_buscar"), attrs={"disabled": True}),
    )
    caido = forms.ChoiceField(
        choices=OPCIONES, required=False, widget=Autocompletar(reverse_lazy("autocompletar_caido"))
    )
    largo = forms.ChoiceField(choices=[], required=False, widget=Autocompletar(reverse_lazy("autocompletar_largo")))
    con_alta = forms.ChoiceField(
        choices=[],
        required=False,
        widget=Autocompletar(reverse_lazy("autocompletar_buscar"), crear=reverse_lazy("autocompletar_crear")),
    )


def pagina(request):
    form = Formulario(initial={"con_valor": 3})
    return render(
        request,
        "componentes/autocompletar.html",
        {"titulo": TITULO, "resumen": RESUMEN, "form": form, "recibido": request.session.pop("cat_ac", None)},
    )


def buscar(request):
    q = _clave(request.GET.get("q", ""))
    hallados = [{"id": i, "nombre": n, "detalle": d} for i, n, d in CLIENTES + NUEVOS if q in _clave(n)]
    return JsonResponse({"resultados": hallados[:5], "mas": len(hallados) > 5})


def caido(request):
    return JsonResponse({"error": "La búsqueda no está disponible. Inténtalo en un momento."}, status=503)


def largo(request):
    resultados = [
        {"id": 1, "nombre": peor_caso.RAZON_SOCIAL, "detalle": peor_caso.DIRECCION},
        {"id": 2, "nombre": peor_caso.NOMBRE, "detalle": peor_caso.CORREO},
        {"id": 3, "nombre": peor_caso.FOLIO, "detalle": peor_caso.TELEFONOS},
    ]
    return JsonResponse({"resultados": resultados, "mas": True})


@require_POST
def crear(request):
    """El alta de «Agregar». Escribe, así que exige permiso; en un CRM es una acción del catálogo
    (`acciones.ejecutar("contactos.crear", …)`), que trae permiso, auditoría y paridad con los agentes. Si ya hay uno
    con ese nombre (sin acentos ni mayúsculas) lo devuelve en vez de duplicarlo."""
    if not request.user.has_perm(PERMISO_ALTA):
        return JsonResponse({"error": "No tienes permiso para agregar clientes."}, status=403)
    nombre = " ".join(request.POST.get("nombre", "").split())[:120]
    if not nombre:
        return JsonResponse({"error": "Escribe el nombre del cliente."}, status=400)
    existente = next((c for c in CLIENTES + NUEVOS if _clave(c[1]) == _clave(nombre)), None)
    if existente is None:
        existente = (100 + len(NUEVOS), nombre, "Nuevo")
        NUEVOS.append(existente)
    return JsonResponse({"id": existente[0], "nombre": existente[1], "detalle": existente[2]})


@require_POST
def enviar(request):
    ESTADO["recibido"] = request.POST.get("cliente")
    request.session["cat_ac"] = ESTADO["recibido"]
    return redirect("autocompletar")


urlpatterns = [
    path("", pagina, name="autocompletar"),
    path("buscar/", buscar, name="autocompletar_buscar"),
    path("caido/", caido, name="autocompletar_caido"),
    path("largo/", largo, name="autocompletar_largo"),
    path("crear/", crear, name="autocompletar_crear"),
    path("enviar/", enviar, name="autocompletar_enviar"),
]

ALTA = "#id_con_alta"
ALTA_LISTA = "#id_con_alta_lista"
ALTA_OCULTO = "#id_con_alta_valor"

CAMPO = "#id_cliente"
LISTA = "#id_cliente_lista"
OCULTO = "#id_cliente_valor"


class AutocompletarTests(Pagina):
    """Teclado completo, ratón, toque, sin resultados, error del servidor y de red, respuestas fuera de orden,
    reinicio del form, deshabilitado, caso largo y capturas."""

    componente = "autocompletar"
    # El 503 de la búsqueda caída y la red cortada a propósito.
    tolerar = (r"503", r"403", r"Failed to load resource", r"ERR_FAILED")

    def setUp(self):
        super().setUp()
        ESTADO["recibido"] = None
        NUEVOS.clear()

    def con_permiso(self):
        usuario = get_user_model().objects.create_user("alta", password="x")
        app, codigo = PERMISO_ALTA.split(".")
        usuario.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codigo))
        return usuario

    def opciones(self, lista=LISTA):
        return self.pagina.eval_on_selector_all(f"{lista} [role=option]", "(os) => os.map((o) => o.textContent.trim())")

    def escribir(self, texto, campo=CAMPO, lista=LISTA):
        p = self.pagina
        p.locator(campo).fill("")
        q = texto.strip()
        # Con el runner lento pasan más de 250 ms entre teclas y se pinta la lista de «c», «ca»…: se espera la
        # respuesta de lo escrito completo y que la lista ya muestre lo que esa respuesta trajo.
        with p.expect_response(lambda r: parse_qs(urlsplit(r.url).query).get("q") == [q]) as respuesta:
            p.locator(campo).press_sequentially(texto)
        try:
            primero = respuesta.value.json()["resultados"][0]["nombre"]
        except (ValueError, KeyError, IndexError):  # un error del servidor o sin resultados: solo la lista visible
            primero = ""
        p.wait_for_function(
            """([lista, primero]) => { const l = document.querySelector(lista);
              const o = l.querySelector('[role=option]');
              return !l.hidden && (!primero || (o && o.textContent.includes(primero))); }""",
            arg=[lista, primero],
        )

    def alta(self, texto):
        """Escribe en el campo con alta y espera a que se pinte la respuesta de lo escrito (no la lista anterior)."""
        p = self.pagina
        p.locator(ALTA).fill("")
        q = texto.strip()
        with p.expect_response(lambda r: "/buscar/" in r.url and parse_qs(urlsplit(r.url).query).get("q") == [q]):
            p.locator(ALTA).press_sequentially(texto)
        p.wait_for_selector(f"{ALTA_LISTA}:not([hidden])")
        p.wait_for_timeout(100)

    def test_arranque_y_aria(self):
        p = self.abrir_pagina()
        self.assertIn("ui/autocompletar", p.get_attribute("html", "data-dm-listo"))
        campo = p.locator(CAMPO)
        self.assertEqual(
            [campo.get_attribute(a) for a in ("role", "aria-autocomplete", "aria-expanded", "aria-controls")],
            ["combobox", "list", "false", "id_cliente_lista"],
        )
        # Con valor inicial: el texto del elegido y el id en el hidden.
        self.assertEqual(p.input_value("#id_con_valor"), "Servicios Integrales Lerma")
        self.assertEqual(p.input_value("#id_con_valor_valor"), "3")

    def test_teclado_completo(self):
        p = self.abrir_pagina()
        self.escribir("ca")
        nombres = p.eval_on_selector_all(
            f"{LISTA} [role=option] > span:first-child", "(s) => s.map((e) => e.textContent)"
        )
        self.assertEqual(nombres, ["Cafetería La Esquina", "Carpintería Hermanos Ruiz"])
        self.assertEqual(p.locator(CAMPO).get_attribute("aria-expanded"), "true")
        self.assertEqual(p.inner_text("[data-dm-autocompletar-estado]"), "2 resultados.")
        # Flechas: abajo marca la primera, vuelve a dar la vuelta; el foco no deja el campo.
        p.keyboard.press("ArrowDown")
        activa = p.locator(CAMPO).get_attribute("aria-activedescendant")
        self.assertEqual(p.get_attribute(f"#{activa}", "aria-selected"), "true")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("ArrowDown")
        self.assertEqual(p.locator(CAMPO).get_attribute("aria-activedescendant"), activa, "no dio la vuelta")
        p.keyboard.press("ArrowUp")
        self.assertEqual(p.evaluate("() => document.activeElement.id"), "id_cliente")
        # Enter elige la segunda y no envía el form.
        p.keyboard.press("Enter")
        self.assertEqual(p.input_value(CAMPO), "Carpintería Hermanos Ruiz")
        self.assertEqual(p.input_value(OCULTO), "7")
        self.assertTrue(p.is_hidden(LISTA))
        self.assertTrue(p.url.endswith("/muestra/c/autocompletar/"), "Enter envió el form")
        self.assertIsNone(ESTADO["recibido"])
        # Escribir de nuevo borra el id: lo escrito sin elegir no cuenta como elegido.
        p.keyboard.type("x")
        self.assertEqual(p.input_value(OCULTO), "")
        # Esc cierra la lista; Tab sale sin elegir.
        self.escribir("ferr")
        p.keyboard.press("Escape")
        self.assertTrue(p.is_hidden(LISTA))
        self.assertEqual(p.locator(CAMPO).get_attribute("aria-expanded"), "false")
        p.keyboard.press("ArrowDown")  # con la lista cerrada, la flecha vuelve a buscar
        p.wait_for_selector(f"{LISTA}:not([hidden])")
        p.keyboard.press("Tab")
        self.assertTrue(p.is_hidden(LISTA))
        self.assertEqual(p.input_value(OCULTO), "")

    def test_raton_elige_y_envia(self):
        p = self.abrir_pagina()
        self.escribir("pino")
        p.locator(f"{LISTA} [role=option]").first.click()
        self.assertEqual(p.input_value(OCULTO), "4")
        self.assertEqual(
            p.evaluate("() => document.activeElement.id"), "id_cliente", "el clic le quitó el foco al campo"
        )
        p.locator("[data-caso=form] [type=submit]").click()
        p.locator("[data-caso=recibido]").wait_for()
        self.assertEqual(ESTADO["recibido"], "4")

    def test_reiniciar_devuelve_el_valor_inicial(self):
        p = self.abrir_pagina()
        self.escribir("ocote", campo="#id_con_valor", lista="#id_con_valor_lista")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        self.assertEqual(p.input_value("#id_con_valor_valor"), "5")
        p.click("[data-caso=reiniciar]")
        self.assertEqual(p.input_value("#id_con_valor"), "Servicios Integrales Lerma")
        self.assertEqual(p.input_value("#id_con_valor_valor"), "3")

    def test_sin_resultados(self):
        p = self.abrir_pagina()
        self.escribir("zzz")
        self.assertEqual(p.inner_text(f"{LISTA} .dm-autocompletar-vacio"), "Sin resultados.")
        self.assertEqual(self.opciones(), [])
        self.assertEqual(p.inner_text("[data-dm-autocompletar-estado]"), "Sin resultados.")
        p.keyboard.press("Enter")  # sin opciones Enter no elige ni envía
        self.assertTrue(p.url.endswith("/muestra/c/autocompletar/"))
        self.assertEqual(p.locator(".dm-autocompletar-crear").count(), 0, "sin crear= no hay «Agregar»")

    def test_alt_flecha_abre_y_cierra(self):
        """Alt+↓ abre la lista aun con el campo vacío y sin mover la opción activa; Alt+↑ la cierra (Creativo)."""
        p = self.abrir_pagina()
        p.locator(CAMPO).focus()
        p.keyboard.press("Alt+ArrowDown")
        p.wait_for_selector(f"{LISTA}:not([hidden])")
        self.assertEqual(len(self.opciones()), 5)
        self.assertIsNone(p.locator(CAMPO).get_attribute("aria-activedescendant"))
        p.keyboard.press("ArrowDown")
        self.assertIsNotNone(p.locator(CAMPO).get_attribute("aria-activedescendant"))
        p.keyboard.press("Alt+ArrowUp")
        self.assertTrue(p.is_hidden(LISTA))
        self.assertEqual(p.input_value(OCULTO), "")

    def test_agregar_al_vuelo_con_teclado(self):
        p = self.abrir_pagina(usuario=self.con_permiso())
        self.alta("Herrería  San Juan")
        self.assertEqual(self.opciones(ALTA_LISTA), ["Agregar «Herrería San Juan»"])
        self.assertEqual(p.locator(f"{ALTA_LISTA} .dm-autocompletar-vacio").count(), 0)
        estado = p.locator(ALTA).locator("xpath=..").locator("[data-dm-autocompletar-estado]")
        self.assertEqual(estado.inner_text(), "Sin resultados. Puedes agregar «Herrería San Juan».")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        p.wait_for_function(f"() => document.querySelector('{ALTA_OCULTO}').value === '100'")
        self.assertEqual(p.input_value(ALTA), "Herrería San Juan")
        self.assertTrue(p.is_hidden(ALTA_LISTA))
        self.assertEqual(estado.inner_text(), "Elegido: Herrería San Juan.")
        self.assertTrue(p.url.endswith("/muestra/c/autocompletar/"), "Enter envió el form")
        self.assertEqual(NUEVOS, [(100, "Herrería San Juan", "Nuevo")])
        # Ya existe: escrito sin acento ni mayúsculas se encuentra y no se ofrece de nuevo.
        self.alta("herreria san juan")
        self.assertEqual(self.opciones(ALTA_LISTA), ["Herrería San JuanNuevo"])

    def test_agregar_solo_sin_coincidencia_exacta(self):
        p = self.abrir_pagina(usuario=self.con_permiso())
        self.alta("ferr")
        self.assertEqual(self.opciones(ALTA_LISTA)[-1], "Agregar «ferr»")
        self.assertEqual(len(self.opciones(ALTA_LISTA)), 2)
        self.alta("ferreteria DEL centro")
        self.assertEqual(p.locator(f"{ALTA_LISTA} .dm-autocompletar-crear").count(), 0)
        # Con el ratón: la opción de alta es una opción más y no le quita el foco al campo.
        self.alta("Taller Ocho")
        p.locator(f"{ALTA_LISTA} .dm-autocompletar-crear").click()
        p.wait_for_function(f"() => document.querySelector('{ALTA_OCULTO}').value === '100'")
        self.assertEqual(p.evaluate("() => document.activeElement.id"), "id_con_alta")

    def test_alta_sin_permiso_muestra_el_error(self):
        """La vista de alta exige permiso: sin él responde 403 y el mensaje se ve en la lista; nada queda elegido."""
        p = self.abrir_pagina()
        self.alta("Taller Nueve")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        aviso = p.locator(f"{ALTA_LISTA} .dm-autocompletar-vacio[data-tono=error]")
        aviso.wait_for()
        self.assertEqual(aviso.inner_text(), "No tienes permiso para agregar clientes.")
        self.assertEqual(p.input_value(ALTA_OCULTO), "")
        self.assertEqual(NUEVOS, [])

    def test_alta_sin_red_y_doble_enter(self):
        p = self.abrir_pagina(usuario=self.con_permiso())
        retener = Retener(p, r"/autocompletar/crear/$")
        self.alta("Taller Diez")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        self.assertTrue(retener.esperar())
        self.assertEqual(self.opciones(ALTA_LISTA), ["Agregando «Taller Diez»…"])
        p.keyboard.press("Enter")  # el segundo Enter no manda otra alta
        p.wait_for_timeout(200)
        self.assertEqual(len(retener.retenidas), 1)
        retener.soltar()
        p.wait_for_function(f"() => document.querySelector('{ALTA_OCULTO}').value === '100'")
        self.assertEqual(len(NUEVOS), 1)
        # Sin red: el error de alta se ve en la lista y nada queda elegido.
        p.route("**/autocompletar/crear/", lambda ruta: ruta.abort())
        self.alta("Taller Once")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        p.locator(f"{ALTA_LISTA} [data-tono=error]").wait_for()
        self.assertEqual(p.input_value(ALTA_OCULTO), "")

    def test_alta_que_responde_sin_id_es_error(self):
        """Consejo 0.14.0, 2026-11-25: un 200 sin `id` dejaba la opción en «Agregando…» con aria-disabled para siempre;
        ahora cuenta como error y se ve en la lista."""
        p = self.abrir_pagina(usuario=self.con_permiso())
        p.route("**/autocompletar/crear/", lambda ruta: ruta.fulfill(status=200, json={}))
        self.alta("Taller Doce")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        aviso = p.locator(f"{ALTA_LISTA} [data-tono=error]")
        aviso.wait_for()
        self.assertEqual(aviso.inner_text(), "No se pudo agregar «Taller Doce».")
        self.assertEqual(p.locator(f"{ALTA_LISTA} [aria-disabled=true]").count(), 0)
        self.assertEqual(p.input_value(ALTA_OCULTO), "")

    def test_alta_que_falla_con_el_foco_fuera_no_se_queda_agregando(self):
        """Consejo 0.14.0, 2026-11-25: si el alta falla con el foco fuera del campo, nadie repinta la lista y la opción
        se quedaba en «Agregando…» deshabilitada. Aquí la lista sigue abierta porque se detiene el focusout (como
        haría otro script de la página); en la página normal el focusout ya la cierra."""
        p = self.abrir_pagina(usuario=self.con_permiso())
        retener = Retener(p, r"/autocompletar/crear/$")
        self.alta("Taller Trece")
        p.evaluate("() => window.addEventListener('focusout', (e) => e.stopPropagation(), true)")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        self.assertTrue(retener.esperar())
        p.locator(CAMPO).focus()
        for ruta in retener.retenidas:
            ruta.abort()
        crear = p.locator(f"{ALTA_LISTA} .dm-autocompletar-crear")
        p.wait_for_function(
            f"() => !document.querySelector('{ALTA_LISTA} .dm-autocompletar-crear').hasAttribute('aria-disabled')"
        )
        self.assertEqual(crear.inner_text(), "Agregar «Taller Trece»")
        self.assertEqual(p.input_value(ALTA_OCULTO), "")

    def test_agregar_antes_de_la_pausa_no_reabre_la_lista(self):
        """Consejo 0.14.0, 2026-11-25: Enter sobre «Agregar» dentro de los 250 ms de la pausa no cancelaba el
        temporizador, y al vencer la búsqueda reabría la lista encima de lo creado."""
        p = self.abrir_pagina(usuario=self.con_permiso())
        self.alta("Taller Catorce")
        p.locator(ALTA).press("x")  # arranca otra pausa con «Agregar «Taller Catorce»» todavía en la lista
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        p.wait_for_function(f"() => document.querySelector('{ALTA_OCULTO}').value === '100'")
        p.wait_for_timeout(600)
        self.assertTrue(p.is_hidden(ALTA_LISTA), "la búsqueda pendiente reabrió la lista")
        self.assertEqual(p.locator(ALTA).get_attribute("aria-expanded"), "false")
        self.assertEqual(p.input_value(ALTA), "Taller Catorce")

    def test_elegir_con_busqueda_en_vuelo_no_reabre_la_lista(self):
        """Consejo 0.14.0, 2026-11-25: fijar() no invalidaba la búsqueda en vuelo, y su respuesta tardía reabría la
        lista tras elegir."""
        p = self.abrir_pagina()
        self.escribir("fe")
        retener = Retener(p, r"/buscar/\?q=fer$", metodo="GET")
        p.locator(CAMPO).press_sequentially("r")
        self.assertTrue(retener.esperar())
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        self.assertEqual(p.input_value(OCULTO), "1")
        retener.soltar()
        p.wait_for_timeout(400)
        self.assertTrue(p.is_hidden(LISTA), "la respuesta tardía reabrió la lista")
        self.assertEqual(p.input_value(CAMPO), "Ferretería del Centro")

    def test_flecha_tras_error_vuelve_a_buscar(self):
        """Consejo 0.14.0, 2026-11-25: tras un error la lista queda abierta sin opciones, y ↓ (o Alt+↓) no hacía
        nada: no se podía reintentar sin Esc."""
        p = self.abrir_pagina()
        p.route("**/muestra/c/autocompletar/buscar/**", lambda ruta: ruta.abort())
        p.locator(CAMPO).press_sequentially("fe")
        p.locator(f"{LISTA} [data-tono=error]").wait_for()
        p.unroute("**/muestra/c/autocompletar/buscar/**")
        p.keyboard.press("ArrowDown")
        p.wait_for_selector(f"{LISTA} [role=option]")
        self.assertEqual(p.locator(f"{LISTA} [data-tono=error]").count(), 0)
        # Alt+↓ también reintenta.
        p.route("**/muestra/c/autocompletar/buscar/**", lambda ruta: ruta.abort())
        p.keyboard.press("Alt+ArrowDown")  # abierta con opciones: no hace nada
        p.keyboard.press("Escape")
        p.keyboard.press("Alt+ArrowDown")
        p.locator(f"{LISTA} [data-tono=error]").wait_for()
        p.unroute("**/muestra/c/autocompletar/buscar/**")
        p.keyboard.press("Alt+ArrowDown")
        p.wait_for_selector(f"{LISTA} [role=option]")

    def test_alta_con_id_vacio_es_error(self):
        """Consejo 0.14.0, 2026-11-25 (segunda ronda): un `id` vacío tampoco deja nada que elegir."""
        p = self.abrir_pagina(usuario=self.con_permiso())
        p.route("**/autocompletar/crear/", lambda ruta: ruta.fulfill(status=200, json={"id": "", "nombre": "X"}))
        self.alta("Taller Quince")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        aviso = p.locator(f"{ALTA_LISTA} [data-tono=error]")
        aviso.wait_for()
        self.assertEqual(aviso.inner_text(), "No se pudo agregar «Taller Quince».")
        self.assertEqual(p.input_value(ALTA_OCULTO), "")

    def test_flecha_mantenida_tras_error_no_repite_la_busqueda(self):
        """Consejo 0.14.0, 2026-11-25 (segunda ronda): con ↓ mantenida, cada repetición sobre la lista con error
        mandaba otro GET."""
        p = self.abrir_pagina()
        pedidas = []

        def cortar(ruta):
            pedidas.append(ruta.request.url)
            ruta.abort()

        p.route("**/muestra/c/autocompletar/buscar/**", cortar)
        p.locator(CAMPO).press_sequentially("fe")
        p.locator(f"{LISTA} [data-tono=error]").wait_for()
        antes = len(pedidas)
        for _ in range(6):  # sin soltar: Playwright marca repeat desde la segunda
            p.keyboard.down("ArrowDown")
            p.wait_for_timeout(60)
        p.keyboard.up("ArrowDown")
        p.wait_for_timeout(300)
        self.assertEqual(len(pedidas) - antes, 1)

    def test_alta_no_pisa_lo_elegido_mientras_iba(self):
        """Consejo 0.14.0, 2026-11-25 (segunda ronda): si durante el POST de alta se elegía otra opción, lo creado
        llegaba después y la pisaba."""
        p = self.abrir_pagina(usuario=self.con_permiso())
        retener = Retener(p, r"/autocompletar/crear/$")
        self.alta("ferr")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("ArrowDown")  # «Agregar «ferr»»
        p.keyboard.press("Enter")
        self.assertTrue(retener.esperar())
        p.keyboard.press("ArrowDown")  # vuelve a la primera: Ferretería del Centro
        p.keyboard.press("Enter")
        self.assertEqual(p.input_value(ALTA_OCULTO), "1")
        retener.soltar()
        self.assertTrue(self.esperar_alta())
        self.assertEqual(p.input_value(ALTA_OCULTO), "1")
        self.assertEqual(p.input_value(ALTA), "Ferretería del Centro")

    def esperar_alta(self, ms=3000):
        for _ in range(ms // 20):
            if NUEVOS:
                self.pagina.wait_for_timeout(300)  # la respuesta ya llegó al navegador
                return True
            self.pagina.wait_for_timeout(20)
        return False

    def test_error_del_servidor_se_ve(self):
        """Antes el error solo iba a la región viva oculta y la lista se cerraba: quien ve la pantalla no sabía qué
        pasó (catálogo, 2026-11-17)."""
        p = self.abrir_pagina()
        p.locator("#id_caido").press_sequentially("fe")
        aviso = p.locator("#id_caido_lista .dm-autocompletar-vacio[data-tono=error]")
        aviso.wait_for()
        self.assertEqual(aviso.inner_text(), "La búsqueda no está disponible. Inténtalo en un momento.")
        self.assertNotEqual(
            aviso.evaluate("(e) => getComputedStyle(e).color"),
            p.evaluate("() => getComputedStyle(document.querySelector('.cat-estado > p')).color"),
        )
        estado = p.locator("#id_caido").locator("xpath=..").locator("[data-dm-autocompletar-estado]")
        self.assertEqual(estado.inner_text(), aviso.inner_text())

    def test_error_de_red_se_ve(self):
        p = self.abrir_pagina()
        p.route("**/muestra/c/autocompletar/buscar/**", lambda ruta: ruta.abort())
        p.locator(CAMPO).press_sequentially("fe")
        aviso = p.locator(f"{LISTA} .dm-autocompletar-vacio[data-tono=error]")
        aviso.wait_for()
        self.assertTrue(aviso.inner_text())
        self.assertEqual(p.locator(CAMPO).get_attribute("aria-expanded"), "true")
        # Vuelve la red: la siguiente búsqueda pinta resultados.
        p.unroute("**/muestra/c/autocompletar/buscar/**")
        p.locator(CAMPO).press_sequentially("r")
        p.wait_for_selector(f"{LISTA} [role=option]")
        self.assertEqual(p.locator(f"{LISTA} [data-tono=error]").count(), 0)

    def test_respuesta_vieja_no_tapa_a_la_nueva(self):
        p = self.abrir_pagina()
        retener = Retener(p, r"/buscar/\?q=c$", metodo="GET")
        p.locator(CAMPO).press_sequentially("c")
        self.assertTrue(retener.esperar())
        p.locator(CAMPO).press_sequentially("onst")
        p.wait_for_selector(f"{LISTA} [role=option]")
        retener.soltar()  # la de «c» (siete resultados) llega tarde
        p.wait_for_timeout(300)
        self.assertEqual(len(self.opciones()), 1)
        self.assertIn("Constructora Álamo", self.opciones()[0])

    def test_servidor_lento_marca_buscando_y_atenua_la_lista_vieja(self):
        """Catálogo, Límites, 2026-11-26: sin indicador de «buscando», con un servidor lento la lista anterior se quedaba
        como si fuera la respuesta."""
        p = self.abrir_pagina()
        self.escribir("fe")
        viejas = self.opciones()
        self.assertTrue(viejas)
        self.assertIsNone(p.locator(LISTA).get_attribute("aria-busy"))
        retener = Retener(p, r"/buscar/\?q=fer$", metodo="GET")
        p.locator(CAMPO).press_sequentially("r")
        self.assertTrue(retener.esperar())
        p.wait_for_selector(f"{LISTA}[aria-busy=true]")
        self.assertEqual(self.opciones(), viejas, "la lista vieja debe seguir a la vista mientras se busca")
        self.assertLess(float(p.locator(LISTA).evaluate("(l) => getComputedStyle(l).opacity")), 1)
        retener.soltar()
        p.wait_for_function(f"() => !document.querySelector('{LISTA}').hasAttribute('aria-busy')")
        self.assertEqual(float(p.locator(LISTA).evaluate("(l) => getComputedStyle(l).opacity")), 1)
        self.assertTrue(any("Ferretería" in o for o in self.opciones()))

    def test_primera_busqueda_lenta_muestra_buscando(self):
        """Catálogo, Límites, 2026-11-26: con la lista cerrada y un servidor lento no había señal de que se buscaba."""
        p = self.abrir_pagina()
        retener = Retener(p, r"/buscar/\?q=c$", metodo="GET")
        p.locator(CAMPO).press_sequentially("c")
        self.assertTrue(retener.esperar())
        p.wait_for_selector(f"{LISTA}[aria-busy=true]")
        self.assertFalse(p.is_hidden(LISTA))
        self.assertEqual(p.locator(LISTA).text_content().strip(), "Buscando…")
        retener.soltar()
        p.wait_for_selector(f"{LISTA} [role=option]")
        self.assertIsNone(p.locator(LISTA).get_attribute("aria-busy"))
        self.assertNotIn("Buscando", p.locator(LISTA).text_content())

    def test_servidor_rapido_no_parpadea(self):
        """Una respuesta bajo el umbral de 300 ms no marca nunca aria-busy."""
        p = self.abrir_pagina()
        p.evaluate(
            """(sel) => { window.__ocupada = false; new MutationObserver(() => {
              if (document.querySelector(sel).hasAttribute('aria-busy')) window.__ocupada = true;
            }).observe(document.querySelector(sel), {attributes: true, attributeFilter: ['aria-busy']}); }""",
            LISTA,
        )
        retener = Retener(p, r"/buscar/\?q=c$", metodo="GET")
        p.locator(CAMPO).press_sequentially("c")
        self.assertTrue(retener.esperar())
        p.wait_for_timeout(120)
        retener.soltar()
        p.wait_for_selector(f"{LISTA} [role=option]")
        p.wait_for_timeout(500)
        self.assertFalse(p.evaluate("() => window.__ocupada"), "se marcó «buscando» con una respuesta rápida")

    def test_deshabilitado(self):
        p = self.abrir_pagina()
        self.assertTrue(p.is_disabled("#id_bloqueado"))
        self.assertTrue(p.is_hidden("#id_bloqueado_lista"))

    def test_toque_elige(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/autocompletar/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator(CAMPO).tap()
            p.locator(CAMPO).press_sequentially("lerma")
            opcion = p.locator(f"{LISTA} [role=option]").first
            opcion.wait_for()
            if p.evaluate("() => matchMedia('(pointer: coarse)').matches"):
                self.assertGreaterEqual(opcion.bounding_box()["height"], 44)
            opcion.tap()
            self.assertEqual(p.input_value(OCULTO), "3")
        finally:
            contexto.close()

    def test_caso_largo_dentro_de_la_pantalla(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            self.escribir("a", campo="#id_largo", lista="#id_largo_lista")
            self.assertEqual(
                p.inner_text("#id_largo_lista .dm-autocompletar-vacio"), "Hay más: escribe algo más preciso."
            )
            lista, campo = self.caja("#id_largo_lista"), self.caja("#id_largo")
            self.assertEqual((lista["x"], lista["width"]), (campo["x"], campo["width"]), ancho)
            sobra = p.eval_on_selector_all(
                "#id_largo_lista [role=option]", "(os) => Math.max(...os.map((o) => o.scrollWidth - o.clientWidth))"
            )
            self.assertLessEqual(sobra, 0, (ancho, "una opción se sale"))
            self.assertLessEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0, ancho)

    def test_sin_movimiento(self):
        """La lista aparece y se va sin animación: se usa decenas de veces al día (skill movimiento)."""
        p = self.abrir_pagina()
        self.escribir("ca")
        duraciones = p.evaluate(
            """() => [document.querySelector('#id_cliente_lista'), document.querySelector('.dm-autocompletar-opcion')]
            .map((e) => [getComputedStyle(e).transitionDuration, getComputedStyle(e).animationName])"""
        )
        self.assertEqual(duraciones, [["0s", "none"], ["0s", "none"]])

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")

        def abrir(p):
            p.locator("#id_largo").press_sequentially("a")
            p.wait_for_selector("#id_largo_lista:not([hidden])")

        self.assertEqual(len(self.capturas(preparar=abrir)), 3)
