"""djangom.tablero: la página, el endpoint de mover (JSON, htmx y formulario), permisos y alcance, y tablero.js.

Lo que se trae, con su hallazgo de origen:
- conteos y tarjetas sin una consulta por columna (cimejal R30, Creativo H133);
- «ver más» de la columna lleva a la lista con el filtro de esa columna (cimejal R25);
- con el tablero viejo, mover lo que otra persona ya movió no pisa su cambio ni se da por propio: 409 con la columna
  real (Creativo H26 y N13);
- lo negado por el servicio vuelve con su texto y nada guardado; la tarjeta vuelve a su lugar (cimejal M6);
- una tarjeta que no se puede mover no trae arrastre ni «Mover a…» (Creativo N14);
- lo ajeno responde 404 (djangom.permisos, Creativo `pedidos_de`).

Las de navegador (arrastrar, «Mover a…», regreso ante el error, doble movimiento) corren en Chromium con Playwright
(djangom.pruebas.navegador) y DJANGOM_NAVEGADOR=1, como tests/test_ui_js.py.
"""

import re
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext

import djangom
from djangom import permisos
from djangom.permisos import registro
from djangom.pruebas.navegador import EnNavegador
from djangom.tablero import Columna, Tablero
from tests import tablero_urls
from tests.app_prueba.models import Encargo
from tests.test_ui_js import NODE

User = get_user_model()
JSON = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
TABLERO = "/encargos/tablero/"
MOVER = "/encargos/tablero/mover/"
ESTATICOS = Path(djangom.__file__).parent / "tablero" / "static" / "djangom" / "tablero"
JS = ESTATICOS / "tablero.js"
CSS = ESTATICOS / "tablero.css"

pantallas = override_settings(ROOT_URLCONF="tests.tablero_urls", LOGIN_URL="/entrar/")


def registrar():
    permisos.registrar_modulo("encargos", "Encargos")
    permisos.registrar_rol("equipo", "Equipo", {"encargos": "editar"})
    permisos.registrar_rol("lectura", "Lectura de encargos", {"encargos": "ver"})
    permisos.registrar_alcance(Encargo, permisos.solo_lo_mio("responsable"))


@pantallas
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        registrar()
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = User.objects.create_user("ana")
        permisos.asignar_rol(cls.ana, "equipo")
        cls.beto = User.objects.create_user("beto")
        permisos.asignar_rol(cls.beto, "equipo")
        cls.lalo = User.objects.create_user("lalo")
        permisos.asignar_rol(cls.lalo, "lectura")
        cls.nadie = User.objects.create_user("nadie")

    def encargo(self, titulo, etapa="nuevo", alta=0, responsable=None):
        return Encargo.objects.create(titulo=titulo, etapa=etapa, alta=alta, responsable=responsable or self.ana)

    def mover(self, encargo, columna, desde=None, **cabeceras):
        datos = {"objeto": encargo.pk, "columna": columna, "desde": encargo.etapa if desde is None else desde}
        return self.client.post(MOVER, datos, **cabeceras)


