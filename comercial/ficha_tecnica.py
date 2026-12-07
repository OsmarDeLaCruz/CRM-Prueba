"""Ficha técnica de una partida, la segunda hoja de la cotización con equipo: los componentes con su descripción extendida,
las observaciones, la foto y las tablas «Datos del fluido» y «Datos de operación» (como las de las cotizaciones de
Bocoflusa que el cliente pidió de modelo).

Dos clases de datos, que no se mezclan (cambios del 30 de noviembre de 2026, tareas 14 y 15):
- Las especificaciones del PRODUCTO (las de su familia: tipo de bomba, potencia del motor, medida del sello…) se capturan
  una sola vez en la ficha del producto (Productos, «Especificaciones técnicas») y salen por componente en el PDF.
- Los datos de la APLICACIÓN del cliente (fluido, presión de vapor, pH, sólidos, temperatura, gravedad, viscosidad,
  corrosivo, abrasivo, flujo, carga dinámica…) no son de la bomba: se capturan en la partida de la cotización, editables.
  Llegan precargados del levantamiento de la cotización, si lo hay; si no, se escriben a mano. Lo que quede vacío se
  imprime como «Sin información».
Las observaciones y las tablas son de cara al cliente: las notas internas y los costos nunca salen aquí.
"""

from decimal import Decimal
from itertools import zip_longest

from django import forms

SIN_INFORMACION = "Sin información"

DATOS_FLUIDO = (
    ("fluido", "Nombre del fluido"), ("presion_vapor", "Presión de vapor"), ("ph", "PH"),
    ("solidos", "Sólidos en líquido"), ("tam_solidos", "Tamaño de sólidos"), ("pct_solidos", "% de sólidos"),
    ("inflamable", "Inflamable"), ("temperatura", "Temperatura del líquido"), ("gravedad", "Gravedad específica"),
    ("viscosidad", "Viscosidad"), ("corrosivo", "Corrosivo"), ("abrasivo", "Abrasivo"),
)  # fmt: skip
DATOS_OPERACION = (
    ("flujo_diseno", "Flujo de diseño"), ("flujo_max", "Flujo máximo"), ("flujo_min", "Flujo mínimo"),
    ("npshd", "NPSHd"), ("carga", "Carga dinámica total"), ("recorte", "Recorte de impulsor"),
    ("npsh_req", "NPSH requerido"),
)  # fmt: skip
GRUPO_FLUIDO = ("Datos del fluido", DATOS_FLUIDO)
GRUPO_OPERACION = ("Datos de operación", (*DATOS_OPERACION, ("observaciones_fluido", "Observaciones del fluido")))
# Lo que pide cada familia de producto (Configuración › Familias de productos, por su clave): solo datos del producto
# mismo. Una familia sin renglón (la que COEBSA agregue, o «otro») no lleva datos propios; todas admiten además los datos
# que se añadan a mano (`extras`). El fluido y la operación son de la aplicación y van en la partida (GRUPOS_GENERALES).
POR_FAMILIA = {
    "bomba": (("Características de la bomba", (
        ("b_tipo", "Tipo de bomba"), ("b_rpm", "Velocidad (RPM)"), ("b_succion", "Diámetro de succión"),
        ("b_descarga", "Diámetro de descarga"), ("b_material_cuerpo", "Material del cuerpo"),
        ("b_material_impulsor", "Material del impulsor"), ("b_sello", "Tipo de sello"),
        ("b_presion_max", "Presión máxima"), ("b_temp_max", "Temperatura máxima"))),),
    "motor": (("Características del motor", (
        ("m_potencia", "Potencia (HP)"), ("m_voltaje", "Voltaje"), ("m_rpm", "Velocidad (RPM)"), ("m_fases", "Fases"),
        ("m_frecuencia", "Frecuencia"), ("m_armazon", "Armazón (frame)"), ("m_proteccion", "Protección (IP) y carcasa"),
        ("m_factor_servicio", "Factor de servicio"), ("m_eficiencia", "Eficiencia"), ("m_montaje", "Montaje"))),),
    "sello": (("Características del sello", (
        ("s_tipo", "Tipo de sello"), ("s_diametro", "Diámetro de flecha"), ("s_cara_rotativa", "Cara rotativa"),
        ("s_cara_estacionaria", "Cara estacionaria"), ("s_elastomero", "Material del elastómero"),
        ("s_presion_max", "Presión máxima"), ("s_temp_max", "Temperatura máxima"), ("s_norma", "Serie o norma"))),),
    "o_ring": (("Características del O-ring", (
        ("o_diametro_int", "Diámetro interior"), ("o_diametro_ext", "Diámetro exterior"),
        ("o_seccion", "Sección (cuerda)"), ("o_material", "Material"), ("o_dureza", "Dureza (Shore A)"),
        ("o_temp_min", "Temperatura mínima"), ("o_temp_max", "Temperatura máxima"),
        ("o_medida", "Medida (AS568 o métrica)"))),),
    "empaque": (("Características del empaque", (
        ("e_seccion", "Sección"), ("e_longitud", "Longitud"), ("e_material", "Material"), ("e_aplicacion", "Aplicación"),
        ("e_presion_max", "Presión máxima"), ("e_temp_max", "Temperatura máxima"), ("e_ph", "Rango de pH"))),),
    "impulsor": (("Características del impulsor", (
        ("i_diametro", "Diámetro"), ("i_tipo", "Tipo (cerrado, semiabierto, abierto)"), ("i_material", "Material"),
        ("i_alabes", "Número de álabes"), ("i_barreno", "Barreno y cuñero"), ("i_bomba", "Bomba compatible"))),),
    "intercambiador": (("Características del intercambiador", (
        ("x_tipo", "Tipo"), ("x_area", "Área de transferencia"), ("x_placas", "Número de placas"),
        ("x_material", "Material"), ("x_presion_max", "Presión máxima"), ("x_temp_max", "Temperatura máxima"),
        ("x_conexiones", "Conexiones"))),),
    "refaccion": (("Características de la refacción", (
        ("r_tipo", "Tipo de pieza"), ("r_material", "Material"), ("r_medida", "Medida"),
        ("r_compatible", "Equipo compatible"), ("r_parte", "Número de parte del fabricante"))),),
    "servicio": (),
}  # fmt: skip
GRUPOS_GENERALES = (GRUPO_FLUIDO, GRUPO_OPERACION)
MAX_EXTRAS = 20


