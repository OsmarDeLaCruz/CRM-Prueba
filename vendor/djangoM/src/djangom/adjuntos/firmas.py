"""El tipo real de un archivo por sus bytes, no por su extensión ni por el Content-Type que mandó el navegador.

Firmas propias, sin dependencias (ni `filetype` ni `python-magic`, que pide libmagic en el servidor): PDF, PNG, JPEG,
GIF, WEBP, HEIC, OLE2 (doc, xls, ppt de Office 97), ZIP y OOXML (docx, xlsx, pptx), texto plano, SVG, y audio y video
(OGG, MP3, AAC con ADTS, M4A, MP4, 3GP, WAV, WEBM, MKV, AMR). Lo que no se reconoce es «desconocido» y no se acepta.

Tres clases son peligrosas aunque la extensión diga otra cosa: un ejecutable (MZ, ELF, Mach-O, `#!`), una página
HTML (un «PDF» que el navegador abriría como página en el dominio del CRM) y un SVG con código.

Audio y video solo se reconocen en un archivo binario: unos bytes que se leen como texto siguen el camino del texto
aunque empiecen con la firma, así que `ID3<script>` es HTML y `#!AMR` seguido de órdenes es un programa. Ninguno entra en
la lista de fábrica de `servicios.EXTENSIONES`, y se descargan como adjunto: no están en `models.MIME_EN_LINEA`.
"""

import codecs
import re
import zipfile
from xml.parsers import expat

CABEZA = 8192
_BLOQUE = 1024 * 1024

# Clase detectada → {extensión que la puede llevar: Content-Type con que se sirve}.
EXTENSIONES: dict[str, dict[str, str]] = {
    "pdf": {"pdf": "application/pdf"},
    "png": {"png": "image/png"},
    "jpeg": {"jpg": "image/jpeg", "jpeg": "image/jpeg"},
    "gif": {"gif": "image/gif"},
    "webp": {"webp": "image/webp"},
    "heic": {"heic": "image/heic", "heif": "image/heif"},
    "ole": {"doc": "application/msword", "xls": "application/vnd.ms-excel", "ppt": "application/vnd.ms-powerpoint"},
    "docx": {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "zip": "application/zip",
    },
    "xlsx": {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "zip": "application/zip"},
    "pptx": {
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "zip": "application/zip",
    },
    "zip": {"zip": "application/zip"},
    # Un .xml (el CFDI de djangom.compras) se sirve como texto plano: como application/xml el navegador lo
    # interpretaría, y un elemento con el espacio de nombres de XHTML ejecuta código sin que lo vea la regla de HTML.
    "texto": {"txt": "text/plain", "csv": "text/csv", "xml": "text/plain"},
    "svg": {"svg": "image/svg+xml"},
    "ogg": {"ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg"},
    "mp3": {"mp3": "audio/mpeg"},
    "aac": {"aac": "audio/aac"},
    "wav": {"wav": "audio/wav"},
    "amr": {"amr": "audio/amr"},
    # El contenedor no dice si lleva imagen: muchos .m4a se marcan `isom` o `mp42`, igual que un video. Por eso el mismo
    # contenedor admite varias extensiones y el tipo servido sale de la extensión.
    "m4a": {"m4a": "audio/mp4", "mp4": "audio/mp4"},
    "mp4": {"mp4": "video/mp4", "m4v": "video/mp4", "m4a": "audio/mp4", "3gp": "video/3gpp"},
    "3gp": {"3gp": "video/3gpp", "3g2": "video/3gpp2", "mp4": "video/mp4"},
    "webm": {"webm": "video/webm", "weba": "audio/webm"},
    "mkv": {"mkv": "video/x-matroska", "mka": "audio/x-matroska"},
}

# Por qué se rechaza una clase peligrosa, para el mensaje: «“acta.pdf” es una página web (HTML)».
PELIGROSOS = {
    "ejecutable": "es un programa",
    "html": "es una página web (HTML)",
    "svg_script": "es una imagen SVG con código",
}