class PaginaTests(Base):
    def test_pinta_columnas_en_orden_con_conteos_y_limite(self):
        for i in range(5):
            self.encargo(f"Nuevo {i}", alta=10 - i)
        self.encargo("Uno en curso", "en_curso")
        self.encargo("De otra persona", "en_curso", responsable=self.beto)
        self.client.force_login(self.ana)
        r = self.client.get(TABLERO)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        titulos = re.findall(r"<span data-dm-nombre>([^<]+)</span>", html)
        self.assertEqual(titulos, ["Nuevos", "En curso", "En revisión", "Listos"])
        conteos = re.findall(r'data-tono="[a-z]+" data-dm-conteo>(\d+)<', html)
        self.assertEqual(conteos, ["5", "1", "0", "0"], "el total cuenta lo que no cabe y no cuenta lo ajeno")
        # Límite de 3 por columna, en el orden declarado (alta, pk); las dos que no caben, en «ver más».
        self.assertEqual(re.findall(r'data-dm-titulo="(Nuevo \d)"', html), ["Nuevo 4", "Nuevo 3", "Nuevo 2"])
        self.assertIn('data-dm-columna="nuevo" data-dm-ocultas="2"', html)
        self.assertIn('<a href="/encargos/?etapa=nuevo">Ver 2 más</a>', html)
        self.assertNotIn("De otra persona", html)
        self.assertIn('data-dm-vacia="Nada por revisar."', html)
        self.assertIn(f'data-dm-mover-url="{MOVER}"', html)
        self.assertIn('aria-label="Mover «Uno en curso» a otra columna"', html)
        self.assertIn("djangom/tablero/vendor/Sortable.min.js", html)
        self.assertIn("djangom/tablero/tablero.js", html)
        self.assertIn('data-dm-destino="listo"', html)
        self.assertIn('role="status" aria-live="polite" data-dm-anuncio', html)

    def test_sin_consultas_por_columna_ni_por_tarjeta(self):
        """cimejal R30 y Creativo H133: los conteos en una consulta y las tarjetas en otra, haya las que haya."""
        self.client.force_login(self.ana)
        self.client.get(TABLERO)  # sesión y permisos en caché del cliente
        with CaptureQueriesContext(connection) as pocas:
            self.client.get(TABLERO)
        for i, etapa in enumerate(["nuevo", "en_curso", "revision", "listo"] * 3):
            self.encargo(f"E{i}", etapa)
        with CaptureQueriesContext(connection) as muchas:
            self.client.get(TABLERO)
        self.assertEqual(len(pocas), len(muchas))

    def test_tarjeta_fija_sin_mover(self):
        """Creativo N14: lo que no se puede mover no ofrece moverse (ni arrastre ni «Mover a…»)."""
        self.encargo("Fijo")
        self.client.force_login(self.ana)
        html = self.client.get(TABLERO).content.decode()
        self.assertIn('data-dm-titulo="Fijo" data-dm-fija>', html)
        self.assertNotIn("Mover «Fijo»", html)

    def test_solo_ver_no_trae_controles_de_mover(self):
        self.encargo("Uno", responsable=self.lalo)
        self.client.force_login(self.lalo)
        html = self.client.get(TABLERO).content.decode()
        self.assertIn('data-dm-titulo="Uno" data-dm-fija>', html)
        self.assertNotIn("data-dm-mover-url", html)
        self.assertNotIn("tablero.js", html)
        self.assertNotIn("data-dm-menu", html)

    def test_sin_permiso_403_y_sin_sesion_al_login(self):
        self.client.force_login(self.nadie)
        self.assertEqual(self.client.get(TABLERO).status_code, 403)
        self.client.logout()
        r = self.client.get(TABLERO)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/entrar/"))

    def test_por_funcion_sin_campo(self):
        for titulo in ("Ana", "Beto", "Carla", "Larguísimo", "Mediano"):
            Encargo.objects.create(titulo=titulo)
        self.client.force_login(self.ana)
        html = self.client.get("/largo/").content.decode()
        self.assertEqual(re.findall(r'data-dm-titulo="([^"]+)"', html), ["Ana", "Beto", "Larguísimo", "Mediano"])
        self.assertIn('data-dm-columna="corto" data-dm-ocultas="1"', html)
        self.assertIn("Y 1 más que no caben aquí.", html)
        carla = Encargo.objects.get(titulo="Carla")
        r = self.client.post("/largo/mover/", {"objeto": carla.pk, "columna": "largo", "desde": "corto"}, **JSON)
        self.assertEqual(r.json(), {"ok": True, "mensaje": "«Carla» pasó a «Largos».", "columna": "largo"})
        carla.refresh_from_db()
        self.assertEqual(carla.titulo, "Carla.")

    def test_rutas_con_lo_capturado_por_el_include(self):
        self.encargo("Del grupo", alta=5)
        self.client.force_login(self.ana)
        html = self.client.get("/grupos/2/tablero/").content.decode()
        self.assertIn('data-dm-mover-url="/grupos/2/tablero/mover/"', html)
        e = Encargo.objects.get()
        r = self.client.post("/grupos/2/tablero/mover/", {"objeto": e.pk, "columna": "en_curso", "desde": "nuevo"})
        self.assertRedirects(r, "/grupos/2/tablero/", fetch_redirect_response=False)
        r = self.client.post("/grupos/9/tablero/mover/", {"objeto": e.pk, "columna": "nuevo"}, **JSON)
        self.assertEqual(r.status_code, 404, "fuera de la consulta del tablero es como ajeno")


