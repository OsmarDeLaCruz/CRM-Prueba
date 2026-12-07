"""Importes con letra, como los lleva una cotización o una factura en México: «MIL DOSCIENTOS PESOS 50/100 M.N.».

Puro: sin modelos ni settings. Reglas del español que importan aquí:

- Apócope ante sustantivo: «veintiún mil», «un millón», «treinta y un pesos», pero «ciento uno» al final de un número
  que no precede a nada (`numero_a_letras(101)`).
- «cien» exacto y «ciento» con algo detrás; «mil» y no «un mil».
- «un millón de pesos» y «dos millones de pesos»: con millones exactos va «de» antes de la moneda.
- Hasta billones (10¹²) en la escala larga: «mil millones», no «un billón», para 10⁹.
"""

from decimal import ROUND_HALF_UP, Decimal

UNIDADES = [
    "", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce", "trece",
    "catorce", "quince", "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte", "veintiuno", "veintidós",
    "veintitrés", "veinticuatro", "veinticinco", "veintiséis", "veintisiete", "veintiocho", "veintinueve",
]  # fmt: skip
DECENAS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
CENTENAS = [
    "", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos", "setecientos",
    "ochocientos", "novecientos",
]  # fmt: skip
MAXIMO = 10**18 - 1

# Nombre de la moneda en singular y plural, y lo que va tras los centavos.
MONEDAS = {
    "MXN": ("peso", "pesos", "M.N."),
    "USD": ("dólar", "dólares", "USD"),
    "EUR": ("euro", "euros", "EUR"),
}


def _apocope(texto: str) -> str:
    """«uno» al final pasa a «un» y «veintiuno» a «veintiún» (ante mil, millón o el nombre de la moneda)."""
    if texto.endswith("veintiuno"):
        return texto[: -len("veintiuno")] + "veintiún"
    if texto == "uno" or texto.endswith(" uno"):
        return texto[:-1]
    return texto


def _menor_de_mil(n: int) -> str:
    centenas, resto = divmod(n, 100)
    partes = []
    if centenas:
        partes.append("cien" if n == 100 else CENTENAS[centenas])
    if resto < 30:
        if resto:
            partes.append(UNIDADES[resto])
    else:
        decenas, unidades = divmod(resto, 10)
        partes.append(DECENAS[decenas] + (f" y {UNIDADES[unidades]}" if unidades else ""))
    return " ".join(partes)


def _menor_de_millon(n: int) -> str:
    miles, resto = divmod(n, 1000)
    partes = []
    if miles == 1:
        partes.append("mil")
    elif miles:
        partes.append(f"{_apocope(_menor_de_mil(miles))} mil")
    if resto:
        partes.append(_menor_de_mil(resto))
    return " ".join(partes)


def numero_a_letras(n: int) -> str:
    """El entero `n` (0 ≤ n < 10¹⁸) en letras minúsculas: 1234 → «mil doscientos treinta y cuatro»."""
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError(f"numero_a_letras espera un entero, no {type(n).__name__}.")
    if not 0 <= n <= MAXIMO:
        raise ValueError(f"numero_a_letras va de 0 a {MAXIMO}; llegó {n}.")
    if n == 0:
        return "cero"
    billones, resto = divmod(n, 10**12)
    millones, resto = divmod(resto, 10**6)
    partes = []
    if billones:
        partes.append("un billón" if billones == 1 else f"{_apocope(_menor_de_millon(billones))} billones")
    if millones:
        partes.append("un millón" if millones == 1 else f"{_apocope(_menor_de_millon(millones))} millones")
    if resto:
        partes.append(_menor_de_millon(resto))
    return " ".join(partes)


def importe_con_letra(monto, moneda: str = "MXN") -> str:
    """«MIL DOSCIENTOS PESOS 50/100 M.N.»: la parte entera en letras y los centavos en número, en mayúsculas.

    El monto se redondea a centavos (medio hacia arriba). Una moneda sin nombre conocido usa su clave: «… 00/100 GBP».
    """
    monto = Decimal(str(monto)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if monto < 0:
        raise ValueError(f"El importe con letra no admite negativos; llegó {monto}.")
    enteros = int(monto)
    centavos = int((monto - enteros) * 100)
    singular, plural, sufijo = MONEDAS.get(moneda, (moneda, moneda, moneda))
    if enteros == 1:
        letras = f"un {singular}"
    else:
        letras = _apocope(numero_a_letras(enteros))
        # «un millón de pesos», «dos millones de pesos»; «un millón cien pesos» no lleva «de».
        exacto = enteros >= 10**6 and enteros % 10**6 == 0
        letras = f"{letras} {'de ' if exacto else ''}{plural}"
    return f"{letras} {centavos:02d}/100 {sufijo}".upper()