def grupos_de(familia: str):
    """[(título, ((clave, etiqueta), …))] de las especificaciones que pide la familia."""
    return POR_FAMILIA.get(familia or "", ())


def campos_de(familia: str) -> tuple[str, ...]:
    return tuple(clave for _, campos in grupos_de(familia) for clave, _ in campos)


# Los datos del producto (los de todas las familias) y los de la aplicación del cliente (las dos tablas del PDF).
CAMPOS_TECNICOS = tuple(dict.fromkeys(clave for grupos in POR_FAMILIA.values() for _, campos in grupos for clave, _ in campos))
CAMPOS_APLICACION = tuple(clave for _, campos in GRUPOS_GENERALES for clave, _ in campos)
_TABLAS = set(CAMPOS_APLICACION)


class FichaTecnicaForm(forms.Form):
    """Lo que se escribe en la cotización para la ficha técnica de una partida: las observaciones y los datos de la
    aplicación del cliente (fluido y operación), editables y precargados del levantamiento."""

    observaciones = forms.CharField(label="Observaciones", required=False, max_length=1000,
                                    widget=forms.Textarea(attrs={"rows": 2}),
                                    help_text="Sale en el PDF, bajo los componentes.")  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for _, campos in GRUPOS_GENERALES:
            for clave, etiqueta in campos:
                self.fields[clave] = forms.CharField(label=etiqueta, required=False,
                                                     max_length=300 if clave == "observaciones_fluido" else 80)

    def grupos(self):
        """[(título, [campos])] de los datos de la aplicación, para pintarlos."""
        return [(titulo, [self[clave] for clave, _ in campos]) for titulo, campos in GRUPOS_GENERALES]

    def datos(self) -> dict:
        """Los datos de la aplicación escritos, sin los vacíos."""
        return {c: v for c in CAMPOS_APLICACION if (v := (self.cleaned_data.get(c) or "").strip())}


def _numero(valor) -> str:
    texto = f"{Decimal(valor):,.2f}".rstrip("0").rstrip(".")
    return texto or "0"


def _con_unidad(valor, unidad: str) -> str:
    return f"{_numero(valor)} {unidad}".strip() if valor is not None else ""