class MoverTests(Base):
    def test_mover_valido_json(self):
        e = self.encargo("Uno")
        self.client.force_login(self.ana)
        r = self.mover(e, "en_curso", **JSON)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "mensaje": "«Uno» pasó a «En curso».", "columna": "en_curso"})
        e.refresh_from_db()
        self.assertEqual(e.etapa, "en_curso")
        r = self.mover(e, "listo", **JSON)
        self.assertEqual(r.json()["mensaje"], "«Uno» quedó listo.", "el aviso del servicio llega tal cual")

    def test_mover_negado_vuelve_con_el_mensaje_y_sin_guardar(self):
        """cimejal M6: el servidor se niega, la tarjeta vuelve y el texto es el del servicio."""
        e = self.encargo("Sin revisar", "revision")
        self.client.force_login(self.ana)
        r = self.mover(e, "listo", **JSON)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json(), {"ok": False, "error": "Pasa primero por revisión."})
        e.refresh_from_db()
        self.assertEqual(e.etapa, "revision")

    def test_validation_error_y_lo_guardado_a_medias_se_deshace(self):
        rechazo = self.encargo("Rechazo")
        medias = self.encargo("A medias")
        self.client.force_login(self.ana)
        self.assertEqual(self.mover(rechazo, "en_curso", **JSON).json()["error"], "El servicio no lo acepta.")
        r = self.mover(medias, "en_curso", **JSON)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "Se guardó a medias y se deshizo."))
        medias.refresh_from_db()
        self.assertEqual(medias.etapa, "nuevo")

    def test_tablero_viejo_409_con_la_columna_real(self):
        """Creativo H26 y N13: otra persona ya la movió; no se pisa su cambio ni se da por propio."""
        e = self.encargo("Uno", "en_curso")
        self.client.force_login(self.ana)
        r = self.mover(e, "listo", desde="nuevo", **JSON)
        self.assertEqual(r.status_code, 409)
        datos = r.json()
        self.assertEqual((datos["ok"], datos["columna"], datos["recargar"]), (False, "en_curso", True))
        self.assertIn("«Uno» ya estaba en «En curso»", datos["error"])
        e.refresh_from_db()
        self.assertEqual(e.etapa, "en_curso")
        self.assertEqual(self.mover(e, "listo", desde="nuevo", **HTMX).status_code, 409)
        r = self.mover(e, "listo", desde="nuevo")
        self.assertRedirects(r, TABLERO, fetch_redirect_response=False)
        Encargo.objects.filter(pk=e.pk).update(etapa="archivado")
        datos = self.mover(e, "listo", desde="en_curso", **JSON).json()
        self.assertIn("ya no está en este tablero", datos["error"])

    def test_ya_estaba_y_columna_inexistente(self):
        e = self.encargo("Uno")
        self.client.force_login(self.ana)
        r = self.mover(e, "nuevo", **JSON)
        self.assertEqual(r.json(), {"ok": True, "mensaje": "«Uno» ya estaba en «Nuevos».", "columna": "nuevo"})
        r = self.mover(e, "archivado", **JSON)
        self.assertEqual(r.status_code, 400)
        self.assertIn("no existe en el tablero", r.json()["error"])

    def test_fija_no_se_mueve(self):
        e = self.encargo("Fijo")
        self.client.force_login(self.ana)
        r = self.mover(e, "en_curso", **JSON)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "«Fijo» no se puede mover."))

    def test_ajeno_inexistente_o_raro_404(self):
        ajeno = self.encargo("De Beto", responsable=self.beto)
        self.client.force_login(self.ana)
        self.assertEqual(self.mover(ajeno, "en_curso", **JSON).status_code, 404)
        for pk in ("999999", "abc", "", "1.5"):
            r = self.client.post(MOVER, {"objeto": pk, "columna": "en_curso"}, **JSON)
            self.assertEqual(r.status_code, 404, pk)
        ajeno.refresh_from_db()
        self.assertEqual(ajeno.etapa, "nuevo")

    def test_permisos_de_mover(self):
        e = self.encargo("Uno", responsable=self.lalo)
        self.client.force_login(self.lalo)
        r = self.mover(e, "en_curso", **JSON)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(r.json()["ok"])
        self.client.logout()
        self.assertEqual(self.mover(e, "en_curso", **JSON).status_code, 401)
        self.assertEqual(self.client.get(MOVER).status_code, 405)

    def test_htmx_y_formulario_normal(self):
        e = self.encargo("Uno")
        self.client.force_login(self.ana)
        r = self.mover(e, "en_curso", **HTMX)
        self.assertEqual((r.status_code, r["HX-Redirect"]), (204, TABLERO))
        negado = self.encargo("Sin revisar", "revision")
        r = self.mover(negado, "listo", **HTMX)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "Pasa primero por revisión."))
        e.refresh_from_db()
        r = self.mover(e, "revision")
        self.assertRedirects(r, TABLERO, fetch_redirect_response=False)
        self.assertEqual([str(m) for m in r.wsgi_request._messages][-1], "«Uno» pasó a «En revisión».")


