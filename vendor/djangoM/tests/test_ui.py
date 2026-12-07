"""djangom.ui: el marco djangom/base.html, la plantilla base del proyecto (PLANTILLA_BASE) y ui.css con el contrato.

Contrato en docs/dominio.md, «Componentes de djangom.ui»: otros módulos ya escriben plantillas contra esos bloques y
esas clases, así que estas pruebas fallan si alguno desaparece.
"""

import re
from pathlib import Path

from django.template import engines
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

import djangom.ui
from djangom.ui import plantilla_base
from djangom.ui.contexto import ui
from tests.ui_urls import ORDEN_JS

CSS = Path(djangom.ui.__file__).parent / "static" / "djangom" / "ui" / "ui.css"

CLASES = """
    dm-pagina dm-encabezado dm-acciones dm-btn dm-btn-primario dm-btn-peligro dm-btn-chico dm-tabla dm-form dm-campo
    dm-errores dm-ayuda dm-chip dm-tarjeta dm-aviso dm-vacio dm-filtros dm-paginacion dm-dl dm-cifra
""".split()
TONOS = ("bien", "aviso", "error", "neutro", "activo")


def pintar(fuente: str, **contexto) -> str:
    """Renderiza una plantilla que extiende la base, con los context processors de los settings."""
    return engines["django"].from_string(fuente).render(contexto, RequestFactory().get("/"))


def sin_comentarios(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


class BaseTest(SimpleTestCase):
    def test_marco_html5_en_espanol_con_viewport_y_ui_css(self):
        html = pintar('{% extends "djangom/base.html" %}')
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn('<html lang="es">', html)
        self.assertIn('name="viewport" content="width=device-width, initial-scale=1"', html)
        self.assertIn("djangom/ui/ui.css", html)
        self.assertIn('class="dm-pagina"', html)
        self.assertIn('id="dm-contenido"', html)

    def test_carga_app_css_despues_de_ui_css_y_los_js_diferidos_en_orden(self):
        """El orden de los JS importa (nucleo.js lo explica) y es el mismo que usa la prueba en Chrome."""
        html = pintar('{% extends "djangom/base.html" %}')
        self.assertLess(html.index("djangom/ui/ui.css"), html.index("djangom/ui/app.css"))
        cargados = re.findall(r'<script src="[^"]*djangom/ui/([a-z]+\.js)" defer></script>', html)
        self.assertEqual(tuple(cargados), ORDEN_JS)

    def test_data_usuario_solo_con_sesion(self):
        """borradores.js lo usa para no restaurar el borrador de otra persona; sin sesión no va el atributo."""
        self.assertNotIn("data-usuario", pintar('{% extends "djangom/base.html" %}'))

        class Usuario:
            pk = 7
            is_authenticated = True

        peticion = RequestFactory().get("/")
        peticion.user = Usuario()
        html = engines["django"].from_string('{% extends "djangom/base.html" %}').render({}, peticion)
        self.assertIn('<body class="dm-cuerpo" data-usuario="7"', html)

    def test_bloques_sobreescribibles(self):
        html = pintar(
            '{% extends "djangom/base.html" %}'
            "{% block title %}Título de pestaña{% endblock %}"
            '{% block cabeza %}<link rel="stylesheet" href="/propio.css">{% endblock %}'
            '{% block navegacion %}<nav aria-label="Principal">Menú</nav>{% endblock %}'
            "{% block encabezado %}Clientes{% endblock %}"
            '{% block acciones %}<a class="dm-btn" href="/nuevo">Nuevo</a>{% endblock %}'
            "{% block contenido %}<p>Cuerpo</p>{% endblock %}"
        )
        self.assertIn("<title>Título de pestaña</title>", html)
        self.assertRegex(html, r'[a-z]+\.js" defer></script>\s*<link rel="stylesheet" href="/propio.css">\s*</head>')
        self.assertRegex(
            html, r'Saltar al contenido</a>\s*<nav aria-label="Principal">Menú</nav>\s*<div class="dm-pagina">'
        )
        self.assertIn("<h1>Clientes</h1>", html)
        self.assertIn('<div class="dm-acciones"><a class="dm-btn" href="/nuevo">Nuevo</a></div>', html)
        self.assertRegex(html, r'<main class="dm-contenido" id="dm-contenido" tabindex="-1">\s*<p>Cuerpo</p>')

    def test_sin_acciones_quedan_vacias(self):
        """Vacías de verdad: ui.css las oculta con :not(:has(*)) y el título toma todo el renglón."""
        html = pintar('{% extends "djangom/base.html" %}{% block encabezado %}Clientes{% endblock %}')
        self.assertIn('<div class="dm-acciones"></div>', html)
        self.assertIn("<h1>Clientes</h1>", html)

    def test_sin_titulo_ni_acciones_no_hay_encabezado(self):
        """coebsa: toda ficha con cabecera_registro pintaba un <h1></h1> y su .dm-encabezado vacíos."""
        html = pintar('{% extends "djangom/base.html" %}{% block encabezado %}  {% endblock %}')
        self.assertNotIn("<h1", html)
        self.assertNotIn("dm-encabezado", html)
        solo_acciones = pintar(
            '{% extends "djangom/base.html" %}{% block acciones %}<a href="/n">Nuevo</a>{% endblock %}'
        )
        self.assertNotIn("<h1", solo_acciones)
        self.assertIn('<div class="dm-acciones"><a href="/n">Nuevo</a></div>', solo_acciones)

    def test_titulo_escapado_una_sola_vez(self):
        html = pintar('{% extends "djangom/base.html" %}{% block encabezado %}{{ t }}{% endblock %}', t="A & <b>")
        self.assertIn("<h1>A &amp; &lt;b&gt;</h1>", html)

    def test_sin_mensajes_la_region_existe_y_va_vacia(self):
        """La región nace aunque no haya avisos: una región viva que aparece ya con texto no se anuncia."""
        html = pintar('{% extends "djangom/base.html" %}{% block contenido %}X{% endblock %}')
        region = re.search(r'<div class="dm-mensajes" role="status">(.*?)</div>', html, re.S)
        self.assertIsNotNone(region)
        self.assertEqual(region.group(1).strip(), "")

    @override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
    def test_mensajes_arriba_del_contenido_con_su_tono(self):
        html = self.client.get("/muestra/?avisos=1").content.decode()
        region = re.search(r'<div class="dm-mensajes" role="status">(.*?)</div>', html, re.S).group(1)
        self.assertIn('<p class="dm-aviso" data-tono="bien">Se guardó el registro.</p>', region)
        self.assertIn('<p class="dm-aviso" data-tono="aviso">Faltan datos de contacto.</p>', region)
        self.assertIn('<p class="dm-aviso" data-tono="error">No se pudo enviar el correo.</p>', region)
        self.assertIn('<p class="dm-aviso" data-tono="neutro">Hay una versión nueva.</p>', region)
        self.assertLess(html.index('class="dm-mensajes"'), html.index('id="dm-contenido"'))

    def test_mensajes_escapan_html(self):
        class Mensaje:
            level_tag = "error"

            def __str__(self):
                return "<script>x</script>"

        html = pintar('{% extends "djangom/base.html" %}', messages=[Mensaje()])
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html)
        self.assertNotIn("<script>x", html)


