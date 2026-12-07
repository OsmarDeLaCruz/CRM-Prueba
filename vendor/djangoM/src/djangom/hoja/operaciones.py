"""Lo que hacen la celda y el cambio masivo, sin HTTP: lo usan las acciones (acciones.py) y, para una hoja sin
acciones (sin `modulo` o sin djangom.acciones), las vistas directo. Va dentro de una transacción del que llama: la
fila se bloquea hasta el final.

Errores: ValidationError (el valor o la columna no sirven: 400), Http404 (la fila no es suya o no existe),
`NoPuede` (no puede cambiar ese campo de esa fila: 403), `Conflicto` (alguien más lo cambió: 409) y `FallaMasiva`
(el masivo no se guardó: ninguna fila cambió).
"""

from django.core.exceptions import ValidationError

from djangom.texto import oracion

from .hoja import ErrorMasivo, _admite_of

NO_PUEDE = "No puedes cambiar este campo en esta fila."


class NoPuede(Exception):
    """El rol no alcanza para esa fila o ese campo. `datos` lleva lo que la pantalla pinta con el 403."""

    def __init__(self, mensaje: str, **datos):
        super().__init__(mensaje)
        self.datos = datos


class Conflicto(Exception):
    """La fila ya tiene otro valor que el `original` con que se pintó: no se guarda sin que la persona lo vea."""

    def __init__(self, mensaje: str, valor: str, texto: str):
        super().__init__(mensaje)
        self.valor = valor
        self.texto = texto


class FallaMasiva(ValidationError):
    """Un masivo que no se guardó: el primer mensaje es el resumen y cada fila que falló trae el suyo."""

    def __init__(self, filas: list[dict]):
        muestra = "; ".join(f"«{f['titulo']}»: {f['error']}" for f in filas[:3])
        mas = f" y {len(filas) - 3} más" if len(filas) > 3 else ""
        self.texto = f"No se cambió ninguna fila. {len(filas)} no aceptan el valor: {muestra}{mas}."
        self.filas = filas
        super().__init__([self.texto, *(f"Fila {f['pk']} «{f['titulo']}»: {f['error']}" for f in filas)])


def _columna_editable(hoja, campo: str):
    columna = hoja.columna(campo)
    if columna is None:
        raise ValidationError({"campo": "Esa columna no existe."})
    return columna


def celda(hoja, usuario, pk, campo: str, texto: str, original: str | None = None) -> dict:
    """Guarda una celda. Con `original` (el valor con que se pintó) y la fila ya con otro, `Conflicto` sin guardar:
    dos personas en la misma celda no se pisan sin saberlo."""
    columna = _columna_editable(hoja, campo)
    objeto = hoja.obtener(usuario, pk, bloquear=True)
    if not hoja.puede_editar(usuario, objeto, campo):
        raise NoPuede(NO_PUEDE)
    if original is not None and columna.crudo(objeto) != original:
        actual = columna.texto(objeto) or "vacío"
        raise Conflicto(
            f"Mientras escribías, alguien más lo cambió a «{actual}». Guarda otra vez para dejar el tuyo.",
            columna.crudo(objeto),
            columna.texto(objeto),
        )
    valor = hoja.convertir(campo, texto, usuario)
    hoja.editar(objeto, campo, valor, usuario)
    return {"id": str(objeto.pk), "campo": campo, "valor": columna.crudo(objeto), "texto": columna.texto(objeto)}


def masivo(hoja, usuario, campo: str, texto: str, ids, *, previa: bool) -> dict:
    """«Cambiar <campo> a <valor>» en las filas `ids`, todo o nada. Las ajenas no se nombran (solo se cuentan en
    `no_encontradas`); las que el usuario ve pero no puede cambiar van por nombre en `sin_permiso` y no detienen a
    las demás. Con `previa`, solo dice cuántas cambiarían, sin bloquear ni escribir."""
    columna = hoja.columna(campo)
    if columna is None or not columna.editable or not columna.masiva:
        raise ValidationError({"campo": "Esa columna no se puede cambiar en varias filas."})
    ids = list(dict.fromkeys(str(i) for i in ids))
    if not ids:
        raise ValidationError({"ids": "Elige al menos una fila."})
    if len(ids) > hoja.max_masivo:
        raise ValidationError({"ids": f"Son demasiadas filas: hasta {hoja.max_masivo} a la vez."})
    llaves = []
    for pk in ids:
        try:
            llaves.append(hoja.modelo._meta.pk.to_python(pk))
        except ValidationError:
            continue
    qs = hoja.visibles(usuario).filter(pk__in=llaves)
    objetos = list(qs if previa else qs.select_for_update(**({"of": ("self",)} if _admite_of() else {})))
    permitidos = [o for o in objetos if hoja.puede_editar(usuario, o, campo)]
    sin_permiso = [{"pk": str(o.pk), "titulo": str(o)} for o in objetos if o not in permitidos]
    resumen = {"sin_permiso": sin_permiso, "no_encontradas": len(ids) - len(objetos)}
    valor = hoja.convertir(campo, texto, usuario)
    if previa:
        return {"previa": True, "cambiarian": len(permitidos), **resumen}
    if not permitidos:
        raise NoPuede("Ninguna de las filas elegidas se puede cambiar.", **resumen)
    try:
        hoja.editar_varios(permitidos, {campo: valor}, usuario)
    except ErrorMasivo as error:
        raise FallaMasiva([{"pk": str(o.pk), "titulo": str(o), "error": m} for o, m in error.filas]) from error
    cambiadas = [{"pk": str(o.pk), "valor": columna.crudo(o), "texto": columna.texto(o)} for o in permitidos]
    return {"mensaje": _resumen(columna, cambiadas, resumen), "cambiadas": cambiadas, **resumen}


def _resumen(columna, cambiadas, resumen) -> str:
    n = len(cambiadas)
    texto = f"Se cambió «{columna.titulo}» en {n} fila{'s' if n != 1 else ''}."
    sin = resumen["sin_permiso"]
    if sin:
        nombres = ", ".join(f"«{f['titulo']}»" for f in sin[:5]) + (f" y {len(sin) - 5} más" if len(sin) > 5 else "")
        texto += " " + oracion(f"No se pudieron {len(sin)} por permisos: {nombres}")
    if resumen["no_encontradas"]:
        texto += f" {resumen['no_encontradas']} ya no están disponibles."
    return texto
