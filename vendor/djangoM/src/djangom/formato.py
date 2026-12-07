"""Formato canónico de cifras y fechas: el único lugar donde se decide cómo se lee un número o una fecha en pantalla,
en el PDF y en un campo de formulario.

En plantillas, con `djangom.ui` instalado: `{% load djangom_formato %}`.
{{ venta.total|dinero:venta.moneda }}        → $1,845,999.00 · -$12.50 · $3,000.00 USD (siempre dos decimales)
{{ partida.precio_unitario|precio }}          → $12.50 · $0.4567 (dos decimales, o hasta cuatro si los trae)
{{ existencia.cantidad|cantidad }}            → 1,250 · 12.5 · 0.125 (hasta cuatro decimales, sin ceros de relleno)
{{ total|dinero_compacto }}                   → $1.2 M · $350 mil · $1.5 mil · $900 (ejes y cifras de gráficas)
{{ tasa|porcentaje }} {{ tasa|porcentaje:4 }} → 42 % · 10.6667 % (una fracción: 0.42 es 42 %)
{{ venta.fecha|fecha_corta }}                 → 16 oct 2026 (en español y en minúsculas, sin depender del idioma)
{{ tarea.vence|fecha_corta:False }}           → 16 oct (sin el año)
{{ registro.fecha|fecha_hora }}               → 16 oct 2026 14:05 (en la hora local)
{{ poliza.vence|cuando }}                     → <time class="dm-cuando" …>En 3 días</time> (relativa, con su urgencia)
{{ form.precio.value|numero_campo:2 }}        → 1845999.00 · 0.4567 (el value de un <input type=number>)

Para leer un número capturado (formulario, Excel, XML): `decimal_de(valor, decimales, nombre, maximo=, miles=)`, que
da ValidationError y nunca InvalidOperation.

En formularios, `CampoNumero` en vez de `forms.NumberInput`: un DecimalField(decimal_places=4) pintaba «1845999.0000».
Vacío: «—» en las cifras, "" en fechas y campos. Lo que no es número se muestra tal cual.
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, getcontext

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from djangom import fechas

VACIO = "—"
MONEDA_LOCAL = "MXN"


def a_decimal(valor) -> Decimal | None:
    """El valor como Decimal finito; None si está vacío o no es número. Un float pasa por su texto (0.1 es 0.1)."""
    if valor is None or valor == "" or isinstance(valor, bool):
        return None
    try:
        numero = valor if isinstance(valor, Decimal) else Decimal(str(valor).strip())
    except (InvalidOperation, ValueError):
        return None
    return numero if numero.is_finite() else None


def decimal_de(valor, decimales: int, nombre: str, *, maximo: Decimal | None = None, miles: bool = False) -> Decimal:
    """`valor` como Decimal con a lo más `decimales` decimales: la lectura de todo número que captura el usuario o llega
    de un archivo. ValidationError con `nombre` al frente si no es un número finito, trae más decimales o pasa de
    `maximo` en valor absoluto (o de lo que cabe en la precisión de Decimal). Con `miles`, quita comas y «$» («$1,500»).
    El cero negativo vuelve como cero.

    El tamaño se revisa antes de redondear: quantize lanza InvalidOperation si el resultado pasa de 28 dígitos («1e30»
    con 4 decimales), y eso era un 500 en vez de un error del campo."""
    texto = str(valor).strip()
    if miles:
        texto = texto.replace(",", "").replace("$", "").strip()
    try:
        numero = Decimal(texto)
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{nombre}: «{valor}» no es un número.") from None
    if not numero.is_finite():
        raise ValidationError(f"{nombre}: «{valor}» no es un número.")
    if (maximo is not None and abs(numero) > maximo) or numero.adjusted() + 1 + decimales > getcontext().prec:
        raise ValidationError(f"{nombre} es demasiado grande.")
    redondo = numero.quantize(Decimal(1).scaleb(-decimales))
    if redondo != numero:
        raise ValidationError(f"{nombre} admite hasta {decimales} decimales.")
    return redondo.copy_abs() if redondo.is_zero() else redondo


def cifra(numero: Decimal, minimo: int = 0, maximo: int | None = 4, miles: bool = True) -> str:
    """El número redondeado a `maximo` decimales (None: sin redondear), sin ceros de relleno más allá de `minimo`."""
    if maximo is not None:
        numero = numero.quantize(Decimal(1).scaleb(-maximo), ROUND_HALF_UP)
    entero, _, fraccion = format(abs(numero), ",f" if miles else "f").partition(".")
    fraccion = fraccion.rstrip("0").ljust(minimo, "0")
    texto = f"{entero}.{fraccion}" if fraccion else entero
    return f"-{texto}" if numero < 0 and texto.strip("0.,") else texto


def _crudo(valor) -> str:
    return VACIO if valor is None or valor == "" else str(valor)


def cantidad(valor) -> str:
    numero = a_decimal(valor)
    return _crudo(valor) if numero is None else cifra(numero)


def _con_moneda(numero: Decimal, texto: str, moneda: str) -> str:
    signo = "-" if numero < 0 and texto.strip("0.,") else ""
    sufijo = f" {moneda}" if moneda and moneda != MONEDA_LOCAL else ""
    return f"{signo}${texto}{sufijo}"


def precio(valor, moneda: str = MONEDA_LOCAL) -> str:
    """Un precio o costo unitario: puede traer fracciones de centavo (Creativo H151: $0.9358 por pieza)."""
    numero = a_decimal(valor)
    if numero is None:
        return _crudo(valor)
    return _con_moneda(numero, cifra(abs(numero), 2, 4), moneda)


def dinero(valor, moneda: str = MONEDA_LOCAL, centavos: bool = True) -> str:
    """Un importe o total. `centavos=False` los omite si el monto es entero, para una tarjeta («$85,000»)."""
    numero = a_decimal(valor)
    if numero is None:
        return _crudo(valor)
    minimo = 2 if centavos or numero != numero.to_integral_value() else 0
    return _con_moneda(numero, cifra(abs(numero), minimo, 2), moneda)


def dinero_compacto(valor, moneda: str = MONEDA_LOCAL) -> str:
    """«$1.2 M», «$350 mil», «$900»: un decimal a lo más, para ejes y cifras de una gráfica (las exactas, con `dinero`).
    Vacío o no numérico es «$0»: un eje no lleva huecos. 999,960 es «$1 M» y no «$1,000 mil»."""
    numero = a_decimal(valor) or Decimal(0)
    for escala, unidad in ((Decimal(1_000_000), " M"), (Decimal(1_000), " mil")):
        redondeado = (abs(numero) / escala).quantize(Decimal("0.1"), ROUND_HALF_UP)
        if redondeado >= 1:
            return _con_moneda(numero, cifra(redondeado, 0, 1) + unidad, moneda)
    return _con_moneda(numero, cifra(abs(numero), 0, 0), moneda)


def porcentaje(valor, decimales: int = 2) -> str:
    """Una fracción como por ciento, con hasta `decimales` sin ceros de relleno: 0.106667 → «10.67 %»."""
    numero = a_decimal(valor)
    if numero is None:
        return _crudo(valor)
    return f"{cifra(numero * 100, 0, int(decimales))} %"


def _local(valor):
    if isinstance(valor, datetime) and timezone.is_aware(valor):
        return timezone.localtime(valor)
    return valor


def fecha_corta(valor, con_anio: bool = True) -> str:
    valor = _local(valor)
    if isinstance(valor, datetime):
        valor = valor.date()
    return fechas.fecha_corta(valor, con_anio=con_anio) if isinstance(valor, date) else ""


def fecha_hora(valor) -> str:
    valor = _local(valor)
    if isinstance(valor, datetime):
        return f"{fechas.fecha_corta(valor.date())} {valor:%H:%M}"
    return fecha_corta(valor)


PRONTO_DIAS = 7


def _cuantos(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def relativa(valor, hoy: date | None = None) -> tuple[str, str] | None:
    """(texto, urgencia) de una fecha contra hoy en la hora local: («Hoy», "hoy"), («Mañana», "pronto"),
    («En 3 días», "pronto"), («En 2 meses», "lejos"), («Hace 2 días», "vencido"), («Hace 1 año», "vencido").
    Urgencia: vencido (antes de hoy), hoy, pronto (hasta PRONTO_DIAS) o lejos. Días hasta 29, meses de 30 días
    hasta 364 y luego años de 365: es una lectura de un vistazo, la fecha exacta va aparte. None si no es fecha."""
    valor = _local(valor)
    if isinstance(valor, datetime):
        valor = valor.date()
    if not isinstance(valor, date):
        return None
    dias = (valor - (hoy or timezone.localdate())).days
    if dias == 0:
        return "Hoy", "hoy"
    if dias == 1:
        return "Mañana", "pronto"
    n = abs(dias)
    if n < 30:
        texto = _cuantos(n, "día", "días")
    elif n < 365:
        texto = _cuantos(n // 30, "mes", "meses")
    else:
        texto = _cuantos(n // 365, "año", "años")
    if dias < 0:
        return f"Hace {texto}", "vencido"
    return f"En {texto}", "pronto" if dias <= PRONTO_DIAS else "lejos"


def numero_campo(valor, minimo: int = 0) -> str:
    """El value de un <input type=number>: sin separador de miles, sin redondear y sin ceros de relleno más allá de
    `minimo`. Lo que el usuario escribió mal pasa tal cual, para que vea qué escribió."""
    numero = a_decimal(valor)
    if numero is None:
        return "" if valor is None else str(valor)
    return cifra(numero, int(minimo), None, miles=False)


class CampoNumero(forms.NumberInput):
    """<input type=number> decimal que pinta 1845999 o 12.5 en vez del 1845999.0000 de un DecimalField.
    `minimo` son los decimales que siempre lleva (2 en un precio: 12.50)."""

    def __init__(self, attrs=None, minimo: int = 0):
        super().__init__({"step": "any", "inputmode": "decimal", **(attrs or {})})
        self.minimo = minimo

    def format_value(self, value):
        return numero_campo(value, self.minimo) or None
