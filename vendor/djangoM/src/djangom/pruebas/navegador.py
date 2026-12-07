"""Pruebas en navegador real (Chromium con Playwright) sobre el servidor de pruebas de Django: la página con todos sus
scripts juntos, como la ve el usuario. Nació de Creativo (2026-11-12): 1626 pruebas de servidor en verde y el tablero sin
arrastre, porque una tarjeta con `data-pedido` hacía tronar el JS de otro formulario. Nadie había cargado la página real.

Corren con `DJANGOM_NAVEGADOR=1` y el extra `navegador` (`uv add "djangom[navegador] @ git+…"`, luego
`uv run playwright install chromium`); sin eso se saltan con su motivo.

`EnNavegador` (sobre StaticLiveServerTestCase):

    from djangom.pruebas.navegador import EnNavegador

    class TableroTests(EnNavegador):
        def test_arrastra(self):
            pagina = self.abrir("/pedidos/tablero/", self.vendedora)   # entra sin formulario y espera el arranque
            self.esperar_listo("[data-dm-tablero]", "tablero/tablero")
            ...mouse y teclado de Playwright sobre `pagina`...

- `abrir(ruta, usuario)` entra como `usuario` (cookie de sesión de `force_login`, sin pasar por el login), carga la
  página y espera a que cada script de djangoM haya arrancado (`revisar_arranque`). Falla con la consola pegada si hubo
  un error de JS (`pageerror`), un `console.error`, o un estático, script u hoja de estilo que respondió 4xx/5xx.
  Lo que pase después (clics, envíos) se revisa al terminar la prueba, en `tearDown`.
- `tolerar`: expresiones regulares de mensajes de consola que esa clase acepta (un error provocado a propósito).
- `esperar_listo(selector, nombre)`: espera a que el componente `nombre` marque ese elemento como arrancado.

Señal de arranque: cada script de djangoM pone su nombre («modulo/archivo», p. ej. `tablero/tablero`) en el atributo
`data-dm-listo` de `<html>` al correr y en el de cada raíz que inicializa (`RAICES`), y arranca cada raíz en su propio
try: el error de una se reporta con `console.error` y no apaga a las demás. Un script propio del CRM puede hacer lo
mismo y sumar su raíz a `RAICES` en su subclase.

`Barrido`: recorre todas las pantallas navegables del URLconf con datos sembrados y falla con error de JS, componente
sin `data-dm-listo` o respuesta 500. Un CRM lo hereda dando su usuario y su siembra:

    from djangom.pruebas import navegador

    class Barrido(navegador.Barrido):
        excluir = {"reportes:costos_pdf": "genera un PDF de 30 s"}       # nombre o ruta → motivo
        objetos = {"pedidos:pedido_linea": lambda: [Linea.objects.first().pk]}  # cuando no se adivina

        def usuario(self):
            return User.objects.create_superuser("barrido", password="x")

        def sembrar(self):
            call_command("sembrar_demo")

Qué visita: cada ruta sin parámetros y cada ruta con un solo parámetro con la llave del primer objeto de su modelo
(el `model` de la vista de clase, o el modelo de la app de la vista cuyo nombre aparece en la ruta; si no se adivina,
`objetos`). Primero la pide con el cliente de pruebas: un 500 o una excepción fallan; lo que no sea HTML con 200
(redirecciones, JSON, archivos, 405 de las de solo POST) no se abre. Lo demás se abre en Chromium. Quedan fuera las
rutas de `EXCLUIR_SIEMPRE` (salir, admin de Django) y las de `excluir`.
"""

import os
import re
import traceback
from collections.abc import Callable, Iterable
from unittest import SkipTest

from django.apps import apps
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from django.urls.resolvers import RoutePattern

try:
    from playwright.sync_api import Error as ErrorPlaywright
    from playwright.sync_api import sync_playwright
except ImportError:  # el extra «navegador» no está: las pruebas se saltan
    sync_playwright = None
    ErrorPlaywright = Exception

ACTIVAS = os.environ.get("DJANGOM_NAVEGADOR") == "1"