class PlantillaBaseTest(SimpleTestCase):
    def test_por_defecto_la_de_djangom(self):
        self.assertEqual(plantilla_base(), "djangom/base.html")
        self.assertEqual(ui(RequestFactory().get("/")), {"plantilla_base": "djangom/base.html"})

    @override_settings(DJANGOM={"PLANTILLA_BASE": "crm/base.html"})
    def test_la_del_proyecto(self):
        self.assertEqual(plantilla_base(), "crm/base.html")
        self.assertEqual(ui(RequestFactory().get("/"))["plantilla_base"], "crm/base.html")

    def test_extends_desde_el_contexto(self):
        html = pintar("{% extends plantilla_base %}{% block encabezado %}Desde el contexto{% endblock %}")
        self.assertIn("<h1>Desde el contexto</h1>", html)

    @override_settings(DJANGOM={"PLANTILLA_BASE": "djangom/importar/base.html"})
    def test_la_muestra_respeta_la_del_proyecto(self):
        """Cualquier plantilla con los mismos bloques sirve; aquí, el marco mínimo de importar."""
        html = render_to_string("djangom/ui/muestra.html", request=RequestFactory().get("/"))
        self.assertIn('class="dm-importar-pagina"', html)
        self.assertNotIn('class="dm-pagina"', html)
        self.assertIn('class="dm-tabla"', html)


