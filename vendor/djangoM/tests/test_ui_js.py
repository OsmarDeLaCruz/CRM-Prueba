"""Pruebas de los JS de djangom/ui/static/djangom/ui/ (nucleo.js y los que le siguen): sintaxis con node, los
comentarios iniciales como contrato, y en Chrome headless los comportamientos que cimejal y Creativo pagaron en sus rondas E2E:

- errores por campo desde el JSON 400 de `djangom.web.vistas.responder` (cimejal D2, Creativo H09);
- el doble clic manda un solo POST (Creativo, auditoría 2026-10-09);
- data-confirmar pregunta en un <dialog> propio y «Volver» no envía (Creativo);
- con la sesión vencida (401 de `respuesta_sin_sesion`, cimejal D1) lo escrito queda como borrador y vuelve para la
  misma persona, sin la contraseña; para otra persona no vuelve y se poda (cimejal n=20 y t=24, Creativo H37).

Las de navegador corren en Chromium con Playwright (djangom.pruebas.navegador) y DJANGOM_NAVEGADOR=1: levantar un
navegador en cada corrida de la suite es lento y frágil en una máquina sin él.
"""

import re
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless
from urllib.parse import quote

from django.test import SimpleTestCase, override_settings

from djangom.pruebas.navegador import EnNavegador
from tests import ui_urls

ARCHIVOS_JS = ui_urls.ARCHIVOS_JS
APP_CSS = ui_urls.DIR_JS / "app.css"
NODE = shutil.which("node")


def _partes(archivo: Path) -> tuple[str, str]:
    """(comentario inicial, código) de un JS: el comentario inicial llega hasta el primer «*/»."""
    texto = archivo.read_text(encoding="utf-8")
    corte = texto.index("*/")
    return texto[:corte], texto[corte:]


def _codigo() -> str:
    return "\n".join(_partes(a)[1] for a in ARCHIVOS_JS)


class SintaxisTests(SimpleTestCase):
    @skipUnless(NODE, "sin node")
    def test_node_check(self):
        for archivo in ARCHIVOS_JS:
            resultado = subprocess.run([NODE, "--check", str(archivo)], capture_output=True, text=True)
            self.assertEqual(resultado.returncode, 0, (archivo.name, resultado.stderr))

    def test_guarda_de_carga_doble(self):
        """Cargado dos veces (dos plantillas que lo incluyen), los oyentes no se duplican: dos POST por clic.
        Cada archivo tiene su guarda antes del primer oyente."""
        for archivo in ARCHIVOS_JS:
            texto = archivo.read_text(encoding="utf-8")
            guarda = (
                "if (window.djangomUi) return;"
                if archivo.name == "nucleo.js"
                else f'if (ui._.cargados.has("{archivo.stem}")) return;'
            )
            self.assertIn(guarda, texto, archivo.name)
            self.assertLess(texto.index(guarda), texto.index("addEventListener"), archivo.name)

    def test_archivos_de_menos_de_1000_lineas(self):
        for archivo in ARCHIVOS_JS:
            self.assertLess(archivo.read_text(encoding="utf-8").count("\n"), 1000, archivo.name)

    def test_sin_confirm_nativo(self):
        """data-confirmar usa un <dialog> propio; window.confirm solo donde no hay showModal."""
        texto = _codigo()
        self.assertEqual(texto.count("window.confirm("), 1)
        self.assertIn('typeof d.showModal !== "function"', texto)


