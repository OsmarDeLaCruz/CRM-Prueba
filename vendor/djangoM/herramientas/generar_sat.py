"""Genera `src/djangom/sat/catalogos.py` desde el catálogo oficial `catCFDI` del SAT (CFDI 4.0).

Uso (xlrd no es dependencia de djangoM; se trae solo para esta corrida):

    uv run --with xlrd python herramientas/generar_sat.py RUTA/catCFDI_V_4_AAAAMMDD.xls

El .xls se descarga de la página del Anexo 20 (`URL_ANEXO_20`); su nombre trae la fecha del catálogo. Es dato
externo: guardarlo fuera del repo (no se versiona) y pasar su ruta. La salida es determinista: el mismo archivo da
el mismo `catalogos.py`, byte por byte (la cabecera lleva la fecha y el sha256 del catálogo, nunca la hora de la
corrida).

Qué se genera y de dónde:

- Catálogos completos (solo claves vigentes): c_RegimenFiscal, c_UsoCFDI, c_FormaPago, c_MetodoPago, c_ObjetoImp,
  c_Impuesto, c_TipoFactor, c_TipoDeComprobante, c_Exportacion, c_Periodicidad, c_Meses.
- Subconjuntos: c_Moneda (`MONEDAS`) y c_ClaveUnidad (`UNIDADES`). Para agregar una clave, sumarla a la tupla de
  aquí y regenerar; si la clave no existe en el catálogo, el script se detiene.
- c_ClaveProdServ (~52 mil claves) no se genera: solo la clave genérica 01010101 con su descripción oficial. El
  catálogo completo se carga a una tabla del proyecto con `djangom.sat.fuente.claves_prod_serv(ruta)`.
- c_MotivoCancelacion no viene en el catCFDI: las claves salen del esquema de cancelación (`URL_XSD_CANCELACION`,
  enumeración del atributo `Motivo` de `CancelaCfdi.xsd`) y las descripciones de la página del proceso de
  cancelación (`URL_CANCELACION`). Están fijas en `MOTIVOS_CANCELACION`, abajo.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _cargar_fuente():
    """`djangom.sat.fuente` cargado por ruta: importar el paquete `djangom.sat` cargaría `catalogos.py`, que es justo lo
    que se va a reescribir (y que podría estar roto o no existir todavía)."""
    spec = spec_from_file_location("djangom_sat_fuente", RAIZ / "src" / "djangom" / "sat" / "fuente.py")
    modulo = module_from_spec(spec)
    sys.modules[spec.name] = modulo  # dataclasses busca el módulo de la clase en sys.modules
    spec.loader.exec_module(modulo)
    return modulo


_fuente = _cargar_fuente()
CLAVE_PROD_SERV_HOJA = _fuente.CLAVE_PROD_SERV_HOJA
Hoja = _fuente.Hoja
leer_libro = _fuente.leer_libro
numero_como_texto = _fuente.numero_como_texto

SALIDA = RAIZ / "src" / "djangom" / "sat" / "catalogos.py"

URL_ANEXO_20 = "http://omawww.sat.gob.mx/tramitesyservicios/Paginas/anexo_20.htm"
URL_DOCUMENTOS = "http://omawww.sat.gob.mx/tramitesyservicios/Paginas/documentos/"
URL_CANCELACION = "https://www.sat.gob.mx/minisitio/Factura/cancela_procesocancelacion.htm"
URL_XSD_CANCELACION = (
    "https://www.sat.gob.mx/cs/Satellite?blobcol=urldata&blobkey=id&blobtable=MungoBlobs"
    "&blobwhere=1461175072574&ssbinary=true"
)

# Monedas que se ofrecen. XXX es obligatoria en los CFDI de tipo Pago y Traslado.
MONEDAS = ("MXN", "USD", "EUR", "XXX")

# Unidades de uso común, en el orden en que conviene ofrecerlas: conteo, peso, volumen, longitud, superficie, tiempo.
UNIDADES = (
    "H87",  # Pieza
    "E48",  # Unidad de servicio
    "ACT",  # Actividad
    "XUN",  # Unidad
    "SET",  # Conjunto
    "PR",  # Par
    "XKI",  # Kit (Conjunto de piezas)
    "XBX",  # Caja
    "XPK",  # Paquete
    "E51",  # Trabajo
    "E54",  # Viaje
    "GRM",  # Gramo
    "KGM",  # Kilogramo
    "TNE",  # Tonelada
    "MLT",  # Mililitro
    "LTR",  # Litro
    "MTQ",  # Metro cúbico
    "CMT",  # Centímetro
    "MTR",  # Metro
    "MTK",  # Metro cuadrado
    "HUR",  # Hora
    "DAY",  # Día
    "WEE",  # Semana
    "MON",  # Mes
    "ANN",  # Año
)

# Claves: enumeración de `Motivo` en CancelaCfdi.xsd (URL_XSD_CANCELACION). Descripciones: tal cual en URL_CANCELACION.
MOTIVOS_CANCELACION = (
    ("01", "Comprobantes emitidos con errores con relación."),
    ("02", "Comprobantes emitidos con errores sin relación."),
    ("03", "No se llevó a cabo la operación."),
    ("04", "Operación nominativa relacionada en una factura global."),
)

# (clase, hoja, ancho de la clave numérica, columna de la descripción, doc de la clase)
CATALOGOS = (
    ("RegimenFiscal", "c_RegimenFiscal", 3, 1, "Régimen fiscal del emisor o del receptor."),
    ("UsoCFDI", "c_UsoCFDI", 0, 1, "Uso que el receptor dará al comprobante."),
    ("FormaPago", "c_FormaPago", 2, 1, "Forma en que se pagó (o «99 Por definir» con método PPD)."),
    ("MetodoPago", "c_MetodoPago", 0, 1, "Pago en una exhibición (PUE) o en parcialidades o diferido (PPD)."),
    ("ObjetoImp", "c_ObjetoImp", 2, 1, "Si el concepto es objeto de impuesto."),
    ("Impuesto", "c_Impuesto", 3, 1, "Impuesto federal."),
    ("TipoFactor", "c_TipoFactor", 0, 0, "Cómo se aplica el impuesto: tasa, cuota o exento."),
    ("TipoDeComprobante", "c_TipoDeComprobante", 0, 1, "Ingreso, egreso, traslado, nómina o pago."),
    ("Exportacion", "c_Exportacion", 2, 1, "Si el comprobante ampara una exportación."),
    ("Periodicidad", "c_Periodicidad", 2, 1, "Periodicidad de la factura global."),
    ("Meses", "c_Meses", 2, 1, "Mes o bimestre de la factura global."),
)

# Catálogos cuyos miembros se nombran por su descripción (TipoDeComprobante.INGRESO) y no por su clave.
POR_DESCRIPCION = {"c_TipoDeComprobante"}

HOJAS = [hoja for _, hoja, _, _, _ in CATALOGOS] + ["c_Moneda", "c_ClaveUnidad", CLAVE_PROD_SERV_HOJA]


def _texto(valor) -> str:
    """Literal de Python entre comillas dobles (JSON es Python válido para cadenas)."""
    return json.dumps(valor, ensure_ascii=False)


def _clave(valor, ancho: int) -> str:
    clave = numero_como_texto(valor)
    return clave.zfill(ancho) if ancho and clave.isdigit() else clave


def _miembro(clave: str, descripcion: str, por_descripcion: bool) -> str:
    """Nombre del miembro: la clave («C601» si empieza con dígito) o, si se pide, la descripción sin acentos."""
    if por_descripcion:
        sin_acentos = unicodedata.normalize("NFKD", descripcion).encode("ascii", "ignore").decode()
        nombre = re.sub(r"\W+", "_", sin_acentos).strip("_").upper()
    else:
        nombre = ("C" + clave if clave[0].isdigit() else clave).upper()
    if not nombre.isidentifier():
        raise ValueError(f"La clave {clave!r} no da un nombre de miembro válido.")
    return nombre


def _si(valor) -> bool:
    return str(valor).strip().lower() in {"sí", "si"}


def _clase(nombre: str, doc: str, version: str, pares: list[tuple[str, str]], por_descripcion=False) -> list[str]:
    lineas = [f"class {nombre}(models.TextChoices):", f'    """{doc} {version}."""', ""]
    vistos = set()
    for clave, descripcion in pares:
        if not descripcion:
            raise ValueError(f"{nombre}: la clave {clave} no tiene descripción.")
        miembro = _miembro(clave, descripcion, por_descripcion)
        if miembro in vistos:
            raise ValueError(f"{nombre}: clave repetida {clave}.")
        vistos.add(miembro)
        lineas.append(f"    {miembro} = {_texto(clave)}, {_texto(descripcion)}")
    return lineas + ["", ""]


def _conjunto(claves) -> str:
    return "frozenset({" + ", ".join(_texto(c) for c in sorted(claves)) + "})"


def _regimenes(texto) -> list[str]:
    """«601, 603,626» o 605.0 (una sola clave guardada como número) a claves de 3 dígitos."""
    return re.findall(r"\d{3}", numero_como_texto(texto))


def _hoja(hojas: dict[str, Hoja], nombre: str) -> Hoja:
    if nombre not in hojas:
        raise ValueError(f"Falta la hoja {nombre} en el catálogo.")
    return hojas[nombre]


def _subconjunto(hoja: Hoja, claves: tuple[str, ...], columna: int) -> list[tuple[str, str, tuple]]:
    filas = {numero_como_texto(f[0]): f for f in hoja.vigentes()}
    faltan = [c for c in claves if c not in filas]
    if faltan:
        raise ValueError(f"{hoja.nombre}: no existen (o no están vigentes) {', '.join(faltan)}.")
    return [(c, str(filas[c][columna]).strip(), filas[c]) for c in claves]


def generar(hojas: dict[str, Hoja], fuente: dict[str, str]) -> str:
    """El texto de `catalogos.py`. Puro: mismas hojas y misma fuente, mismo texto."""
    cuerpo: list[str] = []
    versiones: dict[str, str] = {}
    extra: dict[str, list[str]] = {}

    for clase, nombre, ancho, columna, doc in CATALOGOS:
        hoja = _hoja(hojas, nombre)
        versiones[nombre] = hoja.version()
        filas = hoja.vigentes()
        pares = [(_clave(f[0], ancho), str(f[columna]).strip()) for f in filas]
        # Claves de una letra (I, E, T…) chocan con E741 y no se leen: esas toman el nombre de la descripción.
        cuerpo += _clase(clase, doc, f"{nombre}, {hoja.version()}", pares, por_descripcion=nombre in POR_DESCRIPCION)

        if nombre == "c_RegimenFiscal":
            fisica = [c for (c, _), f in zip(pares, filas, strict=True) if _si(f[2])]
            moral = [c for (c, _), f in zip(pares, filas, strict=True) if _si(f[3])]
            extra[clase] = [
                "# Regímenes que aplican a cada tipo de persona (columnas «Física» y «Moral» del catálogo).",
                f"REGIMENES_PERSONA_FISICA = {_conjunto(fisica)}",
                f"REGIMENES_PERSONA_MORAL = {_conjunto(moral)}",
            ]
        elif nombre == "c_UsoCFDI":
            fisica = [c for (c, _), f in zip(pares, filas, strict=True) if _si(f[2])]
            moral = [c for (c, _), f in zip(pares, filas, strict=True) if _si(f[3])]
            receptor = [
                f"    {_texto(c)}: {_conjunto(_regimenes(f[6]))}," for (c, _), f in zip(pares, filas, strict=True)
            ]
            extra[clase] = [
                "# Usos que aplican a cada tipo de persona receptora (columnas «Física» y «Moral» del catálogo).",
                f"USOS_PERSONA_FISICA = {_conjunto(fisica)}",
                f"USOS_PERSONA_MORAL = {_conjunto(moral)}",
                "# Regímenes fiscales del receptor con los que se admite cada uso (columna «Régimen Fiscal Receptor»).",
                "USO_REGIMENES_RECEPTOR = {",
                *receptor,
                "}",
            ]
        if clase in extra:
            cuerpo += extra[clase] + ["", ""]

    moneda = _hoja(hojas, "c_Moneda")
    versiones["c_Moneda"] = moneda.version()
    monedas = _subconjunto(moneda, MONEDAS, 1)
    cuerpo += _clase(
        "Moneda",
        "Monedas de uso frecuente (subconjunto; para agregar otra, sumarla a MONEDAS en herramientas/generar_sat.py y "
        "regenerar).",
        f"c_Moneda, {moneda.version()}",
        [(c, d) for c, d, _ in monedas],
    )
    cuerpo += [
        "# Decimales que admite cada moneda en los importes del CFDI (columna «Decimales»).",
        "MONEDA_DECIMALES = {" + ", ".join(f"{_texto(c)}: {int(numero_como_texto(f[2]))}" for c, _, f in monedas) + "}",
        "",
        "",
    ]

    unidad = _hoja(hojas, "c_ClaveUnidad")
    versiones["c_ClaveUnidad"] = unidad.version()
    cuerpo += _clase(
        "ClaveUnidad",
        "Unidades de uso común (subconjunto; para agregar otra, sumarla a UNIDADES en herramientas/generar_sat.py y "
        "regenerar). La etiqueta es la columna «Nombre».",
        f"c_ClaveUnidad, {unidad.version()}",
        [(c, d) for c, d, _ in _subconjunto(unidad, UNIDADES, 1)],
    )

    cuerpo += _clase(
        "MotivoCancelacion",
        "Motivo de cancelación. No viene en el catCFDI: claves del esquema de cancelación y descripciones de la página "
        "del proceso de cancelación del SAT (ver cabecera).",
        "c_MotivoCancelacion",
        list(MOTIVOS_CANCELACION),
    )

    prod_serv = _hoja(hojas, CLAVE_PROD_SERV_HOJA)
    versiones[CLAVE_PROD_SERV_HOJA] = prod_serv.version()
    generica = next((f for f in prod_serv.vigentes() if _clave(f[0], 8) == "01010101"), None)
    if generica is None:
        raise ValueError("c_ClaveProdServ: no está la clave genérica 01010101.")
    cuerpo += [
        "# c_ClaveProdServ completo (~52 mil claves) no vive en código: ver djangom.sat.fuente.claves_prod_serv.",
        'CLAVE_PROD_SERV_GENERICA = "01010101"',
        f"CLAVE_PROD_SERV_GENERICA_DESCRIPCION = {_texto(str(generica[1]).strip())}",
    ]

    cabecera = [
        '"""Catálogos del SAT para CFDI 4.0. ARCHIVO GENERADO por herramientas/generar_sat.py: no editar a mano.',
        "",
        "Fuente: catálogo oficial catCFDI del Anexo 20.",
        f"    archivo: {fuente['archivo']}",
        f"    fecha del catálogo: {fuente['fecha']}",
        f"    sha256: {fuente['sha256']}",
        f"    descarga: {fuente['url']}",
        f"    página: {URL_ANEXO_20}",
        "",
        "c_MotivoCancelacion no viene en el catCFDI:",
        f"    claves: {URL_XSD_CANCELACION}",
        f"    descripciones: {URL_CANCELACION}",
        "",
        "Versión de cada catálogo dentro del archivo: VERSIONES. Solo se incluyen claves vigentes (sin fin de vigencia).",
        "Para regenerar: uv run --with xlrd python herramientas/generar_sat.py RUTA/catCFDI_V_4_AAAAMMDD.xls",
        '"""',
        "",
        "from django.db import models",
        "",
        "FUENTE = {",
        *(f"    {_texto(k)}: {_texto(fuente[k])}," for k in ("archivo", "fecha", "sha256", "url")),
        "}",
        "",
        "VERSIONES = {",
        *(f"    {_texto(k)}: {_texto(v)}," for k, v in versiones.items()),
        "}",
        "",
        "",
    ]
    return "\n".join(cabecera + cuerpo) + "\n"