@override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
class MuestraTest(SimpleTestCase):
    def test_renderiza_con_cada_componente(self):
        respuesta = self.client.get("/muestra/")
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        usadas = set(re.findall(r"dm-[a-z-]+", " ".join(re.findall(r'class="([^"]*)"', html))))
        for clase in CLASES:
            with self.subTest(clase=clase):
                self.assertIn(clase, usadas)
        for tono in TONOS:
            with self.subTest(tono=tono):
                self.assertIn(f'class="dm-chip" data-tono="{tono}"', html)

    def test_componentes_del_acabado(self):
        """Contrato premium (2026-11-01): botón fantasma, estados con punto, contador, tecla, vacío con ícono y fechas
        relativas con cada urgencia."""
        html = self.client.get("/muestra/").content.decode()
        for marca in ("dm-btn-fantasma", "dm-cuenta", "<kbd>", "dm-kbd", "dm-vacio-icono"):
            with self.subTest(marca=marca):
                self.assertIn(marca, html)
        for tono in ("bien", "aviso", "error", "info", "neutro"):
            with self.subTest(tono=tono):
                self.assertIn(f'class="dm-estado" data-tono="{tono}"', html)
        for urgencia in ("vencido", "hoy", "pronto", "lejos"):
            with self.subTest(urgencia=urgencia):
                self.assertIn(f'data-urgencia="{urgencia}"', html)

    def test_cada_celda_de_la_tabla_lleva_su_etiqueta(self):
        """En el teléfono la etiqueta sale de data-etiqueta: una celda sin ella sería un valor sin nombre."""
        html = self.client.get("/muestra/").content.decode()
        cuerpo = re.search(r"<tbody>(.*?)</tbody>", html, re.S).group(1)
        celdas = re.findall(r"<td[^>]*>", cuerpo)
        self.assertTrue(celdas)
        for celda in celdas:
            self.assertIn("data-etiqueta=", celda)


class CssTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.css = sin_comentarios(CSS.read_text(encoding="utf-8"))

    def test_declara_cada_clase_del_contrato(self):
        for clase in CLASES:
            with self.subTest(clase=clase):
                self.assertRegex(self.css, rf"\.{clase}(?![\w-])")

    def test_clases_del_acabado(self):
        for selector in (
            ".dm-btn-fantasma",
            ".dm-estado",
            ".dm-cuenta",
            ".dm-kbd",
            ".dm-cuando",
            ".dm-vacio-icono",
            ".dm-num",
        ):
            with self.subTest(selector=selector):
                self.assertRegex(self.css, rf"{re.escape(selector)}(?![\w-])")
        self.assertIn("@view-transition { navigation: auto; }", self.css)
        self.assertRegex(self.css, r"prefers-reduced-motion: reduce\) \{\s*@view-transition \{ navigation: none; \}")

    def test_tonos_del_chip(self):
        for tono in ("bien", "aviso", "error", "neutro", "activo"):
            with self.subTest(tono=tono):
                self.assertIn(f'.dm-chip[data-tono="{tono}"]', self.css)

    def test_tokens_iguales_a_los_de_los_otros_modulos(self):
        """Mismo nombre, mismo valor: el proyecto sobreescribe uno solo y cambia en todos los módulos."""
        tokens = dict(re.findall(r"(--dm-[a-z-]+):\s*([^;]+);", self.css.split("}")[0]))
        raiz = Path(djangom.ui.__file__).parent.parent
        for otro in (
            "importar/static/djangom/importar/importar.css",
            "periodo/static/djangom/periodo/periodo.css",
            "auditoria/static/djangom/auditoria/auditoria.css",
        ):
            css = sin_comentarios((raiz / otro).read_text(encoding="utf-8"))
            for nombre, valor in re.findall(r"(--dm-[a-z-]+):\s*([^;]+);", css.split("}")[0]):
                with self.subTest(archivo=otro, token=nombre):
                    self.assertEqual(tokens.get(nombre), valor.strip())

    def test_solo_ui_css_declara_tokens_en_root_con_especificidad(self):
        """T1-09/T3-04 (Versa, fina, comedores): un CSS de módulo cargado después de la marca del CRM redefinía --dm-*
        en :root y la pisaba. Fuera de ui.css, los tokens van en :where(:root), que no pesa: cualquier :root gana."""
        raiz = Path(djangom.ui.__file__).parent.parent
        revisados = 0
        for archivo in sorted(raiz.rglob("*.css")):
            if archivo == CSS:
                continue
            css = sin_comentarios(archivo.read_text(encoding="utf-8"))
            for selector, cuerpo in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
                if "--dm-" not in cuerpo or ":root" not in selector:
                    continue
                revisados += 1
                with self.subTest(archivo=str(archivo.relative_to(raiz)), selector=selector.strip()):
                    self.assertNotRegex(re.sub(r":where\([^)]*\)", "", selector), r":root")
        self.assertGreaterEqual(revisados, 6)  # importar, periodo, auditoria, exportar, documentos y riel

    def test_sr_only_vive_solo_en_ui_css(self):
        """T1-11 (fina): .dm-sr-only estaba en actividades, adjuntos y periodo, cada uno con su variante, y no en ui.css."""
        self.assertRegex(self.css, r"(?m)^\.dm-sr-only \{[^}]*clip: rect\(0, 0, 0, 0\)")
        raiz = Path(djangom.ui.__file__).parent.parent
        for archivo in sorted(raiz.rglob("*.css")):
            if archivo != CSS:
                with self.subTest(archivo=str(archivo.relative_to(raiz))):
                    self.assertNotRegex(sin_comentarios(archivo.read_text(encoding="utf-8")), r"\.dm-sr-only\s*[,{]")

    def test_summary_sin_eventos_en_sus_hijos(self):
        """T1-20, cimejal 7c09325: en Safari, un clic en el texto de un summary dejaba Tab atorado en él."""
        self.assertIn("summary * { pointer-events: none; }", self.css)

    def test_tabla_en_telefono_es_tarjeta_con_etiqueta(self):
        bloque = re.search(r"@media screen and \(max-width: 640px\) \{(.*?)\n\}", self.css, re.S).group(1)
        self.assertIn("content: attr(data-etiqueta)", bloque)
        self.assertRegex(
            bloque, r"\.dm-tabla tr[^{]*\{[^}]*display: block|\.dm-tabla, [^{]*\.dm-tabla tr[^{]*\{ display: block"
        )

    def test_todas_las_tarjetas_con_lineas_entre_renglones(self):
        """hatch-crm 2026-10-27: `tbody tr + tr > * { border-top: 0 }` pesaba más que `tr > * + *` y solo la primera
        tarjeta llevaba líneas. Solo la primera celda de cada tarjeta va sin línea."""
        bloque = re.search(r"@media screen and \(max-width: 640px\) \{(.*?)\n\}", self.css, re.S).group(1)
        self.assertIn(
            ".dm-tabla tbody tr + tr > :first-child, .dm-tabla tfoot tr > :first-child { border-top: 0; }", bloque
        )
        self.assertIn(".dm-tabla tr > * + * { border-top: 1px solid var(--dm-linea); }", bloque)
        self.assertNotIn("tbody tr + tr > *, ", bloque)

    def test_cifra_tabular_a_la_derecha(self):
        regla = re.search(r"^\.dm-cifra \{([^}]*)\}", self.css, re.M).group(1)
        self.assertIn("font-variant-numeric: tabular-nums", regla)
        self.assertIn("text-align: right", regla)

    def test_estados_de_los_botones(self):
        for selector in (".dm-btn:hover", ".dm-btn:focus-visible", ".dm-btn:disabled", '.dm-btn[aria-disabled="true"]'):
            with self.subTest(selector=selector):
                self.assertIn(selector, self.css)

    def test_campos_de_16px_en_el_telefono_y_44px_tactiles(self):
        """Safari en iPhone acerca la página al enfocar un campo de menos de 16 px (Creativo)."""
        self.assertRegex(self.css, r"@media \(max-width: 900px\), \(pointer: coarse\) \{[^@]*font-size: 16px")
        self.assertRegex(
            self.css, r"@media \(pointer: coarse\) \{\s*:root \{ --dm-control: 44px; --dm-control-chico: 44px; \}"
        )

    def test_impresion(self):
        self.assertIn("@media print", self.css)

    def test_sin_marca(self):
        """Sin fuentes ni imágenes propias: la marca la pone el proyecto en su :root (el comentario sí cita el origen)."""
        texto = self.css.lower()
        for marca in ("cimejal", "creativo", "jost", "source sans", "@font-face", "url("):
            with self.subTest(marca=marca):
                self.assertNotIn(marca, texto)


