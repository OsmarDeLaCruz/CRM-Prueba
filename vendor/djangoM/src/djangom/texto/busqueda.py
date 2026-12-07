"""Búsqueda sin acentos ni mayúsculas en el ORM, igual en SQLite y en Postgres (de cimejal, crm/filtros.py).

    from djangom.texto import buscar
    buscar(Cliente.objects.all(), "jose perez", ["nombre", "apellidos", "notas"], campos_telefono=["telefono"])

Cada palabra de la búsqueda debe aparecer en alguno de los campos; una búsqueda que es un teléfono se compara por
dígitos contra `campos_telefono`.

Con volumen, el modelo guarda el texto ya normalizado en un `CampoBusqueda` (columna generada que la base mantiene
sola, también en bulk_create) y su migración agrega `IndiceTrigrama` (GIN de pg_trgm en Postgres):

    class Cliente(models.Model):
        busqueda = CampoBusqueda("nombre", "apellidos", "rfc")
    buscar(Cliente.objects.all(), q, ["busqueda", "contactos__busqueda"])

Sin eso, cada fila calcula el texto sin acentos en cada búsqueda (53 REPLACE en SQLite) y la tabla se recorre entera:
con 20 mil contactos el autocompletar tardaba 1.8 s por tecla en Postgres con un núcleo.
"""

import logging

from django.db import DatabaseError, migrations, models, transaction
from django.db.models import CharField, F, Func, Q, QuerySet, Value
from django.db.models.functions import Concat, Replace

from .normal import normalizar
from .telefonos import digitos_de_telefono

log = logging.getLogger(__name__)

MAX_PALABRAS = 6  # palabras que se comparan: cada una es un LIKE más en el SQL
MAX_CARACTERES = 120  # lo que se toma de la búsqueda escrita


def _tabla_sin_acentos() -> tuple[str, str]:
    """Letras de Latin-1 con acento, tilde o diéresis (mayúsculas y minúsculas) y la letra base que les
    deja normalizar: «É» → «e», «ñ» → «n»."""
    con, sin = [], []
    for codigo in range(0xC0, 0x100):
        letra = chr(codigo)
        base = normalizar(letra)
        if len(base) == 1 and base.isascii() and base.isalpha():
            con.append(letra)
            sin.append(base)
    return "".join(con), "".join(sin)


_CON_ACENTO, _SIN_ACENTO = _tabla_sin_acentos()


class SinAcentos(Func):
    """El texto en minúsculas y sin acentos, en la base: lo que normalizar hace en Python.

    Cubre las letras de Latin-1 (español, portugués, francés, alemán). Postgres: una sola
    TRANSLATE(LOWER(x), …). SQLite no tiene TRANSLATE y su LOWER solo cambia ASCII: un REPLACE por
    letra, mayúsculas incluidas. Las letras son constantes de este módulo y van escritas en el SQL.
    """

    arity = 1
    output_field = CharField()

    def as_sql(self, compiler, connection, **extra_context):
        sql, params = compiler.compile(self.source_expressions[0])
        return f"TRANSLATE(LOWER({sql}), '{_CON_ACENTO}', '{_SIN_ACENTO}')", params

    def as_sqlite(self, compiler, connection, **extra_context):
        sql, params = compiler.compile(self.source_expressions[0])
        sql = f"LOWER({sql})"
        for con, sin in zip(_CON_ACENTO, _SIN_ACENTO, strict=True):
            sql = f"REPLACE({sql}, '{con}', '{sin}')"
        return sql, params


def solo_digitos_sql(campo: str):
    """El campo sin espacios, guiones, paréntesis, puntos ni «+»: los dígitos de un teléfono, seguidos."""
    expresion = F(campo)
    for signo in (" ", "-", "(", ")", ".", "+"):
        expresion = Replace(expresion, Value(signo), Value(""))
    return expresion


def palabras_de(consulta: str, maximo: int = MAX_PALABRAS) -> tuple[str, ...]:
    """Las palabras de una búsqueda, normalizadas y sin repetir, hasta `maximo`: «José JOSE pérez» → (jose, perez)."""
    # Sin NUL: Postgres no lo admite en un parámetro y `?q=a%00b` terminaba en 500 (SQLite sí lo acepta).
    consulta = (consulta or "").replace("\x00", "")
    return tuple(dict.fromkeys(normalizar(consulta[:MAX_CARACTERES]).split()))[:maximo]


def todas_en(alias: str, palabras) -> Q:
    """Cada palabra aparece en la anotación `alias` (texto ya sin acentos)."""
    condicion = Q()
    for palabra in palabras:
        condicion &= Q(**{f"{alias}__contains": palabra})
    return condicion