# Raíz de cada componente con arranque por elemento: cada una debe llevar su nombre en data-dm-listo.
RAICES: dict[str, str] = {
    "adjuntos/adjuntos": "[data-dm-dropzone]",
    "automatizaciones/automatizaciones": "form[data-autom-regla]",
    "bandeja/bandeja": "[data-bandeja-cambios]",
    "documentos/captura": "form[data-dm-documento-captura]",
    "firmas/firma": "[data-dm-firma]",
    "hoja/hoja": "[data-dm-hoja]",
    "inventario/inventario": "table[data-dm-inv-hoja], [data-dm-inv-buscar] input[data-dm-inv-producto]",
    "meta/alta": "[data-meta-alta]",
    "pagos/cobro": "form[data-dm-cobro-previa]",
    "paleta/paleta": "dialog[data-dm-paleta]",
    "sinconexion/sinconexion": "[data-dm-sc-pendientes]",
    "tablero/tablero": "[data-dm-tablero]",
    "ui/riel": "[data-dm-riel]",
}
# Scripts que no marcan <html>: el widget corre en el sitio del cliente, no en el CRM.
SIN_SENAL: tuple[str, ...] = ("canal_web/widget",)
# Lo que se carga como recurso: un 4xx/5xx de cualquiera de estos falla la página.
RECURSOS = {"script", "stylesheet", "image", "font"}

_REVISAR_JS = """([raices, sinSenal]) => {
  const faltan = [];
  const tokens = (el) => (el.getAttribute("data-dm-listo") || "").split(" ").filter(Boolean);
  const html = tokens(document.documentElement);
  for (const s of document.querySelectorAll("script[src]")) {
    const m = new URL(s.src, location.href).pathname.match(/\\/djangom\\/([\\w-]+)\\/([\\w-]+)\\.js$/);
    if (!m) continue;
    const nombre = m[1] + "/" + m[2];
    if (!sinSenal.includes(nombre) && !html.includes(nombre)) faltan.push(nombre + ": no marcó <html> (no arrancó)");
  }
  for (const [nombre, selector] of Object.entries(raices)) {
    document.querySelectorAll(selector).forEach((el, i) => {
      if (!tokens(el).includes(nombre)) faltan.push(nombre + ": " + selector + " n.º " + (i + 1) + " sin data-dm-listo: " + el.outerHTML.slice(0, 160));
    });
  }
  return faltan;
}"""