_MACH_O = {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEIF = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
_M4A = {b"M4A ", b"M4B "}
_MP4 = {
    b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"iso7", b"iso8", b"iso9",
    b"mp41", b"mp42", b"mp71", b"avc1", b"dash", b"M4V ", b"M4VH", b"M4VP",
}  # fmt: skip
_AMR = b"#!AMR\n"  # la de AMR de banda estrecha (RFC 4867), completa: `#!AMR` a secas también abre un script
_DOCTYPE = re.compile(rb"\x42\x82.{1,8}?(webm|matroska)", re.S)
_TASAS_ADTS = 13
# Marcas de una página que un navegador ejecutaría. Se buscan en todo el texto, sin distinguir mayúsculas.
_HTML = re.compile(
    rb"<\s*(?:!doctype\s+html|html|head|body|script|iframe|frame|object|embed|meta|link|base|form|style)\b"
    rb"|javascript\s*:",
    re.I,
)
_SVG = re.compile(rb"<\s*svg\b", re.I)
_TRASLAPE = 64  # bytes que se repiten entre bloques para no partir una marca en dos

# El SVG no se revisa con expresiones: sus huecos legales (`onload   ...   =`, atributos largos antes de `href`) no
# caben en el traslape de un bloque, `<h:script>` lleva prefijo y `&#106;avascript:` es una referencia que el
# navegador resuelve. Se lee entero con expat (por bloques, sin fronteras) y se revisa lo mismo que verá el navegador.
_XHTML = "http://www.w3.org/1999/xhtml"
_SVG_ELEMENTOS_CODIGO = {"script", "foreignobject", "iframe", "object", "embed", "handler", "listener"}
_SVG_ANIMACION = {"set", "animate", "animatetransform", "animatemotion"}
_INVISIBLES = re.compile(r"[\x00-\x20\x7f]+")


class _CodigoEnSvg(Exception):
    pass


class _SvgIlegible(Exception):
    pass


def _local(nombre: str) -> str:
    """«uri local» (expat con espacios de nombres) o «prefijo:local» → «local» en minúsculas."""
    return nombre.rpartition(" ")[2].rpartition(":")[2].lower()


def _revisar_elemento(nombre: str, atributos: dict) -> None:
    elemento = _local(nombre)
    if elemento in _SVG_ELEMENTOS_CODIGO or nombre.startswith(_XHTML + " "):
        raise _CodigoEnSvg
    for llave, valor in atributos.items():
        atributo, valor = _local(llave), _INVISIBLES.sub("", valor).lower()
        if atributo.startswith("on") or "javascript:" in valor or "vbscript:" in valor:
            raise _CodigoEnSvg
        if atributo == "href" and elemento in ("a", "use") and valor.startswith("data:"):
            raise _CodigoEnSvg
        if (
            atributo == "attributename"
            and elemento in _SVG_ANIMACION
            and (_local(valor) == "href" or _local(valor).startswith("on"))
        ):
            raise _CodigoEnSvg


def _svg_con_codigo(archivo) -> bool:
    """¿El SVG trae código? _SvgIlegible si no es XML bien formado o declara entidades (una entidad anidada multiplica
    el texto: «billion laughs»)."""

    def entidad(*_):
        raise _SvgIlegible

    def instruccion(destino, _datos):
        if destino.lower() == "xml-stylesheet":  # una hoja XSLT genera el documento que quiera, con código
            raise _CodigoEnSvg

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = _revisar_elemento
    parser.EntityDeclHandler = entidad
    parser.UnparsedEntityDeclHandler = entidad
    parser.ProcessingInstructionHandler = instruccion
    archivo.seek(0)
    try:
        while bloque := archivo.read(_BLOQUE):
            parser.Parse(bloque, False)
        parser.Parse(b"", True)
    except _CodigoEnSvg:
        return True
    except expat.ExpatError as error:
        raise _SvgIlegible from error
    finally:
        archivo.seek(0)
    return False


def _leer(archivo, n: int) -> bytes:
    archivo.seek(0)
    datos = archivo.read(n)
    archivo.seek(0)
    return datos or b""


def _busca(archivo, patron: re.Pattern) -> bool:
    """¿Aparece `patron` en algún lugar del archivo? Lee por bloques: un CSV de 20 MB no se carga entero."""
    archivo.seek(0)
    cola = b""
    try:
        while bloque := archivo.read(_BLOQUE):
            if patron.search(cola + bloque):
                return True
            cola = bloque[-_TRASLAPE:]
        return False
    finally:
        archivo.seek(0)


def _zip(archivo) -> str:
    try:
        with zipfile.ZipFile(archivo) as z:
            nombres = set(z.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return "desconocido"
    finally:
        archivo.seek(0)
    if "[Content_Types].xml" in nombres:
        for clase, marca in (("docx", "word/"), ("xlsx", "xl/"), ("pptx", "ppt/")):
            if any(n.startswith(marca) for n in nombres):
                return clase
    return "zip"


def _es_texto(cabeza: bytes, completo: bool) -> bool:
    """Texto que una persona escribió: UTF-8 (o Windows-1252, como sale un CSV de Excel en México) sin NUL ni
    caracteres de control fuera de tabulador y saltos."""
    if b"\x00" in cabeza:
        return False
    try:
        texto = codecs.getincrementaldecoder("utf-8")().decode(cabeza, final=completo)
    except UnicodeDecodeError:
        try:
            texto = cabeza.decode("cp1252")
        except UnicodeDecodeError:
            return False
    return not any(ord(c) < 32 and c not in "\t\n\r\f" for c in texto)


def _ftyp(cabeza: bytes) -> str | None:
    """HEIC, M4A, MP4 o 3GP según las marcas de la caja `ftyp`: la principal y luego las compatibles, y decide la
    primera conocida. Una foto HEIC y un video comparten contenedor; solo las marcas los separan."""
    tamano = int.from_bytes(cabeza[:4])
    marcas = [cabeza[8:12], *(cabeza[i : i + 4] for i in range(16, min(tamano, len(cabeza)), 4))]
    for marca in marcas:
        if marca in _HEIF:
            return "heic"
        if marca in _M4A:
            return "m4a"
        if marca in _MP4:
            return "mp4"
        if marca.startswith(b"3g"):
            return "3gp"
    return None


def _id3(cabeza: bytes) -> bool:
    """Versión 2.2 a 2.4 y tamaño «syncsafe»: cada uno de sus cuatro bytes deja libre el bit alto."""
    return (
        cabeza[:3] == b"ID3" and len(cabeza) >= 10 and 2 <= cabeza[3] <= 4 and cabeza[4] != 0xFF
        and all(b < 0x80 for b in cabeza[6:10])
    )  # fmt: skip


def _mpeg(c: bytes) -> bool:
    """Sincronía de MPEG capa III. Solo esa capa: `FF FE`, la marca de un texto en UTF-16, se lee como capa I."""
    return (
        len(c) >= 4 and c[0] == 0xFF and c[1] & 0xE6 == 0xE2 and (c[1] >> 3) & 3 != 1 and c[2] >> 4 != 15
        and (c[2] >> 2) & 3 != 3
    )  # fmt: skip


def _adts(c: bytes) -> bool:
    """Cabecera ADTS: sincronía de 12 bits, capa siempre 0 (eso la separa de un MP3), tasa válida y un marco que por lo
    menos abarque su propia cabecera."""
    if len(c) < 7 or c[0] != 0xFF or c[1] & 0xF6 != 0xF0 or (c[2] >> 2) & 0xF >= _TASAS_ADTS:
        return False
    return ((c[3] & 3) << 11 | c[4] << 3 | c[5] >> 5) >= 7


def _medio(cabeza: bytes) -> str | None:
    """La clase de audio o video de un archivo binario (también HEIC, que comparte contenedor con MP4), o None."""
    if cabeza[4:8] == b"ftyp":
        return _ftyp(cabeza)
    if cabeza[:4] == b"RIFF" and cabeza[8:12] == b"WAVE":
        return "wav"
    if cabeza[:4] == b"OggS" and len(cabeza) >= 27 and cabeza[4] == 0 and not cabeza[5] & 0xF8:
        return "ogg"
    if cabeza.startswith(_AMR):
        return "amr"
    if cabeza[:4] == b"\x1a\x45\xdf\xa3":
        doctype = _DOCTYPE.search(cabeza)
        return {b"webm": "webm", b"matroska": "mkv"}[doctype[1]] if doctype else None
    if _id3(cabeza) or _mpeg(cabeza):
        return "mp3"
    if _adts(cabeza):
        return "aac"
    return None


def detectar(archivo) -> str:
    """La clase real del archivo (una llave de EXTENSIONES o de PELIGROSOS, o «desconocido»). Deja el archivo al
    principio. `archivo` es cualquier objeto con read() y seek() (un UploadedFile, un File, un BytesIO)."""
    cabeza = _leer(archivo, CABEZA)
    inicio = cabeza.lstrip(b"\xef\xbb\xbf \t\r\n")
    es_texto = _es_texto(cabeza, completo=len(cabeza) < CABEZA)
    if cabeza.startswith((b"MZ", b"\x7fELF", b"#!")) and (es_texto or not cabeza.startswith(_AMR)):
        return "ejecutable"
    if cabeza[:4] in _MACH_O:
        return "ejecutable"
    if inicio.startswith(b"%PDF-"):
        return "pdf"
    if cabeza.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if cabeza.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if cabeza[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if cabeza[:4] == b"RIFF" and cabeza[8:12] == b"WEBP":
        return "webp"
    if cabeza.startswith(_OLE):
        return "ole"
    if cabeza[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return _zip(archivo)
    if not es_texto:
        return _medio(cabeza) or "desconocido"
    if _busca(archivo, _SVG):
        try:
            return "svg_script" if _svg_con_codigo(archivo) else "svg"
        except _SvgIlegible:
            return "desconocido"
    if _busca(archivo, _HTML):
        return "html"
    return "texto"


def mime_de(clase: str, extension: str) -> str | None:
    """El Content-Type con que se sirve un archivo de esa clase y esa extensión; None si no corresponden."""
    return EXTENSIONES.get(clase, {}).get(extension)


def extension_de_mime(mime: str) -> str | None:
    """La extensión de un audio o video que llega sin nombre (WhatsApp no le pone nombre a una nota de voz). `mimetypes`
    no sirve: depende del servidor, y con Python 3.13 da .oga para audio/ogg y nada para audio/amr."""
    base = (mime or "").split(";")[0].strip().lower()
    if base.startswith(("audio/", "video/")):
        for extensiones in EXTENSIONES.values():
            for extension, servido in extensiones.items():
                if servido == base:
                    return extension
    return None
