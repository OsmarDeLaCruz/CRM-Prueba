"""djangom.hoja: hoja.js y masivo.js. Sintaxis con node, los comentarios iniciales como contrato (como tests/test_ui_js.py)
y, en Chromium con Playwright y DJANGOM_NAVEGADOR=1, el teclado, el guardado, el error, el conflicto y el cambio masivo sobre la
hoja real. Origen del teclado: gardenia (app.js: Esc deshace, clic edita, salir de la celda guarda); lo demás es nuevo.
"""

import re
import subprocess
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings

import djangom
from djangom import permisos
from djangom.permisos import registro
from djangom.pruebas.navegador import EnNavegador
from tests.app_prueba.models import Cuenta, Estado, Linea, Persona
from tests.test_ui_js import NODE

DIR = Path(djangom.__file__).parent / "hoja"
ARCHIVOS_JS = [DIR / "static/djangom/hoja/hoja.js", DIR / "static/djangom/hoja/masivo.js"]
CSS = (DIR / "static/djangom/hoja/hoja.css").read_text(encoding="utf-8")
APP_CSS = (Path(djangom.__file__).parent / "ui/static/djangom/ui/app.css").read_text(encoding="utf-8")
PLANTILLA = (DIR / "templates/djangom/hoja/hoja.html").read_text(encoding="utf-8")


def _partes(archivo: Path) -> tuple[str, str]:
    texto = archivo.read_text(encoding="utf-8")
    corte = texto.index("*/")
    return texto[:corte], texto[corte:]


class SintaxisTests(SimpleTestCase):
    @skipUnless(NODE, "sin node")
    def test_node_check(self):
        for archivo in ARCHIVOS_JS:
            resultado = subprocess.run([NODE, "--check", str(archivo)], capture_output=True, text=True)
            self.assertEqual(resultado.returncode, 0, (archivo.name, resultado.stderr))

    def test_guarda_de_carga_doble_antes_de_escuchar(self):
        for archivo, guarda in zip(
            ARCHIVOS_JS, ("if (window.djangomHoja) return;", "if (H.masivo) return;"), strict=True
        ):
            texto = archivo.read_text(encoding="utf-8")
            self.assertLess(texto.index(guarda), texto.index("addEventListener"), archivo.name)

    def test_archivos_de_menos_de_1000_lineas(self):
        for archivo in [*ARCHIVOS_JS, DIR / "static/djangom/hoja/hoja.css", DIR / "templates/djangom/hoja/hoja.html"]:
            self.assertLess(archivo.read_text(encoding="utf-8").count("\n"), 1000, archivo.name)


