"""Matriz rol × ruta para las pruebas de un CRM: quién ve qué, sin rutas sin decidir y sin botones que dan 403.

    from djangom.permisos.pruebas import Matriz, por_columnas

    ROLES = ("direccion", "ventas", "almacen")
    TABLA = por_columnas(ROLES, {
        #                                  dir      ven      alm
        "inicio":                         "200      200      200",
        "ventas:pedido":                  "200      200      403",
        "ventas:pedido[ajeno]":           "200      404      403",
        "ventas:pedido_cancelar":         "-/302    -/302    -/403",   # solo POST: GET no se prueba
        "/reportes/costos/?formato=xlsx": "200      403      403",
    })

    class MatrizTests(TestCase):
        @classmethod
        def setUpTestData(cls):
            ...siembra...
            cls.matriz = Matriz(
                TABLA,
                usuarios={"direccion": cls.dora, "ventas": cls.vero, "almacen": cls.alma},
                parametros={"ventas:pedido": lambda: [cls.propio.pk], "ventas:pedido[ajeno]": lambda: [cls.ajeno.pk]},
                cuerpos={"ventas:pedido_cancelar": lambda: {"motivo": "prueba"}},
                centinelas={"ventas": ["77771.13", "77,771.13"]},  # el costo sembrado: Ventas no lo ve en ningún lado
                excluir=("admin:", "login", "logout"),
            )

        def test_matriz(self):
            self.matriz.afirmar(self)

        def test_botones_de_ventas(self):
            self.assertEqual(self.matriz.recorrer_como("ventas"), [])

Qué comprueba (T3-05; coebsa `nucleo/tests/test_matriz_roles.py` y `test_matriz_post.py`, cimejal
`crm/tests/test_botones_sin_permiso.py`):

- `sin_declarar()`: toda ruta del URLconf está en la fila de cada rol, y toda fila existe. Una vista nueva sin decidir
  quién la ve falla con su nombre. Una ruta sin nombre se declara por su URL literal («/pagina/»).
- `recorrer()`: el código de cada rol en cada fila, por GET y, si la fila lo pide, por POST. Cada POST corre en un
  savepoint que se deshace: todas las filas parten de la misma siembra.
- Centinelas: textos que un rol no debe ver en ninguna respuesta 200, sea HTML, Excel (celdas, con openpyxl) o PDF.
  Un PDF se lee con pypdf si está instalado; si no, la fila falla como «no leída» en vez de pasar limpia. Para leer
  el HTML que llega a WeasyPrint, `parches=[mock.patch("mi_app.vistas.html_a_pdf", lambda html: html.encode())]`.
- `recorrer_como(rol)`: abre las páginas que el rol ve (o las que se le den) y sigue cada enlace, `formaction` y
  formulario visibles; falla si alguno da 403 o 404 (o 500 por GET). Lo oculto (`hidden`, `aria-hidden`, `<template>`,
  `display:none` en línea) no cuenta.

Una fila es el nombre de la ruta (con espacio de nombres), o una URL literal que empieza con «/»; puede llevar una
variante entre corchetes («pedido[ajeno]», con sus propios parámetros) y una consulta («?formato=xlsx»).
El esperado de cada rol es un código (solo GET), una tupla (GET, POST) o None (no se prueba); en `por_columnas`,
«200», «-/302» (solo POST), «200/403» (los dos) o «-».

Presupuesto de consultas (T3-10; cimejal 4ab13b4, fina eef2cf2): la caché de permisos (djangom.permisos.memoria) se
enciende o no según el backend de `CACHES` y, encendida, ahorra la consulta del rol solo si otra prueba ya la calentó.
Un `assertNumQueries` a secas da otra cifra según los settings y el orden de las pruebas. `presupuesto_de_consultas`
fija la caché (apagada por defecto: el peor caso) y falla con la lista de consultas si se pasa del tope:

    with presupuesto_de_consultas(self, 13):
        self.client.get(reverse("fianzas:fianzas"))
"""

import re
from collections.abc import Callable, Iterable
from contextlib import ExitStack, contextmanager
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.db import connection, transaction
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import NoReverseMatch, Resolver404, URLPattern, URLResolver, get_resolver, resolve, reverse

Esperado = int | tuple[int | None, int | None] | None
# Un POST sin cuerpo que truena con 500 es una vista que no valida, no un botón de más: por POST solo cuentan 403 y 404.
FALLAS_DE_BOTON = {"get": (403, 404, 500), "post": (403, 404)}