class CampoTest(SimpleTestCase):
    """djangom/ui/_campo.html, el campo único que sustituyó las copias de contactos, catálogo, actividades y documentos
    (revisión del 2026-10-16): cada caso que cubría alguna de ellas sigue saliendo igual."""

    def setUp(self):
        from django import forms

        class Form(forms.Form):
            nombre = forms.CharField(label="Nombre", help_text="Como aparece en la factura.")
            activo = forms.BooleanField(label="Activo", required=False)
            notas = forms.CharField(label="Notas", widget=forms.Textarea, required=False)
            tipo = forms.ChoiceField(
                label="Tipo", choices=[("a", "Uno"), ("b", "Dos")], widget=forms.RadioSelect, help_text="Elige uno."
            )

        self.form = Form(data={"nombre": "", "tipo": "a"})
        self.form.is_valid()

    def campo(self, nombre, **extra):
        return render_to_string("djangom/ui/_campo.html", {"campo": self.form[nombre], **extra})

    def test_texto_con_ayuda_y_errores_enlazados(self):
        html = self.campo("nombre", ancho="completo")
        self.assertIn('<div class="dm-campo" data-ancho="completo">', html)
        self.assertIn('<label for="id_nombre">Nombre</label>', html)
        self.assertIn('<p class="dm-ayuda" id="id_nombre_helptext">', html)
        self.assertIn('<ul class="dm-errores" id="id_nombre_error">', html)
        self.assertIn('aria-describedby="id_nombre_helptext id_nombre_error"', html)
        self.assertIn('aria-invalid="true"', html)

    def test_casilla_dentro_de_su_etiqueta(self):
        html = self.campo("activo")
        self.assertRegex(html, r'<label><input type="checkbox" name="activo"[^>]*> Activo</label>')
        self.assertNotIn("data-ancho", html)

    def test_textarea(self):
        self.assertRegex(self.campo("notas"), r'<label for="id_notas">Notas</label>\s*<textarea')

    def test_grupo_de_opciones_en_fieldset(self):
        html = self.campo("tipo")
        self.assertIn('<fieldset class="dm-campo dm-campo-opciones" aria-describedby="id_tipo_helptext">', html)
        self.assertIn("<legend>Tipo</legend>", html)
        self.assertTrue(html.rstrip().endswith("</fieldset>"))

    def test_opciones_en_renglon_en_ui_css(self):
        self.assertIn(".dm-campo-opciones > div { display: flex;", CSS.read_text())

    def test_sin_copias_en_los_modulos(self):
        """Una sola plantilla de campo: las copias de cada módulo ya se habían separado entre sí."""
        raiz = Path(djangom.ui.__file__).parent.parent
        copias = [p.relative_to(raiz) for p in raiz.glob("*/templates/**/_campo.html")]
        self.assertEqual(sorted(map(str, copias)), ["ui/templates/djangom/ui/_campo.html"])


