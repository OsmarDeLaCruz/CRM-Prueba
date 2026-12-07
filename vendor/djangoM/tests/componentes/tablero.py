"""Catálogo: tablero kanban con arrastre (djangom.tablero), con su página y su prueba en Chromium.

La declaración es la de las pruebas del módulo (`tests.tablero_urls.TableroEncargos`: «Sin revisar» se niega en
«Listos», «Fijo» no se mueve, «Lento» tarda) con columnas propias para el caso largo y sin permisos, para que la
página la vea cualquiera con sesión. Lo que ya prueba tests/test_tablero.py (doble movimiento, columna que pide datos,
regreso ante el error) no se repite aquí; esto cubre ratón a columna vacía, teclado puro, toque, caso largo, el
movimiento del resalte y «Deshacer» (ratón, Ctrl+Z, solo el último, el que niega el servidor). Doc:
docs/componentes/tablero.md.
"""

import os

from django.contrib.auth import get_user_model

from djangom.tablero import Columna, MovimientoNegado
from tests import tablero_urls
from tests.app_prueba.models import Encargo
from tests.componentes import Pagina
from tests.navegador_util import congelar_en, movimiento_reducido

TITULO = "Tablero kanban"
RESUMEN = "Columnas con arrastre (ratón, dedo y teclado), columna vacía como destino y resalte de la tarjeta movida."
LARGO = "Revisión del contrato de arrendamiento de la bodega de la sucursal poniente con el área jurídica"
COLUMNA_LARGA = "En revisión con el cliente y el área de cobranza"
OCULTAS = 120
# Con «negar_regreso», el servidor no deja volver a «Nuevos»: el «Deshacer» que falla.
CATALOGO = {"negar_regreso": False}
NEGADO = "Lo que salió de «Nuevos» ya no regresa."


class TableroCatalogo(tablero_urls.TableroEncargos):
    titulo = TITULO
    plantilla = "componentes/tablero.html"
    columnas = [
        Columna("nuevo", "Nuevos"),
        Columna("en_curso", "En curso", "activo"),
        Columna("revision", COLUMNA_LARGA, "aviso", vacia="Nada por revisar."),
        Columna("listo", "Listos", "bien", vacia="Suelta aquí lo terminado."),
    ]
    permiso_ver = permiso_mover = None
    alcance = False

    def url_mas(self, request, columna):
        return None

    def mover(self, objeto, destino, usuario):
        if CATALOGO["negar_regreso"] and destino == "nuevo":
            raise MovimientoNegado(NEGADO)
        return super().mover(objeto, destino, usuario)

    def contexto(self, request):
        return {"titulo": TITULO, "resumen": RESUMEN}


urlpatterns = TableroCatalogo.rutas("tablero")

ALARGAR = ".dm-tablero-tarjeta.dm-tablero-recien { animation-duration: 8s !important; }"
SOMBRA = "(t) => getComputedStyle(t).boxShadow"
COLUMNA = "(t) => t.closest('[data-dm-columna]').dataset.dmColumna"
CONTEOS = """() => Object.fromEntries([...document.querySelectorAll('[data-dm-tablero] [data-dm-columna]')]
  .map((c) => [c.dataset.dmColumna, c.querySelector('h2 [data-dm-conteo]').textContent.trim()]))"""
LUGAR = """(t) => { const e = document.querySelector(`[data-dm-tablero] [data-dm-titulo="${t}"]`);
  return [e.closest('[data-dm-columna]').dataset.dmColumna, [...e.parentElement.children].indexOf(e)]; }"""
DESHACER = ".dm-toast:not([data-dm-saliendo]) [data-dm-deshacer]"
EN_COLUMNA = """([t, c]) => { const e = document.querySelector(`[data-dm-tablero] [data-dm-titulo="${t}"]`);
  return !!e && e.closest('[data-dm-columna]').dataset.dmColumna === c && !e.getAttribute('aria-busy'); }"""


