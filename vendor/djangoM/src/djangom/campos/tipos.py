"""La validación y la conversión de cada tipo, en un solo lugar.

`convertir` lleva lo que llega (formulario, JSON de un agente, celda ya leída) al valor JSON estable que se guarda.
`a_python` hace el camino de vuelta, y `texto` da lo que lee una persona. Formularios, acciones, filtros e
importaciones pasan por aquí: nadie más sabe cómo se guarda un tipo.
"""

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.text import slugify

from djangom.auditoria.bitacora import texto_de
from djangom.fechas import fecha_corta

from .models import Tipo

TEXTO_MAX = 2000
OPCIONES_MAX = 200
# Más allá de 2^53 un entero deja de ser exacto en cualquier cliente JSON (JavaScript, jq).
ENTERO_MAX = 2**53 - 1
DECIMAL_DIGITOS = 28  # la precisión de decimal por defecto: normalize() no redondea dentro de ella
# Solo minúsculas sin escapes JSON: así un valor se busca igual dentro del arreglo de una opción múltiple en SQLite
# (guarda «ñ») y en Postgres (guarda «ñ»), ver servicios.filtrar.
VALOR_DE_OPCION = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
SI = {"true", "si", "sí", "1"}
NO = {"false", "no", "0"}


def vacio(valor) -> bool:
    """False y 0 son valores; lo vacío es lo que el campo nunca llega a guardar."""
    if isinstance(valor, str):
        return not valor.strip()
    return valor is None or (isinstance(valor, list | tuple | set | frozenset) and not valor)


def usuarios_vigentes(conservar=None):
    """Los usuarios que se pueden elegir, más el que el registro ya tiene aunque esté dado de baja."""
    modelo = get_user_model()
    consulta = modelo._base_manager.all()
    if any(f.name == "is_active" for f in modelo._meta.concrete_fields):
        return consulta.filter(Q(is_active=True) | Q(pk=conservar))
    return consulta


def _texto(campo, valor, _anterior, _vigente) -> str:
    if isinstance(valor, bool) or not isinstance(valor, str | int | float | Decimal):
        raise ValidationError("Escribe un texto.")
    limpio = str(valor).strip()
    if len(limpio) > TEXTO_MAX:
        raise ValidationError(f"Pasa de {TEXTO_MAX} caracteres.")
    return limpio


def _numero(campo, valor, _anterior, _vigente) -> int:
    error = ValidationError("Escribe un número entero.")
    if isinstance(valor, bool):
        raise error
    if isinstance(valor, float) and not (math.isfinite(valor) and valor.is_integer()):
        raise error
    if isinstance(valor, str):
        valor = valor.strip()
        if not re.fullmatch(r"[+-]?\d{1,20}", valor):
            raise error
    elif isinstance(valor, Decimal):
        if not valor.is_finite() or valor != valor.to_integral_value():
            raise error
    elif not isinstance(valor, int | float):
        raise error
    entero = int(valor)
    if abs(entero) > ENTERO_MAX:
        raise ValidationError("El número es demasiado grande.")
    return entero


def _decimal(campo, valor, _anterior, _vigente) -> str:
    error = ValidationError("Escribe un número decimal, como 1234.50.")
    if isinstance(valor, bool) or not isinstance(valor, str | int | float | Decimal):
        raise error
    try:
        numero = valor if isinstance(valor, Decimal) else Decimal(str(valor).strip())
    except InvalidOperation:
        raise error from None
    if not numero.is_finite():
        raise error
    # Revisar el exponente antes de format(): «1E+999999» armaría un texto de un millón de dígitos.
    _, digitos, exponente = numero.as_tuple()
    enteros = max(len(digitos) + exponente, 0)
    decimales = max(-exponente, 0)
    if enteros + decimales > DECIMAL_DIGITOS:
        raise ValidationError(f"Pasa de {DECIMAL_DIGITOS} dígitos.")
    if numero == 0:
        return "0"
    # Canónico para que «12.50» y «12.5» sean el mismo valor al comparar, filtrar y auditar.
    return format(numero.normalize(), "f")