class ContratoTests(SimpleTestCase):
    """Cada data-atributo público que leen los JS está documentado en un comentario inicial (el del archivo que lo
    lee), como en cimejal."""

    INTERNOS = {
        # Marcas que ponen y quitan los propios JS: no son para las plantillas.
        "data-dm-centinela",
        "data-dm-error",
        "data-dm-invalido",
        "data-dm-confirmar-si",
        "data-dm-confirmado",
        "data-dm-listo",
        "data-dm-programado",
        "data-dm-abierto-con",
        "data-dm-descrito-previo",
        "data-dm-indice",
        # De otros módulos: el selector de periodo (periodo.js) y los atributos de htmx.
        "data-periodo",
        "data-hx-post",
        "data-hx-put",
        "data-hx-patch",
        "data-hx-delete",
    }

    def _usados(self) -> set[str]:
        codigo = _codigo()
        usados = set(re.findall(r"\[(data-[a-z-]+)", codigo))
        usados |= set(re.findall(r'hasAttribute\("(data-[a-z-]+)"\)', codigo))
        camel = re.findall(r"\.dataset\.([a-zA-Z]+)", codigo)
        usados |= {"data-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), c) for c in camel}
        return usados

    def test_atributos_documentados(self):
        comentario = "\n".join(_partes(a)[0] for a in ARCHIVOS_JS)
        faltan = sorted(a for a in self._usados() - self.INTERNOS if a not in comentario)
        self.assertEqual(faltan, [], "data-atributos sin documentar en un comentario inicial")

    def test_css_cubre_las_clases_del_js(self):
        codigo = _codigo()
        css = APP_CSS.read_text(encoding="utf-8") + (ui_urls.DIR_JS / "seleccion.css").read_text(encoding="utf-8")
        clases = set(re.findall(r'className = "([a-z-]+)"', codigo)) | set(
            re.findall(r'classList\.add\("([a-z-]+)"\)', codigo)
        )
        clases |= {c for valor in re.findall(r'className = "([^"]+)"', codigo) for c in valor.split()}
        clases = {c for c in clases if c.startswith("dm-") and c not in {"dm-btn", "dm-btn-primario", "dm-btn-peligro"}}
        faltan = sorted(c for c in clases if "." + c not in css)
        self.assertEqual(faltan, [], "clases que pintan los JS sin estilo en app.css ni seleccion.css")

    def test_sin_marca(self):
        """Nada de un cliente en el JS ni en el CSS."""
        for archivo in (*ARCHIVOS_JS, APP_CSS):
            texto = archivo.read_text(encoding="utf-8").lower()
            for marca in ("cimejal crm", "creativo crm", "afiliad", "pedido", "#dialogo", "usuaria"):
                self.assertNotIn(marca, texto.split("*/", 1)[1] if archivo != APP_CSS else texto, (archivo.name, marca))


# El servidor en vivo envuelve la app con los manejadores de estáticos y de media: sin STATIC_URL ni MEDIA_URL responde
# 500 a todo.
@override_settings(ROOT_URLCONF="tests.ui_urls", STATIC_URL="/static/", MEDIA_URL="/media/")
class AppJsEnNavegadorTests(EnNavegador):
    # Chromium anota en la consola cada respuesta 4xx de un fetch: el 400 de `responder` y el 401 de la sesión vencida
    # son a propósito.
    tolerar = (r"Failed to load resource: the server responded with a status of 40[01]",)

    def setUp(self):
        super().setUp()
        ui_urls.ESTADO["conteo"] = 0

    def _abrir(self, escenario: str, usuario: int = 1, login: int = 1):
        destino = f"/ui/pagina/?escenario={escenario}&login={login}"
        return self.abrir(f"/ui/entrar/{usuario}/?next={quote(destino, safe='/')}")

    def _borradores(self, p) -> list[str]:
        return p.evaluate("() => Object.keys(sessionStorage).filter((k) => k.startsWith('dm:borrador:'))")

    def test_errores_por_campo_desde_responder(self):
        """cimejal D2: el JSON 400 de `responder` pinta cada error junto a su campo, con un resumen enfocado."""
        p = self._abrir("errores")
        p.locator("#abrir").click()
        p.locator("#id_nombre").fill("")
        p.locator("#id_cantidad").fill("abc")
        p.locator("#guardar").click()
        resumen = p.locator(".dm-resumen-errores")
        resumen.wait_for()
        p.wait_for_function("() => document.activeElement === document.querySelector('.dm-resumen-errores')")
        self.assertTrue(resumen.evaluate("(r) => Boolean(r.closest('dialog'))"))
        self.assertTrue(p.locator("#dlg").evaluate("(d) => d.open"), "con error el diálogo sigue abierto")

        def descripcion(campo):
            return p.locator(campo).evaluate(
                "(c) => (document.getElementById(c.getAttribute('aria-describedby') || '') || {}).textContent || ''"
            )

        self.assertEqual(p.locator("#id_nombre").get_attribute("aria-invalid"), "true")
        self.assertIn("obligatorio", descripcion("#id_nombre"))
        self.assertEqual(p.locator("#id_cantidad").get_attribute("aria-invalid"), "true")
        self.assertTrue(descripcion("#id_cantidad"))
        enlaces = lambda: [a.get_attribute("href") for a in p.locator(".dm-resumen-errores a").all()]  # noqa: E731
        self.assertEqual(enlaces(), ["#id_nombre", "#id_cantidad"])
        self.assertIn("Ese registro ya cambió.", resumen.text_content())
        # Creativo H09: al corregir, su marca y su renglón del resumen se van.
        p.locator("#id_nombre").press_sequentially("Ana")
        self.assertIsNone(p.locator("#id_nombre").get_attribute("aria-invalid"))
        self.assertEqual(enlaces(), ["#id_cantidad"])

    def test_doble_clic_manda_un_solo_post(self):
        """Creativo (auditoría 2026-10-09): dos clics y un requestSubmit mientras el primero va en camino → un POST."""
        p = self._abrir("doble")
        p.locator("#abrir").click()
        p.locator("#id_nombre").fill("uno")
        p.locator("#guardar").dblclick()
        self.assertEqual(p.locator("#guardar").get_attribute("aria-disabled"), "true", "el botón se marca ocupado")
        p.evaluate("() => document.getElementById('registro').requestSubmit(document.getElementById('guardar'))")
        aviso = p.locator(".dm-toast")
        aviso.wait_for()
        p.wait_for_timeout(300)
        self.assertFalse(
            p.locator("#registro").evaluate("(f) => f.hasAttribute('aria-busy')"), "con «quedar» se libera"
        )
        self.assertIn("Registro uno guardado.", aviso.text_content())
        self.assertEqual(ui_urls.ESTADO["conteo"], 1)

    def test_confirmar_con_dialogo_propio(self):
        """Creativo: data-confirmar pregunta en un <dialog>, «Volver» tiene el foco y no envía; «Sí» envía una vez."""
        p = self._abrir("confirmar")
        p.locator("#abrir").click()
        p.locator("#id_nombre").fill("dos")
        p.locator("#guardar").click()
        confirmar = p.locator("dialog.dm-confirmar[open]")
        confirmar.wait_for()
        self.assertEqual(confirmar.locator("h2").text_content(), "¿Guardar el registro?")
        volver = confirmar.locator("button:not([data-dm-confirmar-si])")
        p.wait_for_function(
            "() => document.activeElement === document.querySelector("
            "'dialog.dm-confirmar[open] button:not([data-dm-confirmar-si])')"
        )
        volver.click()
        p.locator("dialog.dm-confirmar").wait_for(state="detached")
        self.assertEqual(ui_urls.ESTADO["conteo"], 0, "«Volver» no envía")
        p.locator("#guardar").click()
        confirmar.locator("[data-dm-confirmar-si]").click()
        aviso = p.locator(".dm-toast")
        aviso.wait_for()
        self.assertIn("Registro dos guardado.", aviso.text_content())
        self.assertEqual(ui_urls.ESTADO["conteo"], 1)

    def _vencer_sesion(self, login: int):
        """Escribe en el diálogo, guarda contra el 401 y espera a volver de entrar como `login`; devuelve el borrador
        guardado antes de irse (llave y contenido)."""
        p = self._abrir("borrador", usuario=1, login=login)
        p.locator("#abrir").click()
        p.locator("#id_nombre").fill("Hola")
        p.locator("#id_cantidad").fill("3")
        p.locator("#id_clave").fill("secreta")
        # borradores.js guarda, avisa y a los 1.5 s manda al login, que vuelve aquí.
        with p.expect_navigation(url=re.compile(r"/ui/pagina/"), wait_until="load", timeout=10000):
            p.locator("#guardar").click()
            p.wait_for_function("() => Object.keys(sessionStorage).some((k) => k.startsWith('dm:borrador:'))")
            clave = self._borradores(p)[0]
            guardado = p.evaluate("(k) => sessionStorage.getItem(k)", clave)
        return p, clave, guardado

    def test_borrador_vuelve_para_la_misma_persona(self):
        """cimejal n=20: el 401 guarda lo escrito y, al volver de entrar como la misma persona, el diálogo se reabre
        relleno y con aviso. La contraseña nunca se guarda (t=24)."""
        p, clave, guardado = self._vencer_sesion(login=1)
        self.assertTrue(clave.startswith("dm:borrador:1:/ui/pagina/"))
        self.assertNotIn("secreta", guardado)
        self.assertNotIn("csrfmiddlewaretoken", guardado)
        aviso = p.locator(".dm-aviso-borrador")
        aviso.wait_for()
        self.assertEqual(p.locator("body").get_attribute("data-usuario"), "1")
        self.assertTrue(p.locator("#dlg").evaluate("(d) => d.open"), "el diálogo se reabre como se dejó")
        valores = tuple(p.locator(c).input_value() for c in ("#id_nombre", "#id_cantidad", "#id_clave"))
        self.assertEqual(valores, ("Hola", "3", ""))
        self.assertIn("Recuperamos lo que escribiste", aviso.text_content())
        self.assertIn("contraseñas", aviso.text_content())
        self.assertEqual(self._borradores(p), [], "el borrador se consume al recuperarse")
        self.assertEqual(ui_urls.ESTADO["conteo"], 1)

    def test_borrador_no_vuelve_para_otra_persona(self):
        """Creativo H37: si tras el 401 entra otra persona en la pestaña, no ve lo escrito y el borrador se poda."""
        p, _, _ = self._vencer_sesion(login=2)
        p.wait_for_timeout(300)  # lo que borradores.js haría al cargar ya corrió
        self.assertEqual(p.locator("body").get_attribute("data-usuario"), "2")
        self.assertFalse(p.locator("#dlg").evaluate("(d) => d.open"))
        self.assertEqual((p.locator("#id_nombre").input_value(), p.locator("#id_cantidad").input_value()), ("", ""))
        self.assertEqual(p.locator(".dm-aviso-borrador").count(), 0)
        self.assertEqual(self._borradores(p), [])