class TableroTests(Pagina):
    """Carga limpia, caso largo, ratón a columna vacía, teclado puro, toque, movimiento del resalte y capturas."""

    componente = "tablero"
    tolerar = (r"Failed to load resource: the server responded with a status of 400",)  # el «Deshacer» negado

    def setUp(self):
        super().setUp()
        tablero_urls.ESTADO["movimientos"] = 0
        CATALOGO["negar_regreso"] = False
        self.admin = get_user_model().objects.create_superuser("admin", "admin@ejemplo.test", "x")
        filas = [
            ("Uno", "nuevo"),
            ("Dos", "nuevo"),
            ("Fijo", "nuevo"),
            (LARGO, "en_curso"),
            ("Sin revisar", "revision"),
        ]
        filas += [(f"Encargo {n}", "nuevo") for n in range(OCULTAS)]
        Encargo.objects.bulk_create(Encargo(titulo=t, etapa=e, alta=n) for n, (t, e) in enumerate(filas))

    def abrir_tablero(self):
        p = self.abrir_pagina(usuario=self.admin)
        self.esperar_listo("[data-dm-tablero]", "tablero/tablero")
        return p

    def tarjeta(self, titulo):
        return self.pagina.locator(f'[data-dm-tablero] [data-dm-tarjeta][data-dm-titulo="{titulo}"]')

    def esperar_en(self, titulo, columna):
        self.pagina.wait_for_function(EN_COLUMNA, arg=[titulo, columna])

    def etapa(self, titulo):
        return Encargo.objects.get(titulo=titulo).etapa

    def arrastrar(self, titulo, destino):
        """Ratón de Playwright: Sortable (forceFallback) sigue los eventos de puntero del documento."""
        a = self.tarjeta(titulo).bounding_box()
        b = self.pagina.locator(f'[data-dm-tablero] [data-dm-columna="{destino}"] [data-dm-lista]').bounding_box()
        x0, y0, x1, y1 = a["x"] + 30, a["y"] + 12, b["x"] + b["width"] / 2, b["y"] + 40
        m = self.pagina.mouse
        m.move(x0, y0)
        m.down()
        for i in range(1, 13):
            self.pagina.wait_for_timeout(30)
            m.move(x0 + (x1 - x0) * i / 12, y0 + (y1 - y0) * i / 12)
        self.pagina.wait_for_timeout(150)
        m.up()

    def test_estados_y_caso_largo(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_tablero()
            self.assertEqual(
                p.evaluate(CONTEOS),
                {"nuevo": str(OCULTAS + 3), "en_curso": "1", "revision": "1", "listo": "0"},
                "el conteo suma las ocultas (tres dígitos)",
            )
            self.assertIn(f"Y {OCULTAS} más", p.locator('[data-dm-columna="nuevo"] .dm-tablero-mas').text_content())
            vacia = p.locator('[data-dm-tablero] [data-dm-columna="listo"] [data-dm-lista]').evaluate(
                "(l) => { const a = getComputedStyle(l, '::after'); return [a.content, a.borderTopStyle]; }"
            )
            self.assertEqual(vacia, ['"Suelta aquí lo terminado."', "dashed"], "la columna vacía es destino visible")
            self.assertEqual(self.tarjeta("Fijo").locator("[data-dm-mover]").count(), 0, "la fija no trae «Mover a…»")
            medida = p.evaluate(
                """(t) => { const e = document.querySelector(`[data-dm-tablero] [data-dm-titulo="${t}"]`);
                  const h = document.querySelector('[data-dm-tablero] [data-dm-columna="revision"] h2');
                  return {tarjeta: e.scrollWidth - e.clientWidth, titulo: h.scrollWidth - h.clientWidth,
                          pagina: document.documentElement.scrollWidth - innerWidth}; }""",
                LARGO,
            )
            self.assertEqual(medida, {"tarjeta": 0, "titulo": 0, "pagina": 0}, (ancho, "algo se desborda"))
            self.assertEqual(p.locator("[data-estado=clases] .dm-tablero-tarjeta").count(), 4)

    def test_raton_a_columna_vacia_y_hover(self):
        p = self.abrir_tablero()
        uno = self.tarjeta("Uno")
        sel = '[data-dm-tablero] [data-dm-titulo="Uno"]'
        reposo, antes = uno.evaluate("(t) => getComputedStyle(t).borderTopColor"), self.caja(sel)
        uno.hover()
        self.assertNotEqual(uno.evaluate("(t) => getComputedStyle(t).borderTopColor"), reposo, "hover sin borde")
        self.assertEqual(antes, self.caja(sel), "el hover movió la tarjeta")
        self.assertEqual(uno.evaluate("(t) => getComputedStyle(t).cursor"), "grab")
        self.arrastrar("Uno", "listo")
        self.esperar_en("Uno", "listo")
        self.assertEqual(self.etapa("Uno"), "listo")
        self.assertEqual(p.evaluate(CONTEOS)["listo"], "1")
        self.assertIn("dm-tablero-recien", uno.get_attribute("class"))
        # La fija no se arrastra.
        p.wait_for_timeout(400)  # el clic justo después de soltar no cuenta
        self.arrastrar("Fijo", "en_curso")
        p.wait_for_timeout(300)
        self.assertEqual(self.tarjeta("Fijo").evaluate(COLUMNA), "nuevo")
        self.assertEqual(self.etapa("Fijo"), "nuevo")

    def test_teclado_sin_raton(self):
        p = self.abrir_tablero()
        p.locator('[data-dm-tablero] [data-dm-titulo="Dos"] .dm-tablero-enlace').focus()
        p.keyboard.press("Tab")
        boton = self.tarjeta("Dos").locator("[data-dm-mover]")
        self.assertTrue(boton.evaluate("(b) => b === document.activeElement"))
        p.keyboard.press("Enter")
        p.wait_for_function("() => document.querySelector('[data-dm-menu]').open")
        p.keyboard.press("Escape")
        p.wait_for_function("() => !document.querySelector('[data-dm-menu]').open")
        self.assertTrue(boton.evaluate("(b) => b === document.activeElement"), "Esc devuelve el foco a «Mover a…»")
        self.assertEqual(tablero_urls.ESTADO["movimientos"], 0)
        p.keyboard.press("Enter")
        p.wait_for_function("() => document.activeElement.dataset.dmDestino === 'en_curso'")
        p.keyboard.press("Tab")
        p.keyboard.press("Tab")  # «Listos», la columna vacía
        self.assertEqual(p.evaluate("() => document.activeElement.dataset.dmDestino"), "listo")
        p.keyboard.press("Enter")
        self.esperar_en("Dos", "listo")
        self.assertTrue(boton.evaluate("(b) => b === document.activeElement"), "el foco sigue a la tarjeta")
        self.assertEqual(self.etapa("Dos"), "listo")

    def test_menu_reabierto_antes_de_su_close(self):
        """El close de un <dialog> llega en otra tarea: Esc y Enter seguidos reabrían el menú antes, y ese close rezagado
        lo olvidaba; el destino elegido no hacía nada y el menú quedaba abierto (1 de 4 en test_teclado_sin_raton)."""
        p = self.abrir_tablero()
        p.evaluate(
            """() => { const b = document.querySelector('[data-dm-tablero] [data-dm-titulo="Dos"] [data-dm-mover]');
              const d = document.querySelector('[data-dm-menu]');
              b.click(); d.close(); b.click(); }"""
        )
        p.wait_for_timeout(50)  # que corra el close rezagado
        self.assertTrue(p.evaluate("() => document.querySelector('[data-dm-menu]').open"))
        p.locator('[data-dm-menu] [data-dm-destino="listo"]').click()
        self.esperar_en("Dos", "listo")
        self.assertFalse(p.evaluate("() => document.querySelector('[data-dm-menu]').open"))
        self.assertEqual(self.etapa("Dos"), "listo")

    def test_toque_mantener_y_arrastrar(self):
        """Con el dedo: mantener (150 ms) y arrastrar mueve; deslizar sin mantener no; «Mover a…» con un toque."""
        self.contexto.close()
        self.contexto = self.navegador.new_context(
            viewport={"width": 1200, "height": 900}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        self.pagina = self.nueva_pagina()
        p = self.abrir_tablero()
        cdp = self.contexto.new_cdp_session(p)

        def toque(tipo, x=0, y=0):
            puntos = [] if tipo == "touchEnd" else [{"x": x, "y": y, "id": 1}]
            cdp.send("Input.dispatchTouchEvent", {"type": tipo, "touchPoints": puntos})

        a = self.tarjeta("Uno").bounding_box()
        b = p.locator('[data-dm-tablero] [data-dm-columna="listo"] [data-dm-lista]').bounding_box()
        x0, y0, x1, y1 = a["x"] + 30, a["y"] + 14, b["x"] + b["width"] / 2, b["y"] + 40
        toque("touchStart", x0, y0)
        p.wait_for_timeout(300)  # mantener más que el delay de 150 ms
        for i in range(1, 16):
            p.wait_for_timeout(30)
            toque("touchMove", x0 + (x1 - x0) * i / 15, y0 + (y1 - y0) * i / 15)
        p.wait_for_timeout(150)
        toque("touchEnd")
        self.esperar_en("Uno", "listo")
        self.assertEqual(self.etapa("Uno"), "listo")
        # Deslizar sin mantener desplaza; no arrastra.
        c = self.tarjeta("Dos").bounding_box()
        toque("touchStart", c["x"] + 30, c["y"] + 14)
        # Sin pausas entre pasos: el gesto debe durar menos que el delay de 150 ms de Sortable (tablero.js), y con un
        # reloj de pared entre pasos una CI lenta lo alcanzaba y el deslizar contaba como mantener.
        for i in range(1, 8):
            toque("touchMove", c["x"] + 30 + i * 60, c["y"] + 14)
        toque("touchEnd")
        p.wait_for_timeout(400)
        self.assertEqual(self.tarjeta("Dos").evaluate(COLUMNA), "nuevo", "deslizar no es arrastrar")
        self.tarjeta("Dos").locator("[data-dm-mover]").tap()
        p.locator('[data-dm-menu] [data-dm-destino="en_curso"]').tap()
        self.esperar_en("Dos", "en_curso")
        self.assertEqual(self.etapa("Dos"), "en_curso")

    def test_movimiento_del_resalte(self):
        """`dm-tablero-recien`, un anillo que se desvanece. Alargado a 8 s: a media animación el anillo va a medias y
        la tarjeta no se mueve ni cambia de tamaño; con movimiento reducido el anillo queda fijo, sin animar."""
        p = self.abrir_tablero()
        uno, dos = self.tarjeta("Uno"), self.tarjeta("Dos")
        reposo = dos.evaluate(SOMBRA)
        self.assertEqual(uno.evaluate(SOMBRA), reposo)
        p.add_style_tag(content=ALARGAR)
        self.arrastrar("Uno", "listo")
        self.esperar_en("Uno", "listo")
        sel = '[data-dm-tablero] [data-dm-titulo="Uno"]'
        anim = uno.evaluate("(t) => [getComputedStyle(t).animationName, getComputedStyle(t).animationTimingFunction]")
        self.assertEqual(anim, ["dm-tablero-recien", "ease-out"])
        self.assertEqual(congelar_en(p, sel, 100), 1, "la tarjeta no tiene su animación")
        caja, inicio = self.caja(sel), uno.evaluate(SOMBRA)
        congelar_en(p, sel, 900)
        medio = uno.evaluate(SOMBRA)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator('[data-dm-tablero] [data-dm-columna="listo"]').screenshot(
                path=os.path.join(carpeta, "tablero-recien-medio.png")
            )
        self.assertNotIn(medio, (inicio, reposo), "el anillo no se desvanece poco a poco")
        self.assertEqual(caja, self.caja(sel), "la tarjeta brincó mientras se resaltaba")
        # tablero.js quita la clase a los 1.6 s: con la animación alargada se corta ahí y vuelve la sombra de reposo.
        p.wait_for_function("(s) => !document.querySelector(s).classList.contains('dm-tablero-recien')", arg=sel)
        self.assertEqual(uno.evaluate(SOMBRA), reposo)
        self.assertEqual(caja, self.caja(sel))
        movimiento_reducido(p, "reduce")
        dos.locator("[data-dm-mover]").click()
        p.locator('[data-dm-menu] [data-dm-destino="en_curso"]').click()
        self.esperar_en("Dos", "en_curso")
        self.assertEqual(dos.evaluate("(t) => getComputedStyle(t).animationName"), "none")
        fija = dos.evaluate(SOMBRA)
        p.wait_for_timeout(500)
        self.assertEqual(fija, dos.evaluate(SOMBRA), "con movimiento reducido el anillo no se anima")
        self.assertIn("0px 0px 0px 3px", fija)

    def avisos(self):
        return self.pagina.eval_on_selector_all(".dm-toast .dm-toast-texto", "(s) => s.map((e) => e.textContent)")

    def test_deshacer_con_raton(self):
        """Arrastrar y «Deshacer» en el aviso: la tarjeta vuelve a su columna y a su lugar, y el servidor lo guarda."""
        p = self.abrir_tablero()
        self.assertEqual(p.evaluate(LUGAR, "Dos"), ["nuevo", 1])
        self.arrastrar("Dos", "listo")
        self.esperar_en("Dos", "listo")
        boton = p.locator(DESHACER)
        boton.wait_for()
        self.assertEqual(boton.text_content(), "Deshacer")
        self.assertEqual(boton.get_attribute("aria-keyshortcuts"), "Control+Z Meta+Z")
        self.assertIn(p.locator(".dm-toast .dm-tablero-atajo").text_content(), ("Ctrl+Z", "⌘Z"))
        self.assertEqual(p.evaluate(CONTEOS)["listo"], "1")
        p.wait_for_timeout(400)  # el clic justo después de soltar no cuenta como clic en una tarjeta
        boton.click()
        self.esperar_en("Dos", "nuevo")
        self.assertEqual(p.evaluate(LUGAR, "Dos"), ["nuevo", 1], "no volvió a su lugar dentro de la columna")
        self.assertEqual(self.etapa("Dos"), "nuevo")
        self.assertEqual(tablero_urls.ESTADO["movimientos"], 2, "deshacer viaja por el mismo endpoint de mover")
        self.assertEqual(p.evaluate(CONTEOS)["listo"], "0")
        p.wait_for_function(
            "() => [...document.querySelectorAll('.dm-toast-texto')].some((e) => "
            "e.textContent.startsWith('Se deshizo'))"
        )
        self.assertEqual(p.locator(DESHACER).count(), 0, "tras deshacer no queda otro «Deshacer»")

    def test_deshacer_con_ctrl_z_solo_el_ultimo(self):
        """Teclado puro: «Mover a…», Ctrl+Z regresa la tarjeta con el foco en ella. Otro movimiento le quita el
        «Deshacer» al anterior, y Ctrl+Z dentro de un campo de texto no mueve nada."""
        p = self.abrir_tablero()
        self.tarjeta("Uno").locator("[data-dm-mover]").click()
        p.locator('[data-dm-menu] [data-dm-destino="listo"]').click()
        self.esperar_en("Uno", "listo")
        p.locator(DESHACER).wait_for()
        boton = self.tarjeta("Dos").locator("[data-dm-mover]")
        boton.focus()
        p.keyboard.press("Enter")
        p.wait_for_function("() => document.activeElement.dataset.dmDestino === 'en_curso'")
        p.keyboard.press("Enter")
        self.esperar_en("Dos", "en_curso")
        p.wait_for_function(f"() => document.querySelectorAll('{DESHACER}').length === 1")
        self.assertEqual(len(self.avisos()), 2, "el aviso anterior se queda, sin su «Deshacer»")
        # Dentro de un campo, Ctrl+Z es del campo.
        p.evaluate("() => { const i = document.createElement('input'); i.id = 'campo'; document.body.append(i); }")
        p.locator("#campo").focus()
        p.keyboard.press("Control+z")
        p.wait_for_timeout(300)
        self.assertEqual(p.evaluate(LUGAR, "Dos")[0], "en_curso")
        boton.focus()
        p.keyboard.press("Control+z")
        self.esperar_en("Dos", "nuevo")
        self.assertEqual(p.evaluate(LUGAR, "Dos"), ["nuevo", 0], "Uno salió: Dos vuelve a ser la primera")
        self.assertTrue(boton.evaluate("(b) => b === document.activeElement"), "el foco siguió a la tarjeta")
        self.assertEqual(self.etapa("Dos"), "nuevo")
        p.keyboard.press("Control+z")  # ya no hay qué deshacer: Uno se queda en «Listos»
        p.wait_for_timeout(300)
        self.assertEqual(p.evaluate(LUGAR, "Uno")[0], "listo")
        self.assertEqual(self.etapa("Uno"), "listo")
        self.assertEqual(tablero_urls.ESTADO["movimientos"], 3)

    def test_deshacer_con_teclado_en_el_aviso(self):
        """Tab hasta «Deshacer» y Enter: el aviso se va y el foco pasa a la tarjeta, no a <main>."""
        p = self.abrir_tablero()
        self.tarjeta("Uno").locator("[data-dm-mover]").click()
        p.locator('[data-dm-menu] [data-dm-destino="en_curso"]').click()
        self.esperar_en("Uno", "en_curso")
        p.locator(DESHACER).focus()
        p.keyboard.press("Shift+Tab")
        p.keyboard.press("Tab")  # foco visible de teclado en el botón
        self.assertTrue(p.locator(DESHACER).evaluate("(b) => b === document.activeElement"))
        p.keyboard.press("Enter")
        self.esperar_en("Uno", "nuevo")
        self.assertTrue(
            self.tarjeta("Uno").locator("[data-dm-mover]").evaluate("(b) => b === document.activeElement"),
            "el foco no volvió a la tarjeta",
        )

    def test_ctrl_z_con_el_foco_fuera_lo_devuelve_a_la_tarjeta(self):
        """Consejo 0.14.0, 2026-11-25: Ctrl+Z pulsa «Deshacer» con un click() programático sobre un botón sin foco, y
        la captura leía `:focus-visible` como falso; el foco no volvía a la tarjeta en el camino 100 % teclado."""
        p = self.abrir_tablero()
        boton = self.tarjeta("Uno").locator("[data-dm-mover]")
        boton.focus()
        p.keyboard.press("Enter")
        p.wait_for_function("() => document.activeElement.dataset.dmDestino === 'en_curso'")
        p.keyboard.press("Enter")
        self.esperar_en("Uno", "en_curso")
        p.locator(DESHACER).wait_for()
        self.tarjeta("Dos").locator(".dm-tablero-enlace").focus()  # el teclado siguió a otra tarjeta
        p.keyboard.press("Control+z")
        self.esperar_en("Uno", "nuevo")
        self.assertTrue(boton.evaluate("(b) => b === document.activeElement"), "el foco no volvió a la tarjeta")

    def test_deshacer_cuando_la_tarjeta_cambio_avisa(self):
        """Consejo 0.14.0, 2026-11-25: si la tarjeta ya no está donde la dejó el movimiento, «Deshacer» no hacía nada y
        nucleo.js ya había cerrado el aviso: el clic se perdía en silencio. Ahora lo dice."""
        p = self.abrir_tablero()
        self.tarjeta("Uno").locator("[data-dm-mover]").click()
        p.locator('[data-dm-menu] [data-dm-destino="listo"]').click()
        self.esperar_en("Uno", "listo")
        p.locator(DESHACER).wait_for()
        # Otra cosa (htmx, otro script) la cambió de columna sin pasar por el tablero.
        p.evaluate(
            """() => document.querySelector('[data-dm-columna="en_curso"] [data-dm-lista]')
              .append(document.querySelector('[data-dm-tablero] [data-dm-titulo="Uno"]'))"""
        )
        p.wait_for_timeout(400)
        p.locator(DESHACER).click()
        p.locator('.dm-toast[data-tono="aviso"]').wait_for()
        self.assertIn("Ya no se puede deshacer", p.locator('.dm-toast[data-tono="aviso"]').text_content())
        self.assertEqual(tablero_urls.ESTADO["movimientos"], 1, "no se mandó nada al servidor")
        self.assertEqual(self.etapa("Uno"), "listo")

    def test_deshacer_que_niega_el_servidor(self):
        """Si el servidor no deja regresar, la tarjeta se queda donde quedó y el aviso de error trae el motivo."""
        p = self.abrir_tablero()
        self.tarjeta("Uno").locator("[data-dm-mover]").click()
        p.locator('[data-dm-menu] [data-dm-destino="en_curso"]').click()
        self.esperar_en("Uno", "en_curso")
        p.locator(DESHACER).wait_for()
        CATALOGO["negar_regreso"] = True
        p.locator(DESHACER).click()
        p.locator('.dm-toast[data-tono="error"]').wait_for()
        self.esperar_en("Uno", "en_curso")
        self.assertIn(NEGADO, p.locator('.dm-toast[data-tono="error"]').text_content())
        self.assertEqual(self.etapa("Uno"), "en_curso")
        self.assertEqual(p.evaluate(CONTEOS)["en_curso"], "2")
        self.assertEqual(p.locator(DESHACER).count(), 0)

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.abrir_tablero()  # deja la sesión en el contexto
        self.assertEqual(len(self.capturas()), 3)