def _fecha(campo, valor, _anterior, _vigente) -> str:
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, str):
        try:
            return datetime.strptime(valor.strip(), "%Y-%m-%d").date().isoformat()
        except ValueError:
            pass
    raise ValidationError("Escribe una fecha como aaaa-mm-dd.")


def _booleano(campo, valor, _anterior, _vigente) -> bool:
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, str):
        marca = valor.strip().lower()
        if marca in SI:
            return True
        if marca in NO:
            return False
    elif isinstance(valor, int) and valor in (0, 1):
        return bool(valor)
    raise ValidationError("Usa sí o no.")


def _opcion(campo, valor, anterior, vigente) -> str:
    if not isinstance(valor, str):
        raise ValidationError("Elige una de las opciones.")
    valor = valor.strip()
    if valor == anterior:  # una opción retirada se conserva mientras el registro no la cambie
        return valor
    posibles = campo.opciones_vigentes() if vigente else campo.opciones
    if valor not in {o["valor"] for o in posibles}:
        raise ValidationError(f"«{valor[:60]}» no es una opción vigente de {campo.etiqueta}.")
    return valor


def _opcion_multiple(campo, valor, anterior, vigente) -> list[str]:
    if isinstance(valor, str):
        valor = [valor]
    if not isinstance(valor, list | tuple | set | frozenset):
        raise ValidationError("Elige una o varias de las opciones.")
    previas = set(anterior) if isinstance(anterior, list) else set()
    posibles = {o["valor"] for o in (campo.opciones_vigentes() if vigente else campo.opciones)} | previas
    elegidas = set()
    for elemento in valor:
        if not isinstance(elemento, str) or elemento.strip() not in posibles:
            raise ValidationError(f"«{str(elemento)[:60]}» no es una opción vigente de {campo.etiqueta}.")
        elegidas.add(elemento.strip())
    # Orden de la definición: elegir lo mismo en otro orden no es un cambio.
    return [o["valor"] for o in campo.opciones if o["valor"] in elegidas]


def _usuario(campo, valor, anterior, vigente):
    modelo = get_user_model()
    error = ValidationError("Ese usuario no existe o no está activo.")
    if isinstance(valor, modelo):
        pk = valor.pk
    elif isinstance(valor, bool):
        raise error
    else:
        try:
            pk = modelo._meta.pk.to_python(valor)
        except (ValidationError, ValueError, TypeError):
            raise error from None
    guardado = pk if isinstance(pk, int) else str(pk)
    if not vigente or guardado == anterior:
        return guardado
    if not usuarios_vigentes().filter(pk=pk).exists():
        raise error
    return guardado


_CONVERSORES = {
    Tipo.TEXTO: _texto,
    Tipo.NUMERO: _numero,
    Tipo.DECIMAL: _decimal,
    Tipo.FECHA: _fecha,
    Tipo.BOOLEANO: _booleano,
    Tipo.OPCION: _opcion,
    Tipo.OPCION_MULTIPLE: _opcion_multiple,
    Tipo.USUARIO: _usuario,
}


def convertir(campo, valor, *, anterior=None, vigente: bool = True):
    """El valor JSON que se guarda, None si queda vacío, o ValidationError con el texto para el usuario.

    `anterior` es lo que ya tiene el registro: una opción retirada o un usuario dado de baja se conservan si no cambian.
    Con `vigente=False` (filtrar por lo guardado) tampoco se exige que la opción o el usuario sigan vigentes."""
    if vacio(valor):
        if campo.requerido and vigente:
            raise ValidationError("Este campo es obligatorio.")
        return None
    return _CONVERSORES[campo.tipo](campo, valor, anterior, vigente)


