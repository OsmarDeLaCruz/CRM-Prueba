"""Validación de RFC, código postal y claves del SAT, y filtros de régimen y uso del CFDI.

Los validadores devuelven el valor normalizado o lanzan `ValidationError` con un mensaje para el usuario: sirven en
`validators=[...]` de un campo de formulario o de modelo y en un servicio que no debe guardar basura.

RFC: se valida la forma que pide el SAT en `t_RFC` (tdCFDI.xsd): 3 letras (moral) o 4 (física), fecha AAMMDD y
homoclave de 3 caracteres cuyo último es dígito o «A». Además, que la fecha exista. NO se verifica el dígito
verificador: hay RFC emitidos por el SAT que no cuadran con el algoritmo publicado, y rechazar un RFC real es peor que
aceptar uno con un error de dedo. Tampoco se consulta si el RFC está dado de alta: eso solo lo sabe el SAT (o el PAC
al timbrar).
"""

import re
from datetime import date

from django.core.exceptions import ValidationError

from .catalogos import (
    REGIMENES_PERSONA_FISICA,
    REGIMENES_PERSONA_MORAL,
    USO_REGIMENES_RECEPTOR,
    USOS_PERSONA_FISICA,
    USOS_PERSONA_MORAL,
    RegimenFiscal,
    UsoCFDI,
)

PERSONA_FISICA = "fisica"
PERSONA_MORAL = "moral"

# RFC genéricos del Anexo 20: público en general (nacional) y residente en el extranjero.
RFC_GENERICO_NACIONAL = "XAXX010101000"
RFC_GENERICO_EXTRANJERO = "XEXX010101000"

_RFC = re.compile(r"([A-Z&Ñ]{3,4})(\d{2})(\d{2})(\d{2})[A-Z0-9]{2}[0-9A]")
_SEPARADORES = re.compile(r"[\s\-_.]+")
_CP = re.compile(r"\d{5}")
_CLAVE_UNIDAD = re.compile(r"[A-Za-z0-9]{2,3}")
_CLAVE_PROD_SERV = re.compile(r"\d{8}")

ERROR_RFC_VACIO = "Escribe el RFC."
ERROR_RFC_LARGO = "El RFC lleva 12 caracteres (persona moral) o 13 (persona física); este tiene {largo}."
ERROR_RFC_FORMATO = (
    "El RFC no tiene la forma del SAT: 3 letras (moral) o 4 (física), la fecha AAMMDD y 3 caracteres de homoclave."
)
ERROR_RFC_FECHA = "La fecha dentro del RFC ({fecha}) no existe; revisa los 6 dígitos AAMMDD."
ERROR_CP = "El código postal lleva 5 dígitos."
ERROR_CLAVE_UNIDAD = "La clave de unidad del SAT lleva 2 o 3 letras o números (p. ej. H87 para pieza)."
ERROR_CLAVE_PROD_SERV = "La clave de producto o servicio del SAT lleva 8 dígitos (p. ej. 01010101)."


def normalizar_rfc(rfc) -> str:
    """En mayúsculas y sin espacios, guiones ni puntos: «abc-010101 ab1» queda «ABC010101AB1»."""
    return _SEPARADORES.sub("", str(rfc or "")).upper()


def _fecha_existe(aa: str, mm: str, dd: str) -> bool:
    # El RFC no dice el siglo: la fecha vale si existe en 19AA o en 20AA (solo cambia el 29 de febrero de 1900/2000).
    for siglo in (1900, 2000):
        try:
            date(siglo + int(aa), int(mm), int(dd))
        except ValueError:
            continue
        return True
    return False


def validar_rfc(rfc) -> str:
    """El RFC normalizado, o ValidationError con el motivo. Acepta los genéricos XAXX010101000 y XEXX010101000."""
    valor = normalizar_rfc(rfc)
    if not valor:
        raise ValidationError(ERROR_RFC_VACIO, code="rfc_vacio")
    if len(valor) not in (12, 13):
        raise ValidationError(ERROR_RFC_LARGO.format(largo=len(valor)), code="rfc_largo")
    partes = _RFC.fullmatch(valor)
    if not partes:
        raise ValidationError(ERROR_RFC_FORMATO, code="rfc_formato")
    _, aa, mm, dd = partes.groups()
    if not _fecha_existe(aa, mm, dd):
        raise ValidationError(ERROR_RFC_FECHA.format(fecha=aa + mm + dd), code="rfc_fecha")
    return valor


