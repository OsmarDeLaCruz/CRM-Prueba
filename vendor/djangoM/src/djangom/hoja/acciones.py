"""Acciones de cada hoja declarada con `modulo`: lo que una persona hace en la hoja, para que un agente lo haga igual
(docs/plataforma.md, «Contratos → acciones»).

Por hoja (clave: `Hoja.accion` o el nombre de la clase sin «Hoja», HojaCuentas → «cuentas»):

- hoja.<clave>.filas (lee, «ver»): los filtros, la búsqueda, el orden y el periodo de la pantalla (mes específico,
  trimestre, año, rango o atajo), paginado.
- hoja.<clave>.opciones (lee, «ver»): lo que ofrece el editor de una columna FK; su `valor` es lo que se manda.
- hoja.<clave>.editar_celda (escribe, «editar»): con `original` responde el mismo conflicto que la pantalla (409).
- hoja.<clave>.previa_varios (lee, «editar») y hoja.<clave>.editar_varios (escribe, «editar»): el cambio masivo,
  todo o nada.

El Excel no es acción: es un archivo de lo mismo que da `filas`. Una hoja sin `modulo` no tiene acciones (no hay
permiso que declarar) y sus vistas escriben directo por operaciones.py. Las hojas que el proyecto declara en
`hojas.py` de una app se cargan al arrancar; las de otro archivo, cuando ese archivo se importa (las URL).
"""

from django.core.exceptions import ValidationError
from django.utils.module_loading import autodiscover_modules
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PeriodoIn, SinPermiso, accion
from djangom.periodo.entrada import periodo_a_json

from . import operaciones
from .hoja import DECLARADAS

TOPE = 200
MAX_OPCIONES = 20
# Funciones de operaciones.py: las cubren las acciones de cada hoja declarada (una por hoja, no una por función), y la
# vista solo las llama directo para una hoja sin acciones.
SIN_ACCION = {
    "celda": "la cubre hoja.<clave>.editar_celda de cada hoja con `modulo`",
    "masivo": "la cubren hoja.<clave>.previa_varios y hoja.<clave>.editar_varios de cada hoja con `modulo`",
}


class FilasIn(PeriodoIn):
    q: str = Field("", max_length=200, description="Búsqueda, como la caja de la hoja.")
    filtros: dict[str, str] = Field(default_factory=dict, description="{campo del filtro: valor}, como los selects.")
    orden: str = Field("", max_length=80, description="Una columna ordenable; «-campo» para descendente.")
    pagina: int = Field(1, ge=1)
    limite: int = Field(50, ge=1, le=TOPE)


class OpcionesIn(Entrada):
    campo: str = Field(min_length=1, max_length=80)
    q: str = Field("", max_length=100)


class CeldaIn(Entrada):
    id: str = Field(min_length=1, max_length=64)
    campo: str = Field(min_length=1, max_length=80)
    valor: str = Field("", max_length=10000, description="Lo que se teclea en la celda; vacío la deja vacía.")
    original: str | None = Field(
        None, description="El `valor` que tenía al leerla (filas): si ya cambió, no se guarda y se avisa."
    )


class VariosIn(Entrada):
    campo: str = Field(min_length=1, max_length=80)
    valor: str = Field("", max_length=10000)
    ids: list[str] = Field(max_length=5000, description="Las filas; las que no ves solo se cuentan.")


def _columnas(hoja, usuario) -> list[dict]:
    escribe = hoja.puede_escribir(usuario)
    filas = []
    for c in hoja.lista_columnas:
        datos = {"campo": c.campo, "titulo": c.titulo, "editor": c.editor, "editable": escribe and c.editable,
                 "masiva": escribe and c.editable and c.masiva}  # fmt: skip
        if c.editor in ("opcion", "si_no"):
            datos["opciones"] = c.opciones()
        filas.append(datos)
    return filas