def de_levantamiento(lev) -> dict:
    """Lo que el levantamiento de la cotización ya dice de los datos técnicos (para ofrecerlo de entrada, sin guardarlo)."""
    if lev is None:
        return {}
    caracteristicas = set(lev.caracteristicas or [])
    datos = {
        "fluido": lev.fluido,
        "temperatura": f"{_numero(lev.temperatura_normal)} °C" if lev.temperatura_normal is not None else "",
        "gravedad": lev.densidad, "viscosidad": lev.viscosidad,
        "solidos": ("Sí" + (f": {lev.solidos_detalle}" if lev.solidos_detalle else "")) if lev.contiene_solidos else "",
        "inflamable": "Sí" if "inflamable" in caracteristicas else "",
        "corrosivo": "Sí" if "corrosivo" in caracteristicas else "",
        "abrasivo": "Sí" if "abrasivo" in caracteristicas else "",
        "flujo_diseno": _con_unidad(lev.flujo_valor, lev.flujo_unidad),
        "flujo_max": _con_unidad(lev.flujo_max, lev.flujo_unidad),
        "flujo_min": _con_unidad(lev.flujo_min, lev.flujo_unidad),
    }  # fmt: skip
    return {k: v for k, v in datos.items() if v}


def iniciales(ext, lev, partida=None) -> dict:
    """Los datos de la aplicación de una partida: lo que trae el levantamiento y, encima, lo que la partida ya tiene
    guardado (lo escrito a mano manda). El producto ya no aporta: sus datos de fluido y operación se retiraron."""
    guardado = dict(getattr(ext, "datos_tecnicos", None) or {})
    return {**de_levantamiento(lev), **guardado, "observaciones": getattr(ext, "observaciones", "") or ""}


def extras_de(datos) -> list[tuple[str, str]]:
    """Los datos que se añadieron a mano: [(dato, valor)] sin los incompletos."""
    filas = []
    for fila in (datos or {}).get("extras") or []:
        if isinstance(fila, (list, tuple)) and len(fila) == 2 and str(fila[0]).strip() and str(fila[1]).strip():
            filas.append((str(fila[0]).strip(), str(fila[1]).strip()))
    return filas


def etiquetados(datos, familia: str | None = None) -> list[tuple[str, str]]:
    """[(dato, valor)] de unas especificaciones técnicas guardadas, en el orden de la ficha y sin los vacíos. Con
    `familia`, solo lo que esa familia pide; sin ella, todo lo guardado. Al final, los datos añadidos a mano."""
    datos = datos or {}
    permitidas = None if familia is None else set(campos_de(familia))
    filas = []
    for grupos in POR_FAMILIA.values():
        for _, campos in grupos:
            for clave, etiqueta in campos:
                if datos.get(clave) and (permitidas is None or clave in permitidas) and (etiqueta, datos[clave]) not in filas:
                    filas.append((etiqueta, datos[clave]))
    return filas + extras_de(datos)


def propias_de(producto) -> list[tuple[str, str]]:
    """Las especificaciones de un producto que no son de las tablas de fluido y operación (esas salen aparte): las de su
    familia y los datos añadidos a mano. Es lo que el PDF imprime por componente."""
    ficha = getattr(producto, "ficha", None) if producto is not None else None
    datos = getattr(ficha, "datos_tecnicos", None) or {}
    if not datos:
        return []
    familia = getattr(ficha, "familia", "") or ""
    filas = [(etiqueta, datos[clave]) for _, campos in grupos_de(familia) for clave, etiqueta in campos
             if clave not in _TABLAS and datos.get(clave)]
    return filas + extras_de(datos)


