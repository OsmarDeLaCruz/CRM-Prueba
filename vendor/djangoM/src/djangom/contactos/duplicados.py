"""Posibles duplicados de un contacto que se está capturando: por RFC, teléfono, correo y nombre sin acentos.

De cimejal (`services.posibles_duplicados` y `nombre_base`): el nombre se compara sin acentos, mayúsculas, signos ni
sufijo societario, así «Grupo Ejemplo, S.A. de C.V.», «Grupo Ejemplo S. A. de C. V.» y «grupo ejemplo» son el mismo
(hallazgo E2E3 20: la forma legal escrita completa es la misma que su abreviatura); «nombre parecido» es el nombre
distintivo de uno contenido en el del otro. De Creativo (`ClienteForm.posibles_duplicados`): se buscan también entre
los archivados, solo entre los que el usuario puede ver (los ajenos no se mencionan: confirmar que existen rompería la
regla del 404), y entre personas el teléfono solo no basta (decenas de médicos compartían el del hospital): hace
falta además una palabra del nombre en común.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from django.db.models import Q
from django.db.models.functions import Lower

from djangom import permisos
from djangom.sat import es_rfc_generico, normalizar_rfc, rfc_valido
from djangom.texto import normalizar, telefono_con_pais

from .models import Contacto, PersonaDeContacto, TelefonoDeContacto, Tipo

MISMO_RFC = "mismo RFC"
MISMO_NOMBRE = "mismo nombre"
NOMBRE_PARECIDO = "nombre parecido"
MISMO_TELEFONO = "mismo teléfono"
MISMO_CORREO = "mismo correo"
LIMITE_CANDIDATOS = 50
# Filas que se traen para revisar en Python: el filtro por nombre pide UNA palabra distintiva (el nombre de la base
# puede estar dentro del escrito, «X» en «X Sucursal Centro»), así que trae de más y aquí se decide.
CANDIDATOS_MAX = 300

# Sufijos societarios ya juntos, sin acentos, puntos ni espacios («S.A. de C.V.» y «S. A. de C. V.» → «sadecv»).
_SUFIJOS_SOCIETARIOS = frozenset(
    s.replace(" ", "")
    for s in [
        "sa de cv", "sab de cv", "sapi de cv", "sas de cv", "sa", "sab", "sapi", "sas",
        "s de rl de cv", "s de rl", "s de rl mi", "s de ri", "s en c", "s en nc",
        "sc", "sc de rl", "sc de rl de cv", "sc de cv", "ac", "spr de rl", "spr de ri", "spr de rl de cv",
        "sociedad anonima de capital variable", "sociedad anonima", "sociedad civil", "asociacion civil",
    ]
)  # fmt: skip
_SUFIJOS_EQUIVALENTES = {
    "sociedadanonimadecapitalvariable": "sadecv",
    "sociedadanonima": "sa",
    "sociedadcivil": "sc",
    "asociacioncivil": "ac",
}
# Palabras que, solas, no distinguen a nadie: no bastan para sugerir un duplicado por contención. Solo las del idioma
# y las de cualquier razón social; las de un giro las sumaría el proyecto que lo necesite.
PALABRAS_GENERICAS = frozenset(
    "de del la las los el y e grupo comercializadora distribuidora industrias industria industrial servicios "
    "corporativo corporacion compania cia mexico mexicana mexicano internacional".split()
)


def _palabras(nombre: str) -> list[str]:
    """Palabras sin acentos, mayúsculas ni signos; el punto también separa («S.A.» → s a)."""
    return re.sub(r"[^\w\s]|_", " ", normalizar(nombre or "")).split()


def _partir(nombre: str) -> tuple[list[str], list[str]]:
    """(palabras del nombre, piezas del sufijo societario ya juntas y abreviadas)."""
    palabras, sufijo = _palabras(nombre), []
    recortado = True
    while recortado:
        recortado = False
        for n in range(len(palabras) - 1, 0, -1):  # el sufijo más largo primero; siempre queda una palabra
            pieza = "".join(palabras[-n:])
            if pieza in _SUFIJOS_SOCIETARIOS:
                palabras, sufijo, recortado = palabras[:-n], [_SUFIJOS_EQUIVALENTES.get(pieza, pieza), *sufijo], True
                break
    return palabras, sufijo


def nombre_base(nombre: str) -> str:
    """El nombre comparable: sin acentos, mayúsculas, signos ni sufijo societario («Ejemplo, S.A. de C.V.» → «ejemplo»).

    El sufijo se reconoce con las últimas palabras juntas, así las iniciales del nombre («Talleres J y M») no se pegan
    al sufijo y siguen separadas.
    """
    return " ".join(_partir(nombre)[0])


def _distintivas(base: str) -> list[str]:
    return [p for p in base.split() if len(p) >= 3 and p not in PALABRAS_GENERICAS]


def _distintivo(base: str) -> bool:
    """Un nombre base que puede delatar un duplicado aunque aparezca dentro de otro."""
    return len(base) >= 4 and bool(_distintivas(base))


@dataclass
class PosibleDuplicado:
    contacto: Contacto
    motivos: list[str] = field(default_factory=list)

    @property
    def texto_motivos(self) -> str:
        return " y ".join(self.motivos)


def _lista(valor) -> list[str]:
    if not valor:
        return []
    return [valor] if isinstance(valor, str) else [v for v in valor if v]


def posibles_duplicados(
    datos: Mapping, *, excluir=None, usuario=None, limite: int = LIMITE_CANDIDATOS
) -> list[PosibleDuplicado]:
    """Contactos ya registrados (activos o archivados) que podrían ser el mismo que `datos`.

    `datos` trae los campos del contacto (tipo, nombre, nombre_comercial, razon_social, rfc, telefono, correo) y,
    si se quiere, `telefonos` y `correos` de sus personas de contacto. `excluir` es el contacto que se edita. Con
    `usuario`, solo entre los que ese usuario ve (djangom.permisos.visibles). Primero los del mismo RFC, luego los de
    mismo nombre. Un RFC genérico no cuenta: lo comparte todo el público en general.
    """
    tipo = datos.get("tipo") or ""
    rfc = normalizar_rfc(datos.get("rfc"))
    rfc = rfc if rfc and rfc_valido(rfc) and not es_rfc_generico(rfc) else ""
    nombres = [datos.get(c) or "" for c in ("nombre", "nombre_comercial", "razon_social")]
    bases = {b for b in map(nombre_base, nombres) if b}
    telefonos = {t for t in map(telefono_con_pais, _lista(datos.get("telefono")) + _lista(datos.get("telefonos"))) if t}
    correos = {c.strip().lower() for c in _lista(datos.get("correo")) + _lista(datos.get("correos")) if c.strip()}

    # Banco de carga 2026-10-31: cada guardado recalculaba los nombres sin acentos fila por fila y se unía a las personas
    # (JOIN + DISTINCT). Los nombres van por su columna generada y las personas por subconsulta, sin repetir filas.
    filtro = Q()
    if rfc:
        filtro |= Q(rfc=rfc)
    de_persona = PersonaDeContacto.objects.values("contacto_id")
    if telefonos:
        filtro |= (
            Q(telefono__in=telefonos)
            | Q(pk__in=de_persona.filter(telefono__in=telefonos))
            | Q(pk__in=TelefonoDeContacto.objects.filter(numero__in=telefonos).values("contacto_id"))
        )
    if correos:
        # Lower(correo) y no iexact: Postgres compila iexact a UPPER() y no usaría el índice dm_*_correo_min.
        filtro |= Q(_dm_correo__in=correos) | Q(
            pk__in=de_persona.alias(_dm_correo=Lower("correo")).filter(_dm_correo__in=correos)
        )
    for base in bases:
        palabras = _distintivas(base) or [p for p in base.split() if len(p) >= 3]
        for palabra in palabras:
            filtro |= Q(busqueda_nombres__contains=palabra)
    if not filtro:
        return []
    consulta = Contacto.objects.all() if usuario is None else permisos.visibles(usuario, Contacto)
    if correos:
        consulta = consulta.alias(_dm_correo=Lower("correo"))
    if excluir is not None and getattr(excluir, "pk", excluir):
        consulta = consulta.exclude(pk=getattr(excluir, "pk", excluir))
    ids = list(consulta.filter(filtro).values_list("pk", flat=True)[:CANDIDATOS_MAX])
    candidatos = Contacto.objects.filter(pk__in=ids).select_related("responsable")
    de_personas: dict[int, tuple[set, set]] = {}
    for contacto_id, tel, correo in PersonaDeContacto.objects.filter(contacto_id__in=ids).values_list(
        "contacto_id", "telefono", "correo"
    ):
        tels, cors = de_personas.setdefault(contacto_id, (set(), set()))
        tels.add(tel)
        cors.add((correo or "").lower())

    for contacto_id, numero in TelefonoDeContacto.objects.filter(contacto_id__in=ids).values_list("contacto_id", "numero"):
        de_personas.setdefault(contacto_id, (set(), set()))[0].add(numero)

    distintivas = [b for b in bases if _distintivo(b)]
    palabras_propias = {p for b in bases for p in _distintivas(b)}
    encontrados = []
    for c in candidatos:
        suyas = {b for b in (nombre_base(c.nombre), nombre_base(c.nombre_comercial), nombre_base(c.razon_social)) if b}
        motivos = []
        if rfc and c.rfc == rfc:
            motivos.append(MISMO_RFC)
        if bases & suyas:
            motivos.append(MISMO_NOMBRE)
        elif any(f" {b} " in f" {s} " for b in distintivas for s in suyas) or any(
            f" {s} " in f" {b} " for b in bases for s in suyas if _distintivo(s)
        ):
            motivos.append(NOMBRE_PARECIDO)
        tels_suyos, correos_suyos = de_personas.get(c.pk, (set(), set()))
        if telefonos & ({c.telefono} | tels_suyos):
            entre_personas = tipo == Tipo.PERSONA and c.tipo == Tipo.PERSONA
            comparten_palabra = bool(palabras_propias & {p for s in suyas for p in _distintivas(s)})
            if not entre_personas or comparten_palabra:
                motivos.append(MISMO_TELEFONO)
        if correos & ({(c.correo or "").lower()} | correos_suyos):
            motivos.append(MISMO_CORREO)
        if motivos:
            encontrados.append(PosibleDuplicado(c, motivos))
    encontrados.sort(
        key=lambda d: (MISMO_RFC not in d.motivos, MISMO_NOMBRE not in d.motivos, normalizar(d.contacto.nombre))
    )
    return encontrados[:limite]