def _filas(cls, usuario, datos: FilasIn) -> dict:
    hoja = cls()
    _, filtros = hoja.preparadas()
    validos = {f.campo for f in filtros}
    sobran = sorted(set(datos.filtros) - validos)
    if sobran:
        raise ValidationError({"filtros": f"Filtros desconocidos: {', '.join(sobran)}."})
    parametros = {**datos.filtros, "q": datos.q, "orden": datos.orden, **datos.parametros()}
    if datos.parametros() and not hoja.periodo:
        raise ValidationError({"periodo": "Esta hoja no filtra por periodo."})
    qs, estado = hoja.filtrar(usuario, parametros)
    total = qs.count()
    inicio = (datos.pagina - 1) * datos.limite
    escribe = hoja.puede_escribir(usuario)
    filas = []
    for objeto in qs[inicio : inicio + datos.limite]:
        filas.append({
            "id": str(objeto.pk),
            "titulo": str(objeto),
            "celdas": {c.campo: {"valor": c.crudo(objeto), "texto": c.texto(objeto)} for c in hoja.lista_columnas},
            "editables": [c.campo for c in hoja.lista_columnas
                          if escribe and c.editable and hoja.puede_editar(usuario, objeto, c.campo)],
        })  # fmt: skip
    return {
        "titulo": hoja.titulo,
        "columnas": _columnas(hoja, usuario),
        "filas": filas,
        "total": total,
        "pagina": datos.pagina,
        "paginas": max(1, -(-total // datos.limite)),
        "periodo": periodo_a_json(estado.periodo),
        "avisos": estado.avisos,
    }


def _opciones(cls, usuario, datos: OpcionesIn) -> dict:
    from djangom.texto import buscar, con_campos_busqueda

    hoja = cls()
    columna = hoja.columna(datos.campo)
    if columna is None or columna.editor != "fk" or not columna.editable:
        raise ValidationError({"campo": "Esa columna no tiene opciones."})
    qs = hoja.opciones_fk(datos.campo, usuario)
    if datos.q and columna.buscar_en:
        qs = buscar(qs, datos.q, con_campos_busqueda(qs.model, columna.buscar_en))
    return {"opciones": [{"valor": str(o.pk), "texto": str(o)} for o in qs[:MAX_OPCIONES]],
            "vacio": columna.acepta_vacio}  # fmt: skip


def _sin_permiso(funcion):
    """Lo que la pantalla responde con 403 es, para el ejecutor, SinPermiso."""
    try:
        return funcion()
    except operaciones.NoPuede as error:
        raise SinPermiso(str(error)) from error


def _celda(cls, usuario, datos: CeldaIn) -> dict:
    return _sin_permiso(lambda: operaciones.celda(cls(), usuario, datos.id, datos.campo, datos.valor, datos.original))


def _varios(previa: bool):
    def correr(cls, usuario, datos: VariosIn) -> dict:
        return _sin_permiso(
            lambda: operaciones.masivo(cls(), usuario, datos.campo, datos.valor, datos.ids, previa=previa)
        )

    return correr


VERBOS = {
    # verbo: (función, efecto, nivel, entrada, evento, descripción)
    "filas": (_filas, Efecto.LEE, "ver", FilasIn, "",
              "Las filas de la hoja con los filtros, la búsqueda, el orden y el periodo de la pantalla. Cada celda "
              "trae `valor` (lo que va en `original` al editar) y `texto`; `editables` dice qué puedes cambiar."),
    "opciones": (_opciones, Efecto.LEE, "ver", OpcionesIn, "",
                 "Las opciones de una columna que apunta a otro registro: su `valor` es lo que se manda al editar."),
    "editar_celda": (_celda, Efecto.ESCRIBE, "editar", CeldaIn, "hoja.editada",
                     "Cambia una celda. Con `original` y la fila ya cambiada por alguien más, no guarda y avisa."),
    "previa_varios": (_varios(True), Efecto.LEE, "editar", VariosIn, "",
                      "Cuántas filas cambiaría el masivo, cuáles no puedes cambiar y cuántas ya no están."),
    "editar_varios": (_varios(False), Efecto.ESCRIBE, "editar", VariosIn, "hoja.editada_varias",
                      "El mismo valor en varias filas, todo o nada: si una no lo acepta, ninguna cambia."),
}  # fmt: skip


def _registrar(cls, clave: str) -> bool:
    if not cls.modulo or cls.modelo is None:
        return False
    for verbo, (funcion, efecto, nivel, entrada, evento, descripcion) in VERBOS.items():

        def correr(usuario, datos, _funcion=funcion, _clave=clave):
            return _funcion(DECLARADAS.clase(_clave), usuario, datos)

        # La acción es de quien declaró la clase: la instantánea del catálogo solo toma lo de djangom.*, y las clases de
        # un proyecto (o de las pruebas) aparecen según qué se haya importado.
        correr.__module__ = cls.__module__

        correr.__doc__ = descripcion
        accion(f"hoja.{clave}.{verbo}", permiso=f"{cls.modulo}.{nivel}", efecto=efecto, entrada=entrada,
               evento=evento, errores=(operaciones.Conflicto,))(correr)  # fmt: skip
    return True


DECLARADAS.al_cargar(_registrar)
autodiscover_modules("hojas")