class ArchivoTests(Base):
    """Columnas por petición (las etapas del embudo salen de la base), filtros arriba del tablero y una columna que
    pide datos antes de recibir la tarjeta (cimejal: «No interesado» pedía el motivo antes de cerrar)."""

    ARCHIVO = "/encargos/archivo/"

    def setUp(self):
        tablero_urls.ESTADO.update(columnas_pedidas=0, datos=None, movimientos=0)
        self.addCleanup(tablero_urls.COLUMNAS_EXTRA.clear)

    def test_columnas_por_peticion_y_no_al_cargar_las_urls(self):
        tablero_urls.TableroArchivo.rutas("otra")
        self.assertEqual(tablero_urls.ESTADO["columnas_pedidas"], 0, "rutas() no pide las columnas")
        self.client.force_login(self.ana)
        html = self.client.get(self.ARCHIVO).content.decode()
        self.assertEqual(re.findall(r"<span data-dm-nombre>([^<]+)</span>", html)[-1], "Archivados")
        tablero_urls.COLUMNAS_EXTRA.append(Columna("pausa", "En pausa"))
        html = self.client.get(self.ARCHIVO).content.decode()
        self.assertEqual(re.findall(r"<span data-dm-nombre>([^<]+)</span>", html)[-2:], ["Archivados", "En pausa"])
        e = self.encargo("Uno")
        r = self.client.post(self.ARCHIVO + "mover/", {"objeto": e.pk, "columna": "en_curso", "desde": "nuevo"}, **JSON)
        self.assertTrue(r.json()["ok"])
        tablero_urls.COLUMNAS_EXTRA.append(Columna("pausa", "Repetida"))
        with self.assertRaises(ImproperlyConfigured):
            self.client.get(self.ARCHIVO)

    def test_filtros_arriba_y_aplicados_por_la_consulta(self):
        jefe = User.objects.create_superuser("jefe", "jefe@ejemplo.test", "x")
        self.encargo("De Ana")
        self.encargo("De Beto", responsable=self.beto)
        self.client.force_login(jefe)
        html = self.client.get(self.ARCHIVO).content.decode()
        self.assertIn('<form class="dm-filtros" method="get" aria-label="Filtrar el tablero">', html)
        self.assertRegex(html, r'<select name="responsable"[^>]*data-autosubmit')
        self.assertIn("De Ana", html)
        self.assertIn("De Beto", html)
        html = self.client.get(self.ARCHIVO, {"responsable": self.beto.pk}).content.decode()
        self.assertNotIn("De Ana", html)
        self.assertIn("De Beto", html)
        self.assertIn(f'<option value="{self.beto.pk}" selected>', html)
        html = self.client.get(self.ARCHIVO, {"responsable": "abc"}).content.decode()
        self.assertIn("De Ana", html, "un valor inválido no filtra")
        # Al mover no viaja el GET: la tarjeta se busca entre todo lo visible.
        e = Encargo.objects.get(titulo="De Ana")
        datos = {"objeto": e.pk, "columna": "en_curso", "desde": "nuevo"}
        self.assertTrue(self.client.post(f"{self.ARCHIVO}mover/", datos, **JSON).json()["ok"])

    def test_columna_que_pide_datos(self):
        e = self.encargo("Uno")
        self.client.force_login(self.ana)
        html = self.client.get(self.ARCHIVO).content.decode()
        self.assertIn('data-dm-pide="archivado"', html)
        self.assertEqual(html.count("data-dm-pide="), 1, "solo la columna que pide trae su diálogo")
        self.assertIn('id="dm-pide5-motivo"', html)
        url = self.ARCHIVO + "mover/"
        r = self.client.post(url, {"objeto": e.pk, "columna": "archivado", "desde": "nuevo"}, **JSON)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["errores"], {"motivo": ["Este campo es obligatorio."]})
        e.refresh_from_db()
        self.assertEqual((e.etapa, tablero_urls.ESTADO["movimientos"]), ("nuevo", 0))
        r = self.client.post(url, {"objeto": e.pk, "columna": "archivado", "desde": "en_curso", "motivo": "x"}, **JSON)
        self.assertEqual(r.status_code, 409, "si otra persona ya la movió, el 409 va antes que los datos")
        datos = {"objeto": e.pk, "columna": "archivado", "desde": "nuevo", "motivo": "Duplicado", "nota": "Ya estaba"}
        r = self.client.post(url, datos, **JSON)
        self.assertEqual(r.json()["mensaje"], "«Uno» se archivó: Duplicado.")
        self.assertEqual(tablero_urls.ESTADO["datos"], {"motivo": "Duplicado", "nota": "Ya estaba"})
        e.refresh_from_db()
        self.assertEqual(e.etapa, "archivado")

    def test_solo_ver_no_trae_el_dialogo(self):
        self.client.force_login(self.lalo)
        self.assertNotIn("data-dm-pide", self.client.get(self.ARCHIVO).content.decode())