def formatear(texto: str) -> str:
    """Pasa el texto por `ruff format` con la configuración del repo, para que el archivo generado quede igual que
    el resto del código. La versión de ruff está fijada en uv.lock, así que el resultado es estable."""
    ruff = shutil.which("ruff")
    if ruff is None:
        raise RuntimeError("Falta ruff: correr con uv run (está en el grupo dev).")
    resultado = subprocess.run(
        [ruff, "format", "--stdin-filename", str(SALIDA), "-"],
        input=texto,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=RAIZ,
        check=True,
    )
    return resultado.stdout


def fuente_de(ruta: Path) -> dict[str, str]:
    """Nombre, fecha (de «_AAAAMMDD.xls» en el nombre), sha256 y URL de descarga del archivo fuente."""
    coincide = re.search(r"_(\d{4})(\d{2})(\d{2})\.xls$", ruta.name)
    fecha = "-".join(coincide.groups()) if coincide else "desconocida"
    return {
        "archivo": ruta.name,
        "fecha": fecha,
        "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(),
        "url": URL_DOCUMENTOS + ruta.name,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("xls", type=Path, help="catCFDI_V_4_AAAAMMDD.xls descargado del Anexo 20")
    parser.add_argument("--salida", type=Path, default=SALIDA, help=f"archivo a escribir (por defecto {SALIDA})")
    args = parser.parse_args(argv)
    texto = formatear(generar(leer_libro(args.xls, HOJAS), fuente_de(args.xls)))
    args.salida.write_text(texto, encoding="utf-8")
    print(f"Escrito {args.salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