def a_python(campo, guardado):
    """El valor de Python de lo guardado. Algo que no se entiende (`extra` editado a mano) se devuelve tal cual: una
    lectura no debe tumbar la ficha del registro."""
    if guardado is None:
        return None
    try:
        if campo.tipo == Tipo.DECIMAL:
            return Decimal(str(guardado))
        if campo.tipo == Tipo.FECHA:
            return date.fromisoformat(guardado)
    except (InvalidOperation, TypeError, ValueError):
        return guardado
    return guardado


def nombres_de_usuarios():
    """Un lector pk → nombre con caché: exportar 30 mil filas con el mismo responsable hace una consulta, no 30 mil."""
    cache: dict = {}

    def nombre(pk) -> str:
        if pk not in cache:
            usuario = get_user_model()._base_manager.filter(pk=pk).first()
            cache[pk] = texto_de(usuario) if usuario is not None else str(pk)
        return cache[pk]

    return nombre


def texto(campo, guardado, nombre_de=None) -> str:
    """Lo que lee una persona: la etiqueta de la opción (aunque esté retirada), «Sí», la fecha en español."""
    if guardado is None:
        return ""
    if campo.tipo == Tipo.BOOLEANO:
        return "Sí" if guardado else "No"
    if campo.tipo == Tipo.FECHA:
        python = a_python(campo, guardado)
        return fecha_corta(python) if isinstance(python, date) else str(guardado)
    if campo.con_opciones:
        etiquetas = {o["valor"]: o["etiqueta"] for o in campo.opciones}
        lista = guardado if isinstance(guardado, list) else [guardado]
        return ", ".join(etiquetas.get(v, str(v)) for v in lista)
    if campo.tipo == Tipo.USUARIO:
        return (nombre_de or nombres_de_usuarios())(guardado)
    return str(guardado)


def _valor_de_etiqueta(etiqueta: str) -> str:
    return slugify(etiqueta).replace("-", "_")


def normalizar_opciones(crudas, previas=()) -> list[dict]:
    """Las opciones de una definición. Cada una llega como texto (su etiqueta) o como {valor?, etiqueta?, activa?}; el
    `valor` sale de la etiqueta si no viene. Lo que estaba en `previas` y ya no viene queda retirado, no se pierde:
    los registros que lo usan siguen mostrando su etiqueta."""
    if not isinstance(crudas, list | tuple):
        raise ValidationError({"opciones": "Las opciones van en una lista."})
    if len(crudas) > OPCIONES_MAX:
        raise ValidationError({"opciones": f"Pasa de {OPCIONES_MAX} opciones."})
    por_valor = {o["valor"]: o for o in previas}
    por_etiqueta = {o["etiqueta"]: o["valor"] for o in previas}
    resultado: dict[str, dict] = {}
    for cruda in crudas:
        datos = {"etiqueta": cruda} if isinstance(cruda, str) else cruda
        if not isinstance(datos, dict) or set(datos) - {"valor", "etiqueta", "activa"}:
            raise ValidationError({"opciones": "Cada opción es un texto o lleva valor, etiqueta y activa."})
        valor = str(datos.get("valor") or "").strip()
        etiqueta = str(datos.get("etiqueta") or "").strip()
        if not valor:
            valor = por_etiqueta.get(etiqueta) or _valor_de_etiqueta(etiqueta)
        etiqueta = etiqueta or por_valor.get(valor, {}).get("etiqueta") or valor
        if not VALOR_DE_OPCION.match(valor):
            raise ValidationError({"opciones": f"«{valor or etiqueta}»: el valor usa minúsculas, números, - y _."})
        if valor in resultado:
            raise ValidationError({"opciones": f"La opción «{valor}» viene dos veces."})
        resultado[valor] = {"valor": valor, "etiqueta": etiqueta, "activa": bool(datos.get("activa", True))}
    for previa in previas:
        resultado.setdefault(previa["valor"], {**previa, "activa": False})
    return list(resultado.values())