def rfc_valido(rfc) -> bool:
    """Si `validar_rfc` lo acepta."""
    try:
        validar_rfc(rfc)
    except ValidationError:
        return False
    return True


def es_rfc_generico(rfc) -> bool:
    """Si es el RFC genérico nacional (público en general) o el de residente en el extranjero."""
    return normalizar_rfc(rfc) in (RFC_GENERICO_NACIONAL, RFC_GENERICO_EXTRANJERO)


def tipo_persona(rfc) -> str:
    """PERSONA_MORAL (12 caracteres) o PERSONA_FISICA (13). ValidationError si el RFC no es válido.

    Los genéricos tienen 13 caracteres y dan PERSONA_FISICA, como los trata el SAT (régimen 616 y uso S01 para el
    público en general); `es_rfc_generico` los distingue.
    """
    return PERSONA_MORAL if len(validar_rfc(rfc)) == 12 else PERSONA_FISICA


def _comprobar_tipo(tipo: str) -> None:
    if tipo not in (PERSONA_FISICA, PERSONA_MORAL):
        raise ValueError(f"Tipo de persona desconocido: {tipo!r} (usa PERSONA_FISICA o PERSONA_MORAL).")


def regimenes_para(tipo: str) -> list[RegimenFiscal]:
    """Regímenes fiscales que aplican a ese tipo de persona, en el orden del catálogo (626 RESICO está en los dos)."""
    _comprobar_tipo(tipo)
    permitidos = REGIMENES_PERSONA_FISICA if tipo == PERSONA_FISICA else REGIMENES_PERSONA_MORAL
    return [r for r in RegimenFiscal if r.value in permitidos]


def usos_para(regimen, tipo: str | None = None) -> list[UsoCFDI]:
    """Usos de CFDI que admite un receptor con ese régimen fiscal, en el orden del catálogo.

    Con `tipo` (PERSONA_FISICA o PERSONA_MORAL) se quitan además los que no aplican a ese tipo de persona: p. ej. las
    deducciones personales D01–D10 solo aplican a personas físicas.
    """
    regimen = str(regimen)
    if regimen not in RegimenFiscal.values:
        raise ValueError(f"Régimen fiscal desconocido: {regimen!r}.")
    usos = [u for u in UsoCFDI if regimen in USO_REGIMENES_RECEPTOR[u.value]]
    if tipo is not None:
        _comprobar_tipo(tipo)
        por_tipo = USOS_PERSONA_FISICA if tipo == PERSONA_FISICA else USOS_PERSONA_MORAL
        usos = [u for u in usos if u.value in por_tipo]
    return usos


def validar_cp(cp) -> str:
    """El código postal sin espacios, o ValidationError si no son 5 dígitos.

    Solo la forma: no se comprueba contra c_CodigoPostal (~95 mil claves), que el PAC revisa al timbrar.
    """
    valor = str(cp or "").strip()
    if not _CP.fullmatch(valor):
        raise ValidationError(ERROR_CP, code="cp")
    return valor


def validar_clave_unidad(clave) -> str:
    """La clave de unidad sin espacios, o ValidationError si no tiene la forma de c_ClaveUnidad (2 o 3 caracteres).

    No se cambia a mayúsculas: el catálogo distingue mayúsculas y minúsculas (hay claves como «Ohm» o «X1w»).
    Solo la forma: el catálogo completo tiene ~2,400 claves y aquí solo vive el subconjunto `ClaveUnidad`.
    """
    valor = str(clave or "").strip()
    if not _CLAVE_UNIDAD.fullmatch(valor):
        raise ValidationError(ERROR_CLAVE_UNIDAD, code="clave_unidad")
    return valor


def validar_clave_prod_serv(clave) -> str:
    """La clave de producto o servicio sin espacios, o ValidationError si no son 8 dígitos.

    Solo la forma: para comprobar que exista, el proyecto carga c_ClaveProdServ a su tabla con
    `djangom.sat.fuente.claves_prod_serv`. Si no hay clave que aplique, se usa CLAVE_PROD_SERV_GENERICA (01010101).
    """
    valor = str(clave or "").strip()
    if not _CLAVE_PROD_SERV.fullmatch(valor):
        raise ValidationError(ERROR_CLAVE_PROD_SERV, code="clave_prod_serv")
    return valor