class ContratoTests(SimpleTestCase):
    def test_atributos_documentados(self):
        codigo = "\n".join(_partes(a)[1] for a in ARCHIVOS_JS)
        comentario = "\n".join(_partes(a)[0] for a in ARCHIVOS_JS)
        usados = set(re.findall(r"\[(data-[a-z-]+)", codigo))
        camel = re.findall(r"\.dataset\.([a-zA-Z]+)", codigo)
        usados |= {"data-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), c) for c in camel}
        internos = {"data-dm-confirmar-si"}  # de djangom/ui (formularios.js)
        self.assertEqual(sorted(a for a in usados - internos if a not in comentario), [])

    def test_la_plantilla_pone_lo_que_leen_los_js(self):
        for atributo in (
            "data-dm-hoja ",
            "data-url-celda",
            "data-url-opciones",
            "data-url-masivo",
            "data-max-masivo",
            "data-editores",
            "data-pk",
            "data-titulo",
            "data-campo",
            "data-original",
            "data-dm-hoja-anuncio",
            "data-dm-hoja-todas",
            "data-dm-hoja-marca",
            "data-dm-hoja-barra",
            "data-dm-hoja-conteo",
            "data-dm-hoja-campo",
            "data-dm-hoja-valor",
            "data-dm-hoja-aplicar",
            "data-dm-hoja-quitar",
        ):
            self.assertIn(atributo, PLANTILLA)

    def test_css_cubre_las_clases_del_js(self):
        codigo = "\n".join(_partes(a)[1] for a in ARCHIVOS_JS)
        clases = set(re.findall(r'className = "([a-z-]+)"', codigo)) | set(
            re.findall(r'classList\.add\("([a-z-]+)"\)', codigo)
        )
        faltan = sorted(c for c in clases if "." + c not in CSS and "." + c not in APP_CSS)
        self.assertEqual(faltan, [])

    def test_sin_marca(self):
        textos = [_partes(a)[1] for a in ARCHIVOS_JS] + [CSS, PLANTILLA.split("{% endcomment %}", 1)[1]]
        for i, texto in enumerate(textos):
            for marca in ("gardenia", "creativo", "cimejal", "vendedora", "pedido", "contacto"):
                self.assertNotIn(marca, texto.lower(), (i, marca))


@override_settings(ROOT_URLCONF="tests.hoja_urls", STATIC_URL="/estaticos/", MEDIA_URL="/media/", LOGIN_URL="/entrar/")
class HojaEnNavegadorTests(EnNavegador):
    ancho = 1300
    # Chromium anota en la consola el 400 de un valor que no pasa y el 409 del conflicto: son a propósito.
    tolerar = (r"Failed to load resource: the server responded with a status of 40[09]",)

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("cuentas", "Cuentas")
        permisos.registrar_rol("captura", "Captura", {"cuentas": "editar"})
        permisos.registrar_alcance(Cuenta, permisos.solo_de("linea", lambda u: u.lineas_prueba.all()))
        super().setUpClass()

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        norte = Linea.objects.create(nombre="Norte")
        self.ana = get_user_model().objects.create_user("ana")
        permisos.asignar_rol(self.ana, "captura")
        norte.miembros.add(self.ana)
        self.laura = Persona.objects.create(nombre="Laura Pérez")
        Persona.objects.create(nombre="Mario")
        Cuenta.objects.create(nombre="Ánfora", linea=norte, saldo=Decimal("100"))
        Cuenta.objects.create(nombre="Bruma", linea=norte, estado=Estado.CANCELADA)
        Cuenta.objects.create(nombre="Cedro", linea=norte)

    def test_teclado_guardado_error_conflicto_y_masivo(self):
        p = self.abrir("/cuentas/", self.ana)
        hoja = self.esperar_listo("[data-dm-hoja]", "hoja/hoja")
        teclado = p.keyboard
        editor = hoja.locator(".dm-hoja-editor")

        def celda(fila, campo):
            return hoja.locator(f'tbody tr[data-titulo="{fila}"] td[data-campo="{campo}"]')

        def activa(js="(el) => el.dataset.campo"):
            return p.evaluate(f"() => ({js})(document.activeElement)")

        def esperar(js, arg=None):
            p.wait_for_function(js, arg=arg)

        def texto(localizador):
            return localizador.text_content().strip()

        def con_foco(localizador):
            return localizador.evaluate("(el) => document.activeElement === el")

        # Movimiento: flechas, Tab y Mayús+Tab entre celdas de datos, Inicio a la casilla; una sola parada de Tab.
        celda("Ánfora", "nombre").focus()
        teclado.press("ArrowRight")
        derecha = activa()
        teclado.press("ArrowDown")
        abajo = activa("(el) => el.parentElement.dataset.titulo")
        teclado.press("Tab")
        tab = activa()
        teclado.press("Shift+Tab")
        self.assertEqual((derecha, abajo, tab, activa()), ("telefono", "Bruma", "cantidad", "telefono"))
        teclado.press("Home")
        self.assertTrue(activa("(el) => el.classList.contains('dm-hoja-marca')"))
        self.assertEqual(hoja.locator('tbody td[tabindex="0"]').count(), 1)

        # Esc deshace sin mandar nada (gardenia) y deja el foco en la celda.
        saldo = celda("Ánfora", "saldo")
        saldo.focus()
        teclado.press("Enter")
        self.assertTrue(con_foco(editor))
        editor.fill("250")
        teclado.press("Escape")
        self.assertEqual(editor.count(), 0)
        self.assertTrue(con_foco(saldo))
        self.assertEqual(texto(saldo), "$100.00")

        # Tab guarda y se mueve; la celda toma el texto del servidor.
        teclado.press("Enter")
        editor.fill("$1,250.5")
        teclado.press("Tab")
        self.assertEqual(activa(), "vence")
        esperar(
            "(el) => el.dataset.original === '1250.50' && !el.classList.contains('dm-hoja-guardando')",
            saldo.element_handle(),
        )
        self.assertEqual(texto(saldo), "$1,250.50")

        # Una letra empieza a editar; el 400 deja la celda en error sin perder lo tecleado; Esc vuelve al guardado.
        saldo.focus()
        teclado.press("a")
        self.assertEqual(editor.input_value(), "a")
        teclado.press("Enter")
        esperar(
            "(el) => el.classList.contains('dm-hoja-error') && el.querySelector('.dm-hoja-editor')",
            saldo.element_handle(),
        )
        self.assertIn("no es una cantidad", saldo.locator(".dm-hoja-error-texto").text_content())
        self.assertEqual(editor.input_value(), "a")
        teclado.press("Escape")
        self.assertEqual(texto(saldo), "$1,250.50")
        self.assertNotIn("dm-hoja-error", saldo.get_attribute("class"))

        # Conflicto: toma el valor de la otra persona, conserva lo tecleado y guardar otra vez lo deja.
        Cuenta.objects.filter(nombre="Ánfora").update(saldo=Decimal("999"))  # otra persona, desde otra sesión
        saldo.focus()
        teclado.press("Enter")
        editor.fill("300")
        teclado.press("Enter")
        esperar(
            "(el) => el.classList.contains('dm-hoja-error') && el.querySelector('.dm-hoja-editor')",
            saldo.element_handle(),
        )
        self.assertIn("$999.00", saldo.locator(".dm-hoja-error-texto").text_content())
        self.assertEqual(saldo.get_attribute("data-original"), "999.00")
        self.assertEqual(editor.input_value(), "300")
        teclado.press("Enter")
        esperar("(el) => el.dataset.original === '300.00'", saldo.element_handle())
        self.assertEqual(texto(saldo), "$300.00")

        # Lista, FK con búsqueda sin acentos, clic edita y salir de la celda guarda.
        estado = celda("Cedro", "estado")
        estado.focus()
        teclado.press("Enter")
        editor.select_option("en_proceso")  # elegir la opción (change sin flechas) guarda
        esperar("(el) => el.dataset.original === 'en_proceso'", estado.element_handle())
        self.assertEqual(texto(estado), "En proceso")

        responsable = celda("Ánfora", "responsable")
        responsable.focus()
        teclado.press("Enter")
        editor.press_sequentially("perez")
        opciones = hoja.locator(".dm-hoja-lista [role=option]")
        esperar("() => document.querySelectorAll('.dm-hoja-lista [role=option]').length === 1")
        self.assertEqual(opciones.all_text_contents(), ["Laura Pérez"])
        teclado.press("Enter")
        esperar("(el) => el.dataset.original !== ''", responsable.element_handle())
        self.assertEqual(texto(responsable), "Laura Pérez")

        nombre = celda("Bruma", "nombre")
        nombre.click()
        self.assertTrue(con_foco(editor), "un clic edita")
        editor.fill("Bruma Norte")
        celda("Cedro", "nombre").focus()
        esperar("(el) => el.dataset.original === 'Bruma Norte'", nombre.element_handle())
        self.assertEqual(texto(nombre), "Bruma Norte")

        # Masivo: Mayús+clic elige el rango, confirma con el conteo y pinta lo que cambió.
        def marca(fila):
            return hoja.locator(f'tbody tr[data-titulo="{fila}"] [data-dm-hoja-marca]')

        marca("Ánfora").click()
        marca("Cedro").click(modifiers=["Shift"])
        barra = hoja.locator("[data-dm-hoja-barra]")
        elegidas = hoja.locator('tbody tr[aria-selected="true"]').count()
        conteo = barra.locator("[data-dm-hoja-conteo]").text_content()
        self.assertEqual((elegidas, barra.is_visible(), conteo), (3, True, "3 filas elegidas"))
        barra.locator("[data-dm-hoja-campo]").select_option("activa")
        barra.locator("[data-dm-hoja-valor] select").select_option("no")
        barra.locator("[data-dm-hoja-aplicar]").click()
        dialogo = p.locator("dialog.dm-confirmar[open]")
        dialogo.wait_for()
        self.assertEqual(dialogo.locator("h2").text_content(), "¿Cambiar Activa a «No» en 3 filas?")
        self.assertIn("si una no acepta el valor, no cambia ninguna", dialogo.locator("p").first.text_content())
        dialogo.locator("[data-dm-confirmar-si]").click()
        barra.wait_for(state="hidden")
        self.assertEqual([texto(celda(n, "activa")) for n in ("Ánfora", "Bruma", "Cedro")], ["No", "No", "No"])
        self.assertIn("Se cambió «Activa» en 3 filas.", p.locator(".dm-toast").first.text_content())
        anfora = Cuenta.objects.get(nombre="Ánfora")
        self.assertEqual((anfora.saldo, anfora.responsable, anfora.activa), (Decimal("300.00"), self.laura, False))
        self.assertEqual(Cuenta.objects.filter(activa=False).count(), 3)
        self.assertTrue(Cuenta.objects.filter(nombre="Bruma Norte").exists())