class EnNavegador(StaticLiveServerTestCase):
    """Una página de Chromium por prueba (`self.pagina`), con los errores de JS y de red juntados en `self.errores`."""

    ancho = 1200
    alto = 900
    espera_ms = 5000
    # Cargar la página y que arranquen sus scripts no es una reacción de la interfaz: depende del servidor de pruebas y de
    # la máquina (con el CPU de otras corridas encima, `goto` tardó más de 5 s). Vale para toda navegación del contexto (también
    # un clic o un envío que navega); los 5 s se quedan para las demás esperas de la UI.
    carga_ms = 30000
    tolerar: tuple[str, ...] = ()
    raices: dict[str, str] = RAICES

    @classmethod
    def setUpClass(cls):
        if not ACTIVAS:
            raise SkipTest("pruebas en navegador: DJANGOM_NAVEGADOR=1")
        if sync_playwright is None:
            raise SkipTest("pruebas en navegador: falta Playwright (extra «navegador» de djangom)")
        # La API síncrona de Playwright deja un event loop en el hilo de la prueba y Django negaría el ORM ahí.
        cls._async_previo = os.environ.get("DJANGO_ALLOW_ASYNC_UNSAFE")
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        # Después de super(): Playwright cambia el contexto del hilo y las conexiones que Django arregla aquí (y desarma al
        # final) tienen que ser las de antes de arrancarlo.
        super().setUpClass()
        cls._playwright = sync_playwright().start()
        try:
            cls.navegador = cls._playwright.chromium.launch()
        except ErrorPlaywright as error:
            cls._playwright.stop()
            cls._restaurar_async()
            super().tearDownClass()
            primera = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
            raise SkipTest(
                f"pruebas en navegador: Chromium no arranca ({primera}); `playwright install chromium`"
            ) from None

    @classmethod
    def tearDownClass(cls):
        cls.navegador.close()
        cls._playwright.stop()
        cls._restaurar_async()
        super().tearDownClass()

    @classmethod
    def _restaurar_async(cls):
        if cls._async_previo is None:
            os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)
        else:
            os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = cls._async_previo

    def setUp(self):
        super().setUp()
        self.contexto = self.navegador.new_context(
            viewport={"width": self.ancho, "height": self.alto}, locale="es-MX", timezone_id=settings.TIME_ZONE
        )
        self.contexto.set_default_timeout(self.espera_ms)
        self.contexto.set_default_navigation_timeout(self.carga_ms)
        self.consola: list[str] = []
        self.errores: list[str] = []
        self.pagina = self.nueva_pagina()

    def tearDown(self):
        errores = list(self.errores)
        self.contexto.close()
        super().tearDown()
        if errores:
            self.fail(self._detalle("errores en el navegador durante la prueba", errores))

    def nueva_pagina(self):
        pagina = self.contexto.new_page()
        pagina.on("console", self._al_consola)
        pagina.on("pageerror", lambda error: self._error(f"pageerror: {error.message}\n{error.stack or ''}".strip()))
        pagina.on("response", self._al_responder)
        pagina.on("requestfailed", self._al_fallar)
        return pagina

    def _error(self, texto: str):
        self.consola.append(f"[ERROR] {texto}")
        if not any(re.search(patron, texto) for patron in self.tolerar):
            self.errores.append(texto)

    def _al_consola(self, mensaje):
        if mensaje.type == "error":
            self._error(f"console.error: {mensaje.text}")
        else:
            self.consola.append(f"[{mensaje.type}] {mensaje.text}")

    def _al_responder(self, respuesta):
        if respuesta.status >= 400 and respuesta.request.resource_type in RECURSOS:
            self._error(f"{respuesta.status} {respuesta.request.resource_type} {respuesta.url}")

    def _al_fallar(self, peticion):
        # Una navegación que deja atrás una petición la aborta: eso no es una falla de la página.
        if peticion.resource_type in RECURSOS and "ERR_ABORTED" not in (peticion.failure or ""):
            self._error(f"falló {peticion.resource_type} {peticion.url}: {peticion.failure}")

    def _detalle(self, titulo: str, problemas: Iterable[str]) -> str:
        consola = "\n".join(self.consola[-60:]) or "(vacía)"
        return f"{titulo}:\n- " + "\n- ".join(problemas) + f"\nConsola:\n{consola[-6000:]}"

    def entrar(self, usuario) -> None:
        """La cookie de sesión de `usuario` en el contexto del navegador, sin pasar por el formulario de entrada."""
        cliente = Client()
        cliente.force_login(usuario)
        cookie = cliente.cookies[settings.SESSION_COOKIE_NAME]
        self.contexto.add_cookies(
            [{"name": settings.SESSION_COOKIE_NAME, "value": cookie.value, "url": self.live_server_url}]
        )

    def abrir(self, ruta: str, usuario=None, pagina=None):
        """Carga `ruta` (como `usuario` si se da), espera el arranque de los scripts y falla si hubo errores."""
        if usuario is not None:
            self.entrar(usuario)
        pagina = pagina or self.pagina
        antes = len(self.errores)
        respuesta = pagina.goto(self.live_server_url + ruta, wait_until="load")
        problemas = list(self.errores[antes:])
        if respuesta is not None and respuesta.status >= 500:
            problemas.insert(0, f"{ruta} respondió {respuesta.status}")
        problemas += self.esperar_arranque(pagina)
        if problemas:
            del self.errores[antes:]  # ya van en este mensaje: tearDown no los repite
            self.fail(self._detalle(f"{ruta} no cargó limpia", problemas))
        return pagina

    def revisar_arranque(self, pagina=None) -> list[str]:
        """Scripts de djangoM en la página que no marcaron <html>, y raíces de `raices` sin su nombre en data-dm-listo."""
        return (pagina or self.pagina).evaluate(_REVISAR_JS, [self.raices, list(SIN_SENAL)])

    def esperar_arranque(self, pagina=None) -> list[str]:
        pagina = pagina or self.pagina
        try:
            pagina.wait_for_function(
                f"(arg) => ({_REVISAR_JS})(arg).length === 0", arg=[self.raices, list(SIN_SENAL)], timeout=self.carga_ms
            )
        except ErrorPlaywright:
            return self.revisar_arranque(pagina)
        return []

    def esperar_listo(self, selector: str, nombre: str, pagina=None):
        """Espera a que `nombre` marque como arrancado el primer elemento de `selector`; devuelve su Locator."""
        localizador = (pagina or self.pagina).locator(f'{selector}[data-dm-listo~="{nombre}"]').first
        localizador.wait_for(state="attached")
        return localizador


def _patrones(urlconf: str | None):
    """(ruta, nombre para reverse, callback, nombres de los parámetros) de cada patrón del URLconf."""

    def caminar(patrones, prefijo: str, ns: str):
        for patron in patrones:
            ruta = prefijo + str(patron.pattern)
            if isinstance(patron, URLResolver):
                yield from caminar(patron.url_patterns, ruta, f"{ns}{patron.namespace}:" if patron.namespace else ns)
            elif isinstance(patron, URLPattern):
                if isinstance(patron.pattern, RoutePattern):
                    parametros = list(patron.pattern.converters)
                else:
                    parametros = list(patron.pattern.regex.groupindex) or ["*"] * patron.pattern.regex.groups
                nombre = f"{ns}{patron.name}" if patron.name else None
                yield ruta, nombre, patron.callback, parametros

    # Los parámetros de un include («grupos/<int:grupo>/») se suman a los de sus patrones.
    for ruta, nombre, callback, parametros in caminar(get_resolver(urlconf).url_patterns, "", ""):
        extra = re.findall(r"<(?:\w+:)?(\w+)>", ruta)
        yield ruta, nombre, callback, list(dict.fromkeys([*extra, *parametros]))