@contextmanager
def presupuesto_de_consultas(prueba, tope: int, *, cache_permisos: bool = False, exacto: bool = False, using=None):
    """Falla `prueba` si el bloque hace más de `tope` consultas (o distinto, con `exacto`), con la caché de permisos
    fija: apagada, cada petición paga su consulta de rol; encendida, empieza fría (se invalida al entrar) y solo la
    primera petición del bloque la paga."""
    from django.db import connections

    from . import memoria

    with override_settings(DJANGOM={**getattr(settings, "DJANGOM", {}), "PERMISOS_CACHE": cache_permisos}):
        if cache_permisos:
            memoria._subir()
        with CaptureQueriesContext(connections[using] if using else connection) as consultas:
            yield consultas
    hechas = len(consultas)
    if hechas > tope or (exacto and hechas != tope):
        lista = "\n".join(f"{n}. {q['sql']}" for n, q in enumerate(consultas.captured_queries, 1))
        prueba.fail(f"{hechas} consultas; el presupuesto es {'exactamente ' if exacto else ''}{tope}:\n{lista}")


def por_columnas(roles: Iterable[str], tabla: dict[str, str]) -> dict[str, dict[str, Esperado]]:
    """{fila: "200 403 -/302"} con una columna por rol → {rol: {fila: esperado}}. Más fácil de leer y de revisar en
    un diff que un dict por rol: cambiar una decisión es cambiar una línea."""
    roles = tuple(roles)
    matriz: dict[str, dict[str, Esperado]] = {rol: {} for rol in roles}
    for fila, columnas in tabla.items():
        valores = columnas.split()
        if len(valores) != len(roles):
            raise ValueError(f"«{fila}» trae {len(valores)} columnas y hay {len(roles)} roles")
        for rol, valor in zip(roles, valores, strict=True):
            matriz[rol][fila] = _esperado(valor)
    return matriz


def _esperado(valor: str) -> Esperado:
    def codigo(texto: str) -> int | None:
        return None if texto == "-" else int(texto)

    if "/" in valor:
        get, post = valor.split("/")
        return codigo(get), codigo(post)
    return codigo(valor)


def _metodos(esperado: Esperado) -> tuple[int | None, int | None]:
    if isinstance(esperado, tuple):
        return esperado
    return esperado, None


def rutas(urlconf: str | None = None, excluir: Iterable[str] = ()) -> dict[str, str]:
    """{ruta completa del patrón: cómo se nombra} de todo el URLconf. El nombre es el de `reverse` («ns:nombre»);
    sin nombre, «/» más la ruta. `excluir`: prefijos de nombre o de ruta que quedan fuera (admin, login)."""
    excluir = tuple(excluir)
    halladas: dict[str, str] = {}

    def caminar(patrones, prefijo: str, ns: str):
        for patron in patrones:
            ruta = prefijo + str(patron.pattern)
            if isinstance(patron, URLResolver):
                caminar(patron.url_patterns, ruta, f"{ns}{patron.namespace}:" if patron.namespace else ns)
            elif isinstance(patron, URLPattern):
                nombre = f"{ns}{patron.name}" if patron.name else "/" + ruta
                if not (nombre.startswith(excluir) or ruta.startswith(excluir)):
                    halladas.setdefault(ruta, nombre)

    caminar(get_resolver(urlconf).url_patterns, "", "")
    return halladas


def texto_de(respuesta) -> str | None:
    """Todo lo legible de una respuesta: HTML o texto, las celdas de un Excel, lo que lleva un .zip, el texto de un PDF.
    None si no se pudo leer (un PDF sin pypdf): quien lo use no debe darlo por limpio."""
    contenido = b"".join(respuesta.streaming_content) if respuesta.streaming else respuesta.content
    if contenido[:4] == b"%PDF":
        try:
            from pypdf import PdfReader
        except ImportError:
            return None
        return "\n".join(pagina.extract_text() or "" for pagina in PdfReader(BytesIO(contenido)).pages)
    if contenido[:2] == b"PK":
        try:
            from openpyxl import load_workbook

            libro = load_workbook(BytesIO(contenido), read_only=True, data_only=True)
        except ImportError:
            return None
        except Exception:  # noqa: BLE001 - no es un Excel (un .zip de adjuntos): se lee lo que lleva
            try:
                with ZipFile(BytesIO(contenido)) as archivo:
                    return "\n".join(archivo.read(n).decode(errors="ignore") for n in archivo.namelist())
            except BadZipFile:
                return None
        return "\n".join(str(c) for hoja in libro for fila in hoja.iter_rows(values_only=True) for c in fila if c)
    return contenido.decode(errors="ignore")