def especificaciones_de(partida, familias: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(componente, [(dato, valor)])] de lo que el PDF dice de cada componente de la partida (sus piezas o, sin ellas, el
    producto mismo) además de las tablas de fluido y operación."""
    piezas = getattr(partida, "piezas", None)
    if piezas is None:
        piezas = list(partida.componentes.select_related("producto"))
    if piezas:
        candidatos = [(_etiqueta_de(c.producto, "", familias, c.descripcion), c.producto) for c in piezas]
    elif partida.producto_id:
        ext = getattr(partida, "ext", None)
        candidatos = [(_etiqueta_de(partida.producto, getattr(ext, "familia", "") or "", familias), partida.producto)]
    else:
        candidatos = []
    salida = []
    for nombre, producto in candidatos:
        filas = propias_de(producto)
        if filas:
            salida.append((nombre, filas))
    return salida


def vista_de(partida=None) -> list[tuple[str, list[tuple[str, str]]]]:
    """[(grupo, [(dato, valor)])] de las especificaciones propias de cada componente de la partida (las del producto),
    que salen en el PDF y se muestran en la pantalla sin capturarse ahí."""
    if partida is None:
        return []
    from nucleo.models import Familia

    return [(f"Especificaciones · {nombre}", filas) for nombre, filas in especificaciones_de(partida, Familia.nombres())]


def tablas(ext, lev, partida=None) -> tuple[list, list, str]:
    """(filas del fluido, filas de operación, observaciones del fluido) para el PDF, con «Sin información» donde falte.
    Lo guardado en la partida manda, luego el producto y el levantamiento completa lo que falte."""
    d = iniciales(ext, lev, partida)
    fluido = [(etiqueta, d.get(c) or SIN_INFORMACION) for c, etiqueta in DATOS_FLUIDO]
    operacion = [(etiqueta, d.get(c) or SIN_INFORMACION) for c, etiqueta in DATOS_OPERACION]
    return fluido, operacion, d.get("observaciones_fluido", "")


def hay_datos(ext, lev, partida=None) -> bool:
    d = iniciales(ext, lev, partida)
    return any(d.get(c) for c, _ in (*DATOS_FLUIDO, *DATOS_OPERACION))


def _etiqueta_de(producto, partida_familia: str, familias: dict, texto: str = "") -> str:
    """El nombre del componente: la familia del producto (Bomba, Motor, Sello…), su categoría o, sin ellas, la primera
    palabra de su descripción («Cople marca Falk…» → «Cople»)."""
    ficha = getattr(producto, "ficha", None) if producto is not None else None
    clave = (getattr(ficha, "familia", "") or partida_familia or "")
    if clave and familias.get(clave):
        return familias[clave]
    categoria = getattr(producto, "categoria", None) if producto is not None else None
    palabras = (texto or "").split()
    return getattr(categoria, "nombre", "") or (palabras[0].capitalize() if palabras else "Componente")


def _descripcion_de(producto, propia: str) -> str:
    """La descripción extendida: lo que se escribió en la pieza si es más que el nombre del producto; si no, la
    descripción del producto (o su nombre, si no tiene)."""
    propia = (propia or "").strip()
    if producto is None:
        return propia
    if propia and propia != producto.nombre:
        return propia
    return (producto.descripcion or "").strip() or producto.nombre


def componentes_de(partida, familias: dict) -> list[tuple[str, str]]:
    """[(componente, descripción extendida)] de una partida: las piezas de su acoplamiento o, sin ellas, el producto de
    la partida misma."""
    piezas = getattr(partida, "piezas", None)
    if piezas is None:
        piezas = list(partida.componentes.select_related("producto"))
    if piezas:
        return [(_etiqueta_de(c.producto, "", familias, c.descripcion), _descripcion_de(c.producto, c.descripcion))
                for c in piezas]
    ext = getattr(partida, "ext", None)
    familia = getattr(ext, "familia", "") or ""
    if partida.producto_id or (partida.descripcion or "").strip():
        etiqueta = _etiqueta_de(partida.producto, familia, familias) if partida.producto_id else "Equipo"
        return [(etiqueta, _descripcion_de(partida.producto, partida.descripcion))]
    return []


def fichas(cot, partidas, foto_de) -> list[dict]:
    """Los bloques de segunda hoja del PDF: uno por cada partida que es un equipo o tiene acoplamiento, observaciones o
    datos técnicos. `foto_de(partida)` da la foto como data: (comercial.vistas_cotizaciones._foto)."""
    from nucleo.models import Familia

    familias = Familia.nombres()
    lev = cot.levantamiento
    salida = []
    for n, p in enumerate(partidas, start=1):
        ext = getattr(p, "ext", None)
        observaciones = (getattr(ext, "observaciones", "") or "").strip()
        es_equipo = getattr(ext, "tipo", "") == "equipo"
        foto = foto_de(p)
        especificaciones = especificaciones_de(p, familias)
        # Sale por lo capturado en la partida; el levantamiento solo completa las tablas de la hoja que ya sale.
        if not (p.piezas or observaciones or hay_datos(ext, None, p) or es_equipo or foto or especificaciones):
            continue
        fluido, operacion, nota = tablas(ext, lev, p)
        if nota:
            operacion = [*operacion, ("Observaciones del fluido", nota)]
        # Dos tablas lado a lado: las filas del fluido a la izquierda y las de operación a la derecha.
        datos = [(a[0], a[1], b[0], b[1]) for a, b in zip_longest(fluido, operacion, fillvalue=("", ""))]
        if not (p.piezas or es_equipo or hay_datos(ext, lev, p)):
            datos = []  # solo foto o especificaciones: no se imprimen tablas llenas de «Sin información»
        salida.append({
            "n": n, "titulo": p.descripcion.split("\n")[0][:120], "filas": componentes_de(p, familias),
            "observaciones": observaciones, "foto": foto, "datos": datos, "especificaciones": especificaciones,
        })  # fmt: skip
    return salida