class Barrido(EnNavegador):
    """Todas las pantallas navegables del URLconf, en Chromium, con datos sembrados. Ver el docstring del módulo."""

    urlconf: str | None = None
    EXCLUIR_SIEMPRE: dict[str, str] = {
        "logout": "cierra la sesión del barrido",
        "salir": "cierra la sesión del barrido",
        "admin:": "el admin de Django no es pantalla del CRM",
    }
    excluir: dict[str, str] = {}
    objetos: dict[str, Callable[[], list]] = {}

    def usuario(self):
        raise NotImplementedError("Barrido.usuario(): el usuario que recorre (lo normal: un superusuario)")

    def sembrar(self) -> None:
        """Los datos con los que se recorre (la demo del CRM); el barrido visita el primer objeto de cada modelo."""

    def _excluida(self, ruta: str, nombre: str | None) -> bool:
        claves = {**self.EXCLUIR_SIEMPRE, **self.excluir}
        nombre_corto = (nombre or "").rsplit(":", 1)[-1]
        return any(
            ruta.startswith(c.lstrip("/"))
            or (nombre and (nombre == c or (c.endswith(":") and nombre.startswith(c))))
            or nombre_corto == c
            for c in claves
        )

    def _modelos_de(self, callback, ruta: str) -> list:
        vista = getattr(callback, "view_class", None)
        modelo = getattr(vista, "model", None) or getattr(getattr(vista, "queryset", None), "model", None)
        if modelo is not None:
            return [modelo]
        app = apps.get_containing_app_config(getattr(vista or callback, "__module__", ""))
        if app is None:
            return []
        palabras = [p for p in re.split(r"[^a-z]+", re.sub(r"<[^>]+>", "", ruta).lower()) if len(p) > 2]

        def parecido(modelo) -> int:
            nombre = modelo._meta.model_name
            return 0 if any(nombre.startswith(p.rstrip("s")[:6]) or p.startswith(nombre) for p in palabras) else 1

        return sorted(app.get_models(), key=parecido)

    def pantallas(self) -> list[tuple[str, list[str]]]:
        """(etiqueta, URLs a probar en orden) por ruta: la primera que no dé 404 es la que cuenta."""
        resultado = []
        for ruta, nombre, callback, parametros in _patrones(self.urlconf):
            if self._excluida(ruta, nombre):
                continue
            etiqueta = nombre or "/" + ruta
            if nombre in self.objetos:
                resultado.append((etiqueta, [reverse(nombre, args=self.objetos[nombre](), urlconf=self.urlconf)]))
            elif not parametros:
                url = reverse(nombre, urlconf=self.urlconf) if nombre else "/" + ruta
                if nombre or not re.search(r"[\^$()\[\]\\*+?]", ruta):
                    resultado.append((etiqueta, [url]))
            elif len(parametros) == 1 and nombre:
                urls = []
                for modelo in self._modelos_de(callback, ruta)[:4]:
                    objeto = modelo._default_manager.order_by("pk").first()
                    if objeto is not None:
                        try:
                            urls.append(reverse(nombre, args=[objeto.pk], urlconf=self.urlconf))
                        except Exception:  # noqa: BLE001 - un pk que el convertidor no acepta (slug, uuid): no es su modelo
                            continue
                if urls:
                    resultado.append((etiqueta, urls))
        return resultado

    def test_barrido(self):
        self.sembrar()
        quien = self.usuario()
        self.entrar(quien)
        cliente = Client()
        cliente.force_login(quien)
        self.abiertas: list[str] = []
        for etiqueta, urls in self.pantallas():
            for url in urls:
                try:
                    respuesta = cliente.get(url)
                except Exception:  # noqa: BLE001 - la excepción de la vista es la falla que se reporta
                    with self.subTest(pantalla=etiqueta, url=url):
                        self.fail(f"{url} lanzó una excepción:\n{traceback.format_exc()[-4000:]}")
                    break
                if respuesta.status_code == 404 and url is not urls[-1]:
                    continue
                with self.subTest(pantalla=etiqueta, url=url):
                    self.assertLess(respuesta.status_code, 500, f"{url} respondió {respuesta.status_code}")
                    tipo = respuesta.get("Content-Type", "")
                    if respuesta.status_code == 200 and tipo.startswith("text/html"):
                        pagina = self.nueva_pagina()
                        try:
                            self.abrir(url, pagina=pagina)
                            self.abiertas.append(url)
                        finally:
                            pagina.close()
                break