class _Visibles(HTMLParser):
    """(texto, url, método) de los enlaces, formularios y formaction que se ven en una página."""

    VACIOS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pila: list[bool] = []  # por elemento abierto: ¿oculto?
        self.destinos: list[tuple[str, str, str]] = []
        self.formularios: list[tuple[str, str]] = []  # (action, método) de los formularios abiertos

    def _oculto(self, tag: str, attrs: dict) -> bool:
        estilo = re.sub(r"\s", "", (attrs.get("style") or "").lower())
        return (
            tag == "template"
            or "hidden" in attrs
            or attrs.get("aria-hidden") == "true"
            or "display:none" in estilo
            or (tag == "button" and "disabled" in attrs)
        )

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        oculto = (bool(self.pila) and self.pila[-1]) or self._oculto(tag, attrs)
        if tag == "form":
            self.formularios.append((attrs.get("action") or "", (attrs.get("method") or "get").lower()))
        if not oculto:
            texto = attrs.get("aria-label") or attrs.get("title") or tag
            if tag == "a" and attrs.get("href"):
                self.destinos.append((texto, attrs["href"], "get"))
            elif tag in ("button", "input") and attrs.get("formaction"):
                self.destinos.append((texto, attrs["formaction"], (attrs.get("formmethod") or "post").lower()))
            elif tag == "form" and attrs.get("action"):
                self.destinos.append((texto, attrs["action"], self.formularios[-1][1]))
        if tag not in self.VACIOS:
            self.pila.append(oculto)

    def handle_endtag(self, tag):
        if tag == "form" and self.formularios:
            self.formularios.pop()
        if tag not in self.VACIOS and self.pila:
            self.pila.pop()


def _interna(url: str, ignorar: tuple[str, ...]) -> bool:
    partes = urlsplit(url)
    if partes.scheme or partes.netloc or not partes.path:
        return False
    # Un MEDIA_URL vacío se lee «/»: como prefijo dejaría fuera todo el sitio.
    fijos = tuple(p for p in (settings.STATIC_URL, settings.MEDIA_URL) if p and p.startswith("/") and p != "/")
    return not partes.path.startswith(fijos + ignorar)


