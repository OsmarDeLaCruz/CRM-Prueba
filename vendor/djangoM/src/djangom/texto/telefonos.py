"""Teléfonos: México por defecto y, si el proyecto no lo prohíbe, números de otro país en E.164.

México: lo que se escriba («+52 1 (378) 555-0100», «044 33 1234 5678», «5213312345678» de WhatsApp) se reduce a los
10 dígitos nacionales (`telefono_nacional`), y se guarda como 52 + 10 dígitos. Otro país: un número con «+» o «00»,
o con más de 10 dígitos que no empieza con 52, se guarda en dígitos E.164 sin el «+» (8 a 15, con su código de país).
Con DJANGOM["TELEFONO_SOLO_MEXICO"] = True, solo valen los de México.

De Creativo (crm/texto.py: nacional, válido, wa.me, tel:, parece teléfono), gardenia (crm/services.py: el 52 sin el
1 de WhatsApp como forma guardada, los de otro país de 8 a 15 dígitos y el legible) y cimejal (crm/filtros.py: los
dígitos que busca una consulta).
"""

from urllib.parse import quote

from django.core.exceptions import ValidationError

from djangom.conf import ajuste

from .normal import solo_digitos

# Las únicas ladas de 2 dígitos del plan de numeración: Ciudad de México (55 y 56), Guadalajara (33), Monterrey (81).
LADAS_DE_DOS = ("33", "55", "56", "81")

ERROR_TELEFONO = "Revisa el teléfono: escribe los 10 dígitos, con la lada."
ERROR_TELEFONO_PAIS = "Revisa el teléfono: escribe los 10 dígitos con la lada, o el de otro país con + y su código."


def telefono_nacional(texto: str) -> str:
    """Los 10 dígitos de un teléfono de México: «+52 1 (378) 555-0100» → «3785550100».

    Quita lo que se le ponía delante y no es parte del número: el 00 de marcar al extranjero, la lada de país 52 con el
    1 que llevaban los celulares, el 01 de larga distancia y el 044/045 de los celulares de antes. Solo cuando lo que
    sobra deja justo los 10 dígitos (o más, en el caso del 52): un número de 10 que empieza con 52 o con 01 se queda
    entero. Si no da 10 dígitos, devuelve los que haya (telefono_de_mexico dice si sirve).
    """
    digitos = solo_digitos(texto)
    if len(digitos) > 12 and digitos.startswith("00"):
        digitos = digitos[2:]
    if len(digitos) > 10 and digitos.startswith("52"):
        digitos = digitos[2:]
        if len(digitos) == 11 and digitos.startswith("1"):
            digitos = digitos[1:]
    elif len(digitos) == 12 and digitos.startswith("01"):
        digitos = digitos[2:]
    elif len(digitos) == 13 and digitos[:3] in ("044", "045"):
        digitos = digitos[3:]
    return digitos


def telefono_de_mexico(texto: str) -> bool:
    """Si da un número de México marcable: 10 dígitos nacionales que no empiezan con 0 ni con 1 (ninguna lada empieza
    así). Con menos, con más o con otra lada de país, wa.me lo leería como un número de otro país: «5550100» abría el
    chat de un número de Estados Unidos (lada 1).

    Con «+» o «00» delante, lo que sigue es E.164 y el código de país manda: si no es 52, es de otro país aunque queden
    10 dígitos con cara de lada mexicana («+33 1234 5678» es de Francia)."""
    if _con_codigo_de_pais(texto) and not _sin_prefijo_internacional(texto).startswith("52"):
        return False
    digitos = telefono_nacional(texto)
    return len(digitos) == 10 and digitos[0] not in "01"


def _con_codigo_de_pais(texto: str) -> bool:
    """Si lo escrito trae «+» o «00» delante: lo que sigue empieza con el código de país."""
    return (texto or "").strip().startswith("+") or solo_digitos(texto).startswith("00")


def _sin_prefijo_internacional(texto: str) -> str:
    """Los dígitos sin el «00» de marcar al extranjero (el «+» ya no está entre los dígitos)."""
    digitos = solo_digitos(texto)
    return digitos[2:] if digitos.startswith("00") and not (texto or "").strip().startswith("+") else digitos


