"""El HTML de un correo es de un tercero. Lista blanca: lo que no está aquí no pasa, ni `style`, que trae `url()` remotas."""

import html as html_stdlib
import re

import nh3

from djangom.conf import ajuste

ETIQUETAS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "code", "col", "colgroup", "dd", "div", "dl", "dt", "em", "h1", "h2",
    "h3", "h4", "h5", "h6", "hr", "i", "img", "li", "ol", "p", "pre", "q", "s", "small", "span", "strong", "sub", "sup",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}  # fmt: skip
ATRIBUTOS = {"a": {"href", "title"}, "img": {"src", "alt", "width", "height"}, "td": {"colspan", "rowspan"},
             "th": {"colspan", "rowspan"}}  # fmt: skip
ESQUEMAS = {"http", "https", "mailto", "cid"}
# Con su contenido: de un <script> ni el texto debe quedar a la vista.
SIN_CONTENIDO = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math", "title", "head"}
_BLOQUE = re.compile(r"</(?:p|div|tr|li|h[1-6]|blockquote|table)\s*>|<br\s*/?>", re.I)
_CID = re.compile(r'\ssrc="cid:([^"]*)"')


def _filtro(contador: list):
    def filtrar(etiqueta: str, atributo: str, valor: str) -> str | None:
        esquema = valor.partition(":")[0].strip().lower()
        if etiqueta == "img" and atributo == "src" and esquema != "cid":
            # Sin `src`, el navegador pinta el `alt`: se conserva lo que decía la imagen sin avisarle al remitente.
            contador[0] += 1
            return None
        if etiqueta == "a" and atributo == "href" and esquema == "cid":
            return None
        return valor

    return filtrar


def html_seguro(html: str) -> tuple[str, int]:
    """(HTML limpio, imágenes remotas bloqueadas). Vacío si pasa de CORREO_HTML_MAX_KB: el texto plano sigue a salvo."""
    if not html or len(html) > int(ajuste("CORREO_HTML_MAX_KB", 2048)) * 1024:
        return "", 0
    contador = [0]
    limpio = nh3.clean(
        html, tags=ETIQUETAS, clean_content_tags=SIN_CONTENIDO, attributes=ATRIBUTOS, url_schemes=ESQUEMAS,
        strip_comments=True, link_rel="noopener noreferrer nofollow", attribute_filter=_filtro(contador),
    )  # fmt: skip
    return limpio, contador[0]


def texto_de_html(html: str) -> str:
    """El texto de un correo que solo trae HTML. Ninguna etiqueta sobrevive, así que el resultado sirve como texto plano."""
    if not html:
        return ""
    con_saltos = _BLOQUE.sub(lambda m: m.group(0) + "\n", html)
    limpio = nh3.clean(con_saltos, tags=set(), clean_content_tags=SIN_CONTENIDO, attributes={}, link_rel=None)
    lineas = (" ".join(linea.split()) for linea in html_stdlib.unescape(limpio).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()


def cids_a_urls(html: str, urls: dict[str, str]) -> str:
    """Cambia cada `cid:` por su URL interna; el que no tiene archivo listo se queda sin `src` y pinta su `alt`."""

    def cambiar(coincidencia):
        url = urls.get(html_stdlib.unescape(coincidencia.group(1)))
        return f' src="{html_stdlib.escape(url)}"' if url else ""

    return _CID.sub(cambiar, html)