class Matriz:
    """La matriz de un proyecto: `tabla` {rol: {fila: esperado}} y una cuenta por rol (None: sin sesión).

    - `parametros`: {fila o nombre: lista de args o función que la da} para las rutas con parámetros; se evalúa al
      recorrer, así que puede leer lo sembrado en `setUpTestData`.
    - `cuerpos`: {fila: dict o función} para los POST. Un cuerpo vacío no prueba nada si la vista valida antes del
      permiso: mande lo que la acción pide (coebsa `test_matriz_post.py`).
    - `centinelas`: {rol: [textos]} que ese rol no ve en ninguna respuesta 200.
    - `parches`: context managers (mock.patch) activos mientras se recorre.
    """

    def __init__(
        self,
        tabla: dict[str, dict[str, Esperado]],
        *,
        usuarios: dict,
        parametros: dict[str, list | Callable[[], list]] | None = None,
        cuerpos: dict[str, dict | Callable[[], dict]] | None = None,
        centinelas: dict[str, Iterable[str]] | None = None,
        excluir: Iterable[str] = (),
        parches: Iterable = (),
        urlconf: str | None = None,
    ):
        faltan = set(tabla) ^ set(usuarios)
        if faltan:
            raise ValueError(f"Roles sin cuenta o sin columna: {', '.join(sorted(faltan))}")
        self.tabla = tabla
        self.usuarios = usuarios
        self.parametros = parametros or {}
        self.cuerpos = cuerpos or {}
        self.centinelas = {rol: tuple(textos) for rol, textos in (centinelas or {}).items()}
        self.excluir = tuple(excluir)
        self.parches = tuple(parches)
        self.urlconf = urlconf

    def url(self, fila: str) -> str:
        """La URL de una fila: la literal, o la de `reverse` con sus parámetros y su consulta."""
        base, _, consulta = fila.partition("?")
        if base.startswith("/"):
            return fila
        nombre = base.split("[")[0]
        args = self.parametros.get(base, self.parametros.get(nombre, []))
        args = args() if callable(args) else args
        ruta = reverse(nombre, args=args, urlconf=self.urlconf)
        return f"{ruta}?{consulta}" if consulta else ruta

    def _cliente(self, rol: str) -> Client:
        cliente = Client(raise_request_exception=False)
        if self.usuarios[rol] is not None:
            cliente.force_login(self.usuarios[rol])
        return cliente

    def sin_declarar(self) -> list[str]:
        """Rutas del URLconf que algún rol no declara, y filas que no llevan a ninguna ruta."""
        existentes = rutas(self.urlconf, self.excluir)
        fallas, declaradas = [], {}
        for rol, filas in self.tabla.items():
            for fila in filas:
                try:
                    url = self.url(fila)
                    declaradas.setdefault(rol, set()).add(resolve(urlsplit(url).path, self.urlconf).route)
                except (NoReverseMatch, Resolver404) as error:
                    fallas.append(f"Fila «{fila}» de {rol} no lleva a ninguna ruta ({type(error).__name__}).")
        for ruta, nombre in existentes.items():
            sin = [rol for rol in self.tabla if ruta not in declaradas.get(rol, set())]
            if sin:
                fallas.append(
                    f"Ruta sin declarar: «{nombre}» para {', '.join(sin)}. Decide qué código recibe cada rol "
                    "(y sus parámetros si los lleva)."
                )
        return sorted(set(fallas))

    def _revisar(self, rol: str, fila: str, metodo: str, respuesta, esperado: int) -> list[str]:
        fallas = []
        if respuesta.status_code != esperado:
            fallas.append(f"{rol} {metodo} «{fila}»: {respuesta.status_code}, se esperaba {esperado}.")
        if respuesta.status_code == 200 and self.centinelas.get(rol):
            texto = texto_de(respuesta)
            if texto is None:
                fallas.append(f"{rol} {metodo} «{fila}»: no se pudo leer la respuesta para buscar centinelas.")
            else:
                vistos = [c for c in self.centinelas[rol] if c in texto]
                if vistos:
                    fallas.append(f"{rol} {metodo} «{fila}» muestra lo que no debe: {', '.join(vistos)}.")
        return fallas

    def recorrer(self) -> list[str]:
        """Cada rol contra cada fila, por GET y por POST según la tabla: lo que no coincide y los centinelas vistos."""
        fallas = []
        with ExitStack() as pila:
            for parche in self.parches:
                pila.enter_context(parche)
            for rol, filas in self.tabla.items():
                cliente = self._cliente(rol)
                for fila, esperado in filas.items():
                    get, post = _metodos(esperado)
                    url = self.url(fila)
                    if get is not None:
                        fallas += self._revisar(rol, fila, "GET", cliente.get(url), get)
                    if post is not None:
                        cuerpo = self.cuerpos.get(fila, {})
                        with transaction.atomic():
                            respuesta = cliente.post(url, cuerpo() if callable(cuerpo) else cuerpo)
                            transaction.set_rollback(True)
                        fallas += self._revisar(rol, fila, "POST", respuesta, post)
        return fallas

    def recorrer_como(self, rol: str, paginas: Iterable[str] | None = None, ignorar: Iterable[str] = ()) -> list[str]:
        """Abre las páginas (filas o URLs; por defecto las que la tabla le da 200 por GET) y sigue cada enlace,
        formulario y formaction visibles: un 403 o 404 (o un 500 por GET) es un botón que el rol no debió ver.

        Los POST van en un savepoint que se deshace y sin cuerpo; la sesión se renueva antes de cada petición, por si
        un botón era «Salir». `ignorar`: prefijos de ruta que no se siguen."""
        ignorar = tuple(ignorar)
        if paginas is None:
            paginas = [f for f, e in self.tabla[rol].items() if _metodos(e)[0] == 200]
        fallas, seguidos = [], {}
        with ExitStack() as pila:
            for parche in self.parches:
                pila.enter_context(parche)
            for pagina in paginas:
                cliente = self._cliente(rol)
                url = pagina if pagina.startswith("/") else self.url(pagina)
                respuesta = cliente.get(url)
                if respuesta.status_code != 200 or "html" not in respuesta.get("Content-Type", ""):
                    continue
                lector = _Visibles()
                lector.feed(respuesta.content.decode(errors="ignore"))
                for texto, destino, metodo in lector.destinos:
                    if destino.startswith(("#", "javascript:", "mailto:", "tel:")):
                        continue
                    destino = urljoin(url, destino)
                    if not _interna(destino, ignorar):
                        continue
                    if (destino, metodo) not in seguidos:
                        cliente = self._cliente(rol)
                        if metodo == "post":
                            with transaction.atomic():
                                codigo = cliente.post(destino).status_code
                                transaction.set_rollback(True)
                        else:
                            codigo = cliente.get(destino).status_code
                        seguidos[destino, metodo] = codigo
                    codigo = seguidos[destino, metodo]
                    if codigo in FALLAS_DE_BOTON.get(metodo, (403, 404)):
                        fallas.append(
                            f"{rol}: «{pagina}» muestra «{texto}» ({metodo.upper()} {destino}), que da {codigo}."
                        )
        return fallas

    def afirmar(self, prueba) -> None:
        """Rutas sin declarar y diferencias de la matriz como una sola falla legible de `prueba` (un TestCase)."""
        fallas = self.sin_declarar() + self.recorrer()
        prueba.assertEqual(fallas, [], "\n" + "\n".join(fallas))