class DeclaracionTests(SimpleTestCase):
    def declarar(self, **atributos):
        base = {
            "queryset": Encargo,
            "campo": "etapa",
            "plantilla_tarjeta": "x.html",
            "columnas": [Columna("nuevo", "N")],
        }
        return type("T", (Tablero,), {**base, **atributos})

    def test_declaracion_incompleta_falla_al_cargar(self):
        self.declarar()()
        casos = [
            {"columnas": []},
            {"columnas": [Columna("a", "A"), Columna("a", "B")]},
            {"campo": None},
            {"plantilla_tarjeta": ""},
            {"orden": ("?",)},
            {"limite": 0},
        ]
        for atributos in casos:
            with self.subTest(atributos), self.assertRaises(ImproperlyConfigured):
                self.declarar(**atributos).rutas("x")
        with self.assertRaises(ImproperlyConfigured):
            Columna("a", "A", "rojo")
        with self.assertRaises(ImproperlyConfigured):
            Columna(1, "A")


class EstaticosTests(SimpleTestCase):
    @skipUnless(NODE, "sin node")
    def test_node_check(self):
        r = subprocess.run([NODE, "--check", str(JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_menos_de_1000_lineas_y_sin_marca(self):
        for archivo in (JS, CSS):
            texto = archivo.read_text(encoding="utf-8")
            self.assertLess(texto.count("\n"), 1000, archivo.name)
            codigo = texto.split("*/", 1)[1].lower()
            for marca in ("cimejal crm", "creativo crm", "pedido", "prospect", "afiliad", "#1d4ed8"):
                self.assertNotIn(marca, codigo, (archivo.name, marca))

    def test_atributos_documentados(self):
        comentario, codigo = JS.read_text(encoding="utf-8").split("*/", 1)
        usados = set(re.findall(r"\[(data-[a-z-]+)", codigo))
        camel = re.findall(r"\.dataset\.([a-zA-Z]+)", codigo)
        usados |= {"data-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), c) for c in camel}
        internos = {"data-dm-listo", "data-dm-arrastre", "data-dm-iniciado", "data-dm-resalte"}
        self.assertEqual(sorted(a for a in usados - internos if a not in comentario), [])

    def test_css_cubre_las_clases_del_js(self):
        codigo = JS.read_text(encoding="utf-8")
        css = CSS.read_text(encoding="utf-8")
        clases = set(re.findall(r'"(dm-tablero-[a-z-]+)"', codigo)) | {"dm-tablero-guardando"}
        self.assertEqual(sorted(c for c in clases if "." + c not in css), [])

    def test_sortable_vendorizado_con_su_aviso(self):
        vendor = (ESTATICOS / "vendor" / "Sortable.min.js").read_text(encoding="utf-8")
        self.assertTrue(vendor.startswith("/*! Sortable 1.15.6 - MIT"))
        avisos = (Path(djangom.__file__).parents[2] / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("SortableJS", avisos)
        self.assertIn("1.15.6", avisos)
        js = JS.read_text(encoding="utf-8")
        self.assertIn("sort: false", js)  # el orden dentro de la columna lo pone el servidor
        self.assertIn("scroll: false", js)  # Creativo H27: el autodesplazamiento de Sortable soltaba en otra columna


# Lo que se lee de la página (solo lectura): la columna de una tarjeta, los conteos de las cabeceras y los avisos.
_COLUMNA = "(t) => t.closest('[data-dm-columna]').dataset.dmColumna"
_CONTEOS = """() => Object.fromEntries([...document.querySelectorAll("[data-dm-columna]")]
  .map((c) => [c.dataset.dmColumna, c.querySelector("h2 [data-dm-conteo]").textContent]))"""
_AVISOS = "() => [...document.querySelectorAll('.dm-toast')].map((a) => a.querySelector('.dm-toast-texto').textContent)"
_TARJETA = "(t) => document.querySelector(`[data-dm-tarjeta][data-dm-titulo='${t}']`)"
_LIBRE = f"(t) => !({_TARJETA})(t).classList.contains('dm-tablero-guardando')"
_MOVER = re.compile(r"/mover/$")


@override_settings(ROOT_URLCONF="tests.tablero_urls", STATIC_URL="/static/", MEDIA_URL="/media/")
class TableroEnNavegadorTests(EnNavegador):
    # Chromium anota en la consola el 400 de un movimiento negado: es a propósito.
    tolerar = (r"Failed to load resource: the server responded with a status of 400",)

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        registrar()
        super().setUpClass()

    def setUp(self):
        super().setUp()
        tablero_urls.ESTADO["movimientos"] = 0
        tablero_urls.ESTADO["datos"] = None
        permisos.sincronizar()
        self.admin = User.objects.create_superuser("admin", "admin@ejemplo.test", "x")
        for alta, (titulo, etapa) in enumerate(
            [("Uno", "nuevo"), ("Dos", "nuevo"), ("Lento", "nuevo"), ("Tres", "en_curso"), ("Sin revisar", "revision")]
        ):
            Encargo.objects.create(titulo=titulo, etapa=etapa, alta=alta)

    def _abrir(self, ruta=TABLERO):
        p = self.abrir(ruta, self.admin)
        self.esperar_listo("[data-dm-tablero]", "tablero/tablero")
        return p

    def etapa(self, titulo):
        return Encargo.objects.get(titulo=titulo).etapa

    def tarjeta(self, titulo):
        return self.pagina.locator(f'[data-dm-tarjeta][data-dm-titulo="{titulo}"]')

    def columna_de(self, titulo):
        return self.tarjeta(titulo).evaluate(_COLUMNA)

    def conteos(self):
        return self.pagina.evaluate(_CONTEOS)

    def avisos(self):
        return self.pagina.evaluate(_AVISOS)

    def anuncio(self):
        return self.pagina.locator("[data-dm-anuncio]").text_content()

    def enfocado(self, localizador) -> bool:
        return localizador.evaluate("(el) => document.activeElement === el")

    def esperar_libre(self, titulo, avisos=1, texto=""):
        """Hasta que la tarjeta terminó de guardar y hay al menos `avisos` avisos (uno con `texto`, si se da)."""
        self.pagina.wait_for_function(
            f"([t, n, x]) => ({_LIBRE})(t) && ({_AVISOS})().length >= n"
            f" && (!x || ({_AVISOS})().some((a) => a.includes(x)))",
            arg=[titulo, avisos, texto],
        )
        self.pagina.wait_for_timeout(100)

    def esperar_dialogo(self, abierto: bool):
        self.pagina.wait_for_function(
            "(a) => document.querySelector('[data-dm-pide=\"archivado\"]').open === a", arg=abierto
        )

    def mover_con_menu(self, titulo, destino):
        self.tarjeta(titulo).locator("[data-dm-mover]").click()
        self.pagina.locator(f'[data-dm-menu] [data-dm-destino="{destino}"]').click()

    def arrastrar(self, titulo, destino):
        """Arrastre con el mouse de Playwright: Sortable (forceFallback) sigue los eventos de puntero del documento."""
        a = self.tarjeta(titulo).bounding_box()
        b = self.pagina.locator(f'[data-dm-columna="{destino}"] [data-dm-lista]').bounding_box()
        x0, y0, x1, y1 = a["x"] + 30, a["y"] + 12, b["x"] + b["width"] / 2, b["y"] + 40
        mouse = self.pagina.mouse
        mouse.move(x0, y0)
        mouse.down()
        for i in range(1, 13):
            self.pagina.wait_for_timeout(30)
            mouse.move(x0 + (x1 - x0) * i / 12, y0 + (y1 - y0) * i / 12)
        self.pagina.wait_for_timeout(150)
        mouse.up()
        self.pagina.wait_for_timeout(80)

    def retener(self) -> list:
        """Detiene el POST de mover hasta `soltar`: deja ver la tarjeta mientras se guarda, que el servidor local
        contesta en milisegundos."""
        retenidas: list = []
        self.pagina.route(_MOVER, lambda ruta: retenidas.append(ruta))
        return retenidas

    def soltar(self, retenidas: list):
        for _ in range(250):
            if retenidas:
                break
            self.pagina.wait_for_timeout(20)
        self.assertTrue(retenidas, "no salió el POST de mover")
        for ruta in retenidas:
            ruta.continue_()
        self.pagina.unroute(_MOVER)

    def test_mover_a_con_teclado_y_regreso_ante_el_error(self):
        p = self._abrir()
        self.tarjeta("Uno").locator("[data-dm-mover]").click()
        menu = p.locator("[data-dm-menu]")
        p.wait_for_function("() => document.querySelector('[data-dm-menu]').open")
        p.wait_for_function("() => document.activeElement.dataset.dmDestino === 'en_curso'")  # la columna siguiente
        actual = menu.locator('[data-dm-destino="nuevo"]')
        self.assertEqual([actual.is_disabled(), actual.text_content()], [True, "NuevosAquí está"])
        self.assertIn("Está en «Nuevos»", menu.locator("[data-dm-menu-donde]").text_content())
        p.keyboard.press("Enter")
        self.esperar_libre("Uno")
        self.assertEqual(self.columna_de("Uno"), "en_curso")
        self.assertTrue(
            self.enfocado(self.tarjeta("Uno").locator("[data-dm-mover]")),
            "el foco vuelve a «Mover a…» de la tarjeta, ya en su columna nueva",
        )
        conteos1 = self.conteos()
        self.assertEqual(conteos1, {"nuevo": "2", "en_curso": "2", "revision": "1", "listo": "0"})
        self.assertEqual(self.avisos(), ["«Uno» pasó a «En curso»."])

        retenidas = self.retener()
        self.mover_con_menu("Sin revisar", "listo")
        p.wait_for_function(f"(t) => ({_TARJETA})(t).getAttribute('aria-busy')", arg="Sin revisar")
        self.assertEqual(
            [self.columna_de("Sin revisar"), self.tarjeta("Sin revisar").get_attribute("aria-busy")],
            ["listo", "true"],
            "se ve en su destino, ocupada, mientras se guarda",
        )
        self.soltar(retenidas)
        self.esperar_libre("Sin revisar", avisos=2)
        self.assertEqual(self.columna_de("Sin revisar"), "revision", "negada: vuelve a su columna")
        self.assertEqual(self.conteos(), conteos1)
        self.assertIn("Pasa primero por revisión.", self.avisos())
        self.assertEqual(p.locator('.dm-toast[data-tono="error"]').count(), 1)
        self.assertEqual(self.anuncio(), "«Sin revisar» volvió a «En revisión».")
        self.assertEqual((self.etapa("Uno"), self.etapa("Sin revisar")), ("en_curso", "revision"))

    def test_doble_movimiento_rapido_sin_carreras(self):
        p = self._abrir()
        self.mover_con_menu("Lento", "en_curso")  # el servidor tarda 0.8 s con «Lento»
        p.wait_for_timeout(60)
        boton = self.tarjeta("Lento").locator("[data-dm-mover]")
        ocupada = [self.tarjeta("Lento").get_attribute("aria-busy"), boton.get_attribute("aria-disabled")]
        self.assertEqual(ocupada, ["true", "true"])
        boton.click(force=True)  # el clic de la persona sobre el botón deshabilitado con aria
        p.wait_for_timeout(80)
        self.assertFalse(
            p.locator("[data-dm-menu]").evaluate("(m) => m.open"), "mientras se guarda, «Mover a…» no abre"
        )
        self.arrastrar("Lento", "listo")
        self.assertEqual(self.columna_de("Lento"), "en_curso", "mientras se guarda, no se arrastra")
        p.wait_for_function(f"(t) => ({_LIBRE})(t)", arg="Lento")
        p.wait_for_timeout(100)
        self.assertEqual(self.columna_de("Lento"), "en_curso")
        self.assertEqual(self.conteos(), {"nuevo": "2", "en_curso": "2", "revision": "1", "listo": "0"})
        self.assertEqual(tablero_urls.ESTADO["movimientos"], 1)
        self.assertEqual(self.etapa("Lento"), "en_curso")

    def test_arrastrar_y_regreso_ante_el_error(self):
        self._abrir()
        self.arrastrar("Dos", "listo")
        self.assertEqual(self.columna_de("Dos"), "listo")
        self.esperar_libre("Dos")
        self.assertEqual(self.columna_de("Dos"), "listo")
        conteos1 = self.conteos()
        self.assertEqual(conteos1, {"nuevo": "2", "en_curso": "1", "revision": "1", "listo": "1"})
        self.assertEqual(self.avisos(), ["«Dos» quedó listo."])
        retenidas = self.retener()
        self.arrastrar("Sin revisar", "listo")
        self.assertEqual(self.columna_de("Sin revisar"), "listo", "soltada en «Listos» antes de que conteste")
        self.soltar(retenidas)
        self.esperar_libre("Sin revisar", texto="revisión")
        self.assertEqual(self.columna_de("Sin revisar"), "revision")
        self.assertEqual(self.conteos(), conteos1)
        self.assertEqual(self.anuncio(), "«Sin revisar» volvió a «En revisión».")
        self.assertEqual((self.etapa("Dos"), self.etapa("Sin revisar")), ("listo", "revision"))

    def test_columna_que_pide_datos_abre_el_dialogo(self):
        """cimejal «No interesado»: soltar en la columna abre el diálogo; cancelar devuelve la tarjeta y lo anuncia; sin
        datos, el error va junto a su campo y el diálogo sigue abierto; con ellos, se mueve."""
        p = self._abrir("/encargos/archivo/")
        dialogo = p.locator('[data-dm-pide="archivado"]')
        motivo = dialogo.locator("form [name=motivo]")

        def abierto():
            return dialogo.evaluate("(d) => d.open")

        self.arrastrar("Uno", "archivado")
        self.esperar_dialogo(True)
        titulo = re.sub(r"\s+", " ", dialogo.locator("h2").text_content()).strip()
        self.assertEqual(titulo, "Mover «Uno» a «Archivados»")
        self.assertEqual(
            [self.columna_de("Uno"), self.tarjeta("Uno").get_attribute("aria-busy")],
            ["archivado", "true"],
            "espera en su destino, ocupada, mientras se decide",
        )
        p.wait_for_function("() => document.activeElement === document.querySelector('[data-dm-pide] [name=motivo]')")
        motivo.fill("Lo escrito para Uno")
        dialogo.locator("[data-dm-cerrar]").click()
        self.esperar_dialogo(False)
        p.wait_for_timeout(150)
        cancelada = [abierto(), self.columna_de("Uno"), self.tarjeta("Uno").get_attribute("aria-busy")]
        self.assertEqual(cancelada, [False, "nuevo", None])
        self.assertEqual(self.anuncio(), "«Uno» volvió a «Nuevos»: no se movió.")
        self.assertEqual(self.conteos()["nuevo"], "3")

        p.wait_for_timeout(400)  # el clic justo después de soltar no cuenta (Creativo): aquí ya pasó
        self.mover_con_menu("Dos", "archivado")
        self.esperar_dialogo(True)
        self.assertEqual(motivo.input_value(), "", "lo escrito para otra tarjeta no pasa a esta")
        dialogo.locator("form [type=submit]").click()
        dialogo.locator("form [aria-invalid='true']").wait_for()
        p.wait_for_timeout(100)
        tras_error = [abierto(), self.columna_de("Dos"), motivo.get_attribute("aria-invalid")]
        self.assertEqual(tras_error, [True, "archivado", "true"])
        self.assertIn("obligatorio", dialogo.locator("form .dm-errores").first.text_content())
        motivo.fill("Duplicado")
        dialogo.locator("form [type=submit]").click()
        self.esperar_dialogo(False)
        self.esperar_libre("Dos")
        self.assertEqual([abierto(), self.columna_de("Dos"), self.columna_de("Uno")], [False, "archivado", "nuevo"])
        self.assertEqual(self.conteos()["archivado"], "1")
        self.assertEqual(self.avisos(), ["«Dos» se archivó: Duplicado."])
        self.assertTrue(
            self.enfocado(self.tarjeta("Dos").locator("[data-dm-mover]")),
            "el foco vuelve a «Mover a…» de la tarjeta, ya en su columna nueva",
        )
        self.assertEqual(tablero_urls.ESTADO["datos"], {"motivo": "Duplicado", "nota": ""})
        self.assertEqual((self.etapa("Uno"), self.etapa("Dos")), ("nuevo", "archivado"))