def texto_sin_acentos(*campos: str):
    """Los campos unidos con un espacio y pasados por SinAcentos: la anotación sobre la que se busca."""
    if not campos:
        raise ValueError("Hace falta al menos un campo donde buscar.")
    if len(campos) == 1:
        return SinAcentos(campos[0])
    partes = []
    for campo in campos:
        partes += [campo, Value(" ")]
    return SinAcentos(Concat(*partes[:-1], output_field=CharField()))


def buscar(qs: QuerySet, consulta: str, campos, campos_telefono=(), maximo: int = MAX_PALABRAS) -> QuerySet:
    """Las filas donde aparecen todas las palabras de `consulta` (sin acentos ni mayúsculas) en alguno de `campos`.

    Una palabra puede caer en un campo y otra en otro: «ana ruiz» encuentra nombre «Ana» con apellido «Ruiz». Si la
    consulta es un teléfono y hay `campos_telefono`, se compara por dígitos («33 1234 5678» encuentra «(33) 1234-5678»).
    Una consulta vacía devuelve el queryset tal cual. Los comodines de LIKE («%», «_») se buscan como texto.
    """
    consulta = (consulta or "").replace("\x00", "").strip()  # sin NUL, como en palabras_de
    if not consulta:
        return qs
    telefono = digitos_de_telefono(consulta) if campos_telefono else ""
    if telefono:
        alguno = Q()
        for i, campo in enumerate(campos_telefono):
            if _recorrer(qs.model, campo)[1]:
                hijos = qs.model._default_manager.alias(_djangom_tel=solo_digitos_sql(campo))
                alguno |= Q(pk__in=hijos.filter(_djangom_tel__contains=telefono).values("pk"))
                continue
            qs = qs.alias(**{f"_djangom_tel{i}": solo_digitos_sql(campo)})
            alguno |= Q(**{f"_djangom_tel{i}__contains": telefono})
        return qs.filter(alguno)
    palabras = palabras_de(consulta, maximo)
    if not palabras:
        return qs
    if not campos:
        raise ValueError("Hace falta al menos un campo donde buscar.")
    unidos, normalizados, a_muchos = [], [], []
    for campo in campos:
        final, muchos = _recorrer(qs.model, campo)
        if muchos:
            a_muchos.append((campo, isinstance(final, CampoBusqueda)))
        elif isinstance(final, CampoBusqueda):
            normalizados.append(campo)
        else:
            unidos.append(campo)
    if unidos:
        qs = qs.alias(_djangom_texto=texto_sin_acentos(*unidos))
    cubre = None if a_muchos else _columna_que_cubre(qs.model, unidos, normalizados)
    condicion = Q()
    for palabra in palabras:
        if cubre:
            condicion &= Q(**{f"{cubre}__contains": palabra})
        alguno = Q(_djangom_texto__contains=palabra) if unidos else Q()
        for campo in normalizados:
            alguno |= Q(**{f"{campo}__contains": palabra})
        for campo, normalizado in a_muchos:
            # Por relación a muchos va como subconsulta: un JOIN repetiría la fila por cada hija y obligaría al
            # DISTINCT, que en Postgres ordenaba la tabla entera en cada tecla del autocompletar.
            hijos = qs.model._default_manager.all()
            if not normalizado:
                hijos = hijos.alias(_djangom_hijo=SinAcentos(campo))
            filtro = f"{campo}__contains" if normalizado else "_djangom_hijo__contains"
            alguno |= Q(pk__in=hijos.filter(**{filtro: palabra}).values("pk"))
        condicion &= alguno
    return qs.filter(condicion)


def _columna_que_cubre(modelo, unidos, normalizados) -> str | None:
    """El CampoBusqueda más chico del modelo que trae todos los campos donde se busca, si no es ya uno de ellos.

    Sirve de filtro previo: una palabra (sin espacios) que aparece en uno de esos campos aparece también en esa columna,
    así que pedirla ahí no cambia qué filas coinciden, y en Postgres deja que el índice trigrama descarte casi todas
    antes de calcular el texto sin acentos de las demás. Banco de carga, 2026-10-31: la hoja de contactos busca en
    («nombre», «nombre_comercial», «correo»), que ningún CampoBusqueda cubre exacto; `?q=perez` recorría los 20 mil
    contactos con TRANSLATE por fila (447 ms en local, p50 de 8.2 s en el VPS bajo carga).
    """
    if any("__" in campo for campo in (*unidos, *normalizados)):
        return None
    base = set(unidos)
    for nombre in normalizados:
        campos = modelo._meta.get_field(nombre).campos
        if not campos:
            return None
        base |= set(campos)
    cubren = [
        campo
        for campo in modelo._meta.concrete_fields
        if isinstance(campo, CampoBusqueda) and campo.campos and base <= set(campo.campos)
    ]
    if not cubren:
        return None
    menor = min(cubren, key=lambda campo: len(campo.campos))
    return None if menor.name in normalizados else menor.name