def _de_otro_pais(texto: str) -> str:
    """Los dígitos E.164 (sin «+») de un número de otro país, o vacío si no se reconoce como tal.

    Se reconoce si trae «+» o «00» delante, o si tiene más de 10 dígitos y no empieza con 52; y vale si queda de 8 a 15
    dígitos, sin 0 al inicio y con un código de país que no es el 52. «5550100» no es de otro país: le falta la lada.
    """
    digitos = _sin_prefijo_internacional(texto)
    if not _con_codigo_de_pais(texto) and (len(digitos) <= 10 or digitos.startswith("52")):
        return ""
    if digitos.startswith(("0", "52")) or not 8 <= len(digitos) <= 15:
        return ""
    return digitos


def telefono_con_pais(texto: str) -> str:
    """La forma para guardar y comparar: dígitos con código de país, sin «+», o vacío si el número no es válido.

    México: 52 + 10 dígitos («523312345678»); WhatsApp manda los celulares como 521… y, sin el 1, el mismo número no
    queda dos veces (gardenia). Otro país: sus dígitos E.164 («12125550100»), salvo con TELEFONO_SOLO_MEXICO.
    """
    if telefono_de_mexico(texto):
        return f"52{telefono_nacional(texto)}"
    if ajuste("TELEFONO_SOLO_MEXICO", False):
        return ""
    return _de_otro_pais(texto)


def telefono_valido(texto: str) -> bool:
    """Si se puede guardar y enlazar: de México o, si el proyecto lo permite, de otro país."""
    return bool(telefono_con_pais(texto))


def validar_telefono(texto: str) -> str:
    """telefono_con_pais o ValidationError: para un formulario o un servicio que no debe guardar basura."""
    digitos = telefono_con_pais(texto)
    if not digitos:
        error = ERROR_TELEFONO if ajuste("TELEFONO_SOLO_MEXICO", False) else ERROR_TELEFONO_PAIS
        raise ValidationError(error, code="telefono")
    return digitos


def telefono_legible(texto: str) -> str:
    """«+52 33 1234 5678» o «+52 378 555 0100», según la lada sea de 2 o de 3 dígitos; otro país, «+12125550100».

    De otro país no se agrupa: cada uno agrupa a su modo y uno inventado se leería mal. Si el número no es válido,
    devuelve lo escrito sin espacios de sobra: se ve tal cual para corregirlo.
    """
    digitos = telefono_con_pais(texto)
    if not digitos:
        return " ".join((texto or "").split())
    if not telefono_de_mexico(texto):
        return f"+{digitos}"
    d = digitos[2:]
    if d[:2] in LADAS_DE_DOS:
        return f"+52 {d[:2]} {d[2:6]} {d[6:]}"
    return f"+52 {d[:3]} {d[3:6]} {d[6:]}"


def whatsapp_de(texto: str, mensaje: str = "") -> str:
    """El enlace de WhatsApp del número (con su código de país), o vacío si el número no es válido.

    Con `mensaje`, el enlace lo trae ya escrito (wa.me/…?text=) y se puede cambiar antes de enviarlo. Todo va
    codificado: los espacios como %20 (con «+» la app enseña el signo), y «&», «#», «?» o un salto de línea no cortan
    el mensaje. Sin mensaje, el enlace sin texto.
    """
    digitos = telefono_con_pais(texto)
    if not digitos:
        return ""
    mensaje = (mensaje or "").strip()
    base = f"https://wa.me/{digitos}"
    return f"{base}?text={quote(mensaje, safe='')}" if mensaje else base


def llamada_de(texto: str) -> str:
    """El enlace para llamar (tel:+ y los dígitos con código de país), o vacío si el número no es válido."""
    digitos = telefono_con_pais(texto)
    return f"tel:+{digitos}" if digitos else ""


def digitos_de_telefono(consulta: str) -> str:
    """Los dígitos a buscar si una búsqueda es un teléfono; si no, "".

    Es teléfono con al menos 7 dígitos y casi nada más: «+52 378 555 0100», «(378) 555-0100», «555 0100». Una clave
    como «ABC-0246» trae 4 dígitos y se sigue buscando por palabras. De un número completo salen sus 10 dígitos
    nacionales, para que «+52 1 378…» encuentre el «378…» guardado sin lada de país.
    """
    compacto = "".join((consulta or "").split())
    digitos = solo_digitos(compacto)
    if len(digitos) >= 7 and len(digitos) >= 0.7 * len(compacto):
        return telefono_nacional(digitos)[-10:]
    return ""


def parece_telefono(consulta: str) -> bool:
    """Una búsqueda que es un teléfono (digitos_de_telefono la toma como tal)."""
    return bool(digitos_de_telefono(consulta))