class PestanasTest(SimpleTestCase):
    """hatch-crm 2026-10-27, ficha de cliente con pestañas: `elegir` y _pestanas.html, enlaces sin JS."""

    OPCIONES = [("datos", "Datos"), ("documentos", "Documentos"), ("historial", "Historial")]

    def elegir(self, url, **kw):
        from djangom.ui.pestanas import elegir

        return elegir(RequestFactory().get(url), self.OPCIONES, **kw)

    def test_por_defecto_la_primera_y_desconocida_tambien(self):
        for url in ("/", "/?pestana=", "/?pestana=nada"):
            with self.subTest(url=url):
                actual, pestanas = self.elegir(url)
                self.assertEqual(actual, "datos")
                self.assertEqual([p.actual for p in pestanas], [True, False, False])

    def test_conserva_la_consulta_y_quita_la_pagina(self):
        actual, pestanas = self.elegir("/?periodo=mes&pagina=3&page=2&pestana=historial&mes=2026-10")
        self.assertEqual(actual, "historial")
        self.assertEqual(pestanas[1].url, "?periodo=mes&pestana=documentos&mes=2026-10")
        self.assertEqual(pestanas[2].titulo, "Historial")
        self.assertTrue(pestanas[2].actual)

    def test_otro_parametro_y_sin_opciones(self):
        actual, pestanas = self.elegir("/?vista=historial&pestana=documentos", parametro="vista")
        self.assertEqual(actual, "historial")
        self.assertEqual(pestanas[0].url, "?vista=datos&pestana=documentos")
        from djangom.ui.pestanas import elegir

        self.assertEqual(elegir(RequestFactory().get("/"), []), ("", []))

    def test_plantilla_y_css(self):
        _, pestanas = self.elegir("/?pestana=documentos")
        html = render_to_string(
            "djangom/ui/_pestanas.html", {"pestanas": pestanas, "etiqueta": "Secciones del cliente"}
        )
        self.assertInHTML(
            '<nav class="dm-pestanas" aria-label="Secciones del cliente"><a href="?pestana=datos">Datos</a>'
            '<a href="?pestana=documentos" aria-current="page">Documentos</a>'
            '<a href="?pestana=historial">Historial</a></nav>',
            html,
        )
        self.assertNotIn("tablist", html)
        css = CSS.read_text()
        self.assertIn(".dm-pestanas {", css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn("min-height: 44px", css)

    def test_cuenta_opcional_junto_al_rotulo(self):
        """coebsa (lote del 2026-11-01): cuenta opcional en la pestaña; sin ella, igual que antes."""
        from djangom.ui.pestanas import elegir

        opciones = [
            ("datos", "Datos"),
            ("documentos", "Documentos", 4),
            ("pedidos", "Pedidos", 0),
            ("notas", "Notas", None),
        ]
        _, pestanas = elegir(RequestFactory().get("/"), opciones)
        self.assertEqual([p.cuenta for p in pestanas], [None, 4, 0, None])
        html = render_to_string("djangom/ui/_pestanas.html", {"pestanas": pestanas})
        self.assertIn('Documentos <span class="dm-cuenta">4</span></a>', html)
        self.assertIn('Pedidos <span class="dm-cuenta">0</span></a>', html)
        self.assertIn(">Datos</a>", html)
        self.assertIn(">Notas</a>", html)
        self.assertEqual(html.count("dm-cuenta"), 2)

    def test_actual_a_la_vista_e_indicio_de_mas(self):
        """hatch-crm 2026-10-27: a 390 px la barra cargaba al inicio con «Documentos» fuera y sin indicio de más.
        navegacion.js mueve solo el scrollLeft del nav (scrollIntoView movería la página) y pone data-dm-mas; ui.css
        pinta el degradado de ese lado."""
        css = sin_comentarios(CSS.read_text())
        for lado in ("inicio", "fin", "ambos"):
            with self.subTest(lado=lado):
                self.assertRegex(css, rf'\[data-dm-mas="{lado}"\] \{{\s*mask-image: linear-gradient')
        self.assertNotIn("data-desborde", css, "una sola marca de desborde: data-dm-mas")
        js = (CSS.parent / "navegacion.js").read_text()
        self.assertIn("[data-dm-vistas]", js, "la barra de vistas usa la misma función")
        self.assertIn("nav.querySelector('[aria-current=\"page\"]')", js)
        self.assertIn("nav.scrollLeft =", js)
        self.assertNotIn(".scrollIntoView(", js)
        self.assertIn("nav.dataset.dmMas", js)


class AutocompletarApagadoTest(SimpleTestCase):
    """T1-16, cimejal 65019d4: con Atrás, otra usuaria veía lo que escribió la anterior en un formulario que el
    navegador rellenaba solo. Todo <form method="post"> con un campo que se escribe o se elige lleva
    autocomplete="off"; los de entrar y cambiar contraseña no (el gestor de contraseñas los necesita), ni los de solo
    botón y campos ocultos."""

    EXENTAS = ("registration/", "portal/entrar.html", "portal/contrasena.html", "portal/recuperar.html")
    EDITABLE = re.compile(
        r'<textarea|<select|<input(?![^>]*type="(?:hidden|submit|button)")'
        r"|\{\{ *(?:form|f|campo|formulario)(?:\.\w+)* *\}\}|\{\{ *(?:form|f|campo)\.\w+"
        r'|\{% *include "[^"]*(?:campo|form)[^"]*"|\{% *for +\w+ +in +form'
    )

    def test_formularios_editables_lo_llevan(self):
        raiz = Path(djangom.ui.__file__).parent.parent
        revisados = 0
        for plantilla in sorted(raiz.rglob("templates/**/*.html")):
            nombre = str(plantilla.relative_to(raiz))
            if any(exenta in nombre for exenta in self.EXENTAS):
                continue
            texto = plantilla.read_text(encoding="utf-8")
            for m in re.finditer(r"<form\b[^>]*>", texto):
                etiqueta = m.group(0)
                fin = texto.find("</form>", m.end())
                cuerpo = texto[m.end() : fin if fin != -1 else len(texto)]
                if not re.search(r'method="post"', etiqueta, re.I) or not self.EDITABLE.search(cuerpo):
                    continue
                revisados += 1
                with self.subTest(plantilla=nombre, form=etiqueta[:90]):
                    self.assertIn('autocomplete="off"', etiqueta)
        self.assertGreaterEqual(revisados, 100)