def _recorrer(modelo, ruta: str):
    """(campo final, si la ruta cruza una relación a muchos) de una ruta del ORM como «personas__nombre»."""
    muchos = False
    campo = None
    for parte in ruta.split("__"):
        campo = modelo._meta.get_field(parte)
        if campo.is_relation:
            muchos = muchos or campo.one_to_many or campo.many_to_many
            modelo = campo.related_model
    return campo, muchos


class CampoBusqueda(models.GeneratedField):
    """Los `campos` del modelo unidos y sin acentos, en una columna generada que la base mantiene sola.

    `buscar` lo usa tal cual (sin recalcular nada por fila) y, en Postgres, con el índice de `IndiceTrigrama`.
    Solo campos del mismo modelo: lo de otra tabla se busca por su propio CampoBusqueda («cliente__busqueda»).
    """

    def __init__(self, *campos, **kwargs):
        self.campos = campos  # vacío en el estado de las migraciones, que reciben la expresión ya armada
        if campos:
            kwargs["expression"] = texto_sin_acentos(*campos)
        kwargs.setdefault("output_field", models.TextField())
        kwargs.setdefault("db_persist", True)
        kwargs.setdefault("editable", False)
        super().__init__(**kwargs)


def con_campos_busqueda(modelo, campos) -> list[str]:
    """`campos` (rutas del ORM desde `modelo`) con cada grupo que cubre entero un CampoBusqueda cambiado por esa columna.

    ["nombre", "rfc", "cliente__nombre"] con `busqueda = CampoBusqueda("nombre", "rfc")` → ["busqueda", "cliente__nombre"].
    Solo si el CampoBusqueda no trae campos de más: `buscar` da los mismos resultados, sin recalcular el texto por fila.
    """
    resultado = list(campos)
    por_prefijo: dict[str, list[str]] = {}
    for ruta in resultado:
        prefijo, _, nombre = ruta.rpartition("__")
        por_prefijo.setdefault(prefijo, []).append(nombre)
    for prefijo, nombres in por_prefijo.items():
        destino = modelo
        for parte in prefijo.split("__") if prefijo else ():
            destino = destino._meta.get_field(parte).related_model
        libres = set(nombres)
        for campo in destino._meta.concrete_fields:
            if isinstance(campo, CampoBusqueda) and campo.campos and set(campo.campos) <= libres:
                libres -= set(campo.campos)
                cubiertas = {f"{prefijo}__{c}" if prefijo else c for c in campo.campos}
                i = min(resultado.index(r) for r in cubiertas)
                resultado = [r for r in resultado if r not in cubiertas]
                resultado.insert(i, f"{prefijo}__{campo.name}" if prefijo else campo.name)
    return resultado


class IndiceTrigrama(migrations.operations.base.Operation):
    """Índice GIN de pg_trgm sobre un CampoBusqueda: `LIKE '%palabra%'` deja de recorrer la tabla. Solo Postgres.

        operations = [..., IndiceTrigrama("contacto", "busqueda")]

    Crea la extensión si falta (pg_trgm es de confianza desde Postgres 13: basta ser dueño de la base). Si la cuenta
    no puede crearla, avisa en el log y sigue sin índice: la búsqueda funciona igual, solo más lenta.
    """

    reversible = True

    def __init__(self, modelo: str, campo: str):
        self.modelo = modelo
        self.campo = campo

    def deconstruct(self):
        return self.__class__.__qualname__, [self.modelo, self.campo], {}

    def state_forwards(self, app_label, state):
        pass

    def _nombre(self, modelo) -> str:
        return f"dm_trgm_{modelo._meta.db_table}_{self.campo}"[:63]

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return
        modelo = to_state.apps.get_model(app_label, self.modelo)
        columna = modelo._meta.get_field(self.campo).column
        try:
            with transaction.atomic(using=schema_editor.connection.alias):
                schema_editor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        except DatabaseError as error:
            log.warning("Sin pg_trgm (%s): %s.%s queda sin índice de búsqueda.", error, app_label, self.modelo)
            return
        tabla = schema_editor.quote_name(modelo._meta.db_table)
        nombre = schema_editor.quote_name(self._nombre(modelo))
        schema_editor.execute(
            f"CREATE INDEX IF NOT EXISTS {nombre} ON {tabla} USING gin ({schema_editor.quote_name(columna)} gin_trgm_ops)"
        )

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != "postgresql":
            return
        modelo = from_state.apps.get_model(app_label, self.modelo)
        schema_editor.execute(f"DROP INDEX IF EXISTS {schema_editor.quote_name(self._nombre(modelo))}")

    def describe(self):
        return f"Índice trigrama sobre {self.modelo}.{self.campo}"
