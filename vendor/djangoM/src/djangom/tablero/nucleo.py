"""La declaración de un tablero (`Tablero`), sus columnas y cómo se arma lo que pinta la página."""

from collections.abc import Sequence
from dataclasses import dataclass

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models import Count, F, Q, Window
from django.db.models.functions import RowNumber

from djangom import permisos
from djangom.declaradas import Declaradas

TONOS = ("neutro", "activo", "aviso", "bien", "error")
# Los tableros con permiso ganan tablero.<clave>.ver y tablero.<clave>.mover (acciones.py).
DECLARADAS = Declaradas("Tablero", "tablero")


@dataclass(frozen=True)
class Columna:
    """Una columna del tablero: el valor del estado (como texto), su título y el tono de `dm-chip` de su conteo."""

    valor: str
    titulo: str
    tono: str = "neutro"
    vacia: str = "Nada en esta columna."
    # Un forms.Form que se llena en un <dialog> antes de soltar aquí (perder exige el motivo; cimejal «No
    # interesado»). Sus datos limpios llegan a `Tablero.mover(..., datos=)`; sin ellos no se mueve.
    pide: type | None = None

    def __post_init__(self):
        if not isinstance(self.valor, str):
            raise ImproperlyConfigured(f"Columna {self.titulo!r}: el valor va como texto ({self.valor!r}).")
        if self.tono not in TONOS:
            raise ImproperlyConfigured(f"Columna {self.valor!r}: tono {self.tono!r} (válidos: {', '.join(TONOS)}).")


class MovimientoNegado(Exception):
    """`Tablero.mover` la lanza para negarse: su texto llega tal cual a quien movió la tarjeta, que vuelve a su lugar."""


@dataclass
class Tarjeta:
    objeto: object
    titulo: str
    fija: bool = False


@dataclass
class ColumnaArmada:
    """Lo que pinta una columna: hasta `limite` tarjetas, el total de la columna y a dónde lleva «ver más»."""

    columna: Columna
    tarjetas: list[Tarjeta]
    total: int
    url_mas: str | None = None
    pide: object | None = None  # el formulario sin llenar de `Columna.pide`, para su <dialog>

    @property
    def ocultas(self) -> int:
        return max(0, self.total - len(self.tarjetas))


def _vacio(valor) -> bool:
    return valor is None or valor is False or (hasattr(valor, "__len__") and len(valor) == 0)


def _orden(texto: str):
    if texto == "?" or not texto:
        raise ImproperlyConfigured("Tablero.orden no admite «?» ni vacíos: el orden debe ser el mismo en cada carga.")
    return F(texto[1:]).desc() if texto.startswith("-") else F(texto).asc()


class Tablero:
    """Lo que el proyecto declara para tener un tablero. Se instancia en cada petición.

    Atributos:
    - titulo: el h1 de la página.
    - queryset: queryset, manager o modelo con los registros del tablero (lo que no está en una columna no sale).
    - campo: nombre del campo del modelo que es la columna (CharField, IntegerField o ForeignKey: su valor en texto
      es `Columna.valor`). Sin campo, el proyecto define `columna_de(objeto)` y `mover`, y el tablero lee todo el
      queryset para repartirlo: conviene solo con pocos registros.
    - columnas: las `Columna`, en orden. Si salen de la base (etapas configurables), `columnas_para(request)` las
      da en cada petición y `columnas` puede quedar vacío: `rutas()` no las pide al cargar las URL.
    - filtros: un forms.Form que se llena con el GET y va arriba del tablero; `filtrar(qs, datos, request)` lo aplica
      (por defecto, cada campo con valor es un `filter(campo=valor)`). Cada campo envía el form al cambiar.
    - plantilla: la página (extiende `djangom/tablero/tablero.html` para sumar pestañas o botones).
    - plantilla_tarjeta: el contenido de cada tarjeta; recibe `objeto` y el contexto de la página. Un enlace con
      clase `dm-tablero-enlace` cubre la tarjeta entera.
    - orden: orden dentro de cada columna (campos, «-» para descendente). Arrastrar no reordena dentro de una columna:
      ese orden no se guardaría (Creativo, `sort: false`).
    - limite: tarjetas por columna; el resto se cuenta y va en «ver más» (`url_mas`).
    - permiso_ver / permiso_mover: «modulo.nivel» de djangom.permisos (None: basta la sesión; mover usa el de ver).
    - alcance: True filtra con `permisos.visibles`, así lo ajeno no se pinta y moverlo responde 404.
    - pista: el texto sobre el tablero para quien puede mover.

    Métodos para sobreescribir: columnas_para(request), consulta(request), filtros_de(request),
    filtrar(qs, datos, request), columna_de(objeto), mover(objeto, destino, usuario[, datos]),
    formulario_pide(columna, datos), puede_mover(objeto, usuario), titulo_de(objeto), url_mas(request, columna) y
    contexto(request). La consulta no debe repetir filas (un join a muchos): úsese Exists, como en Creativo H133.
    Las vistas llaman `preparar(request)` antes de todo lo demás: ahí se resuelven las columnas.

    Con `permiso_ver` o `permiso_mover` y djangom.acciones instalada, gana tablero.<clave>.ver y
    tablero.<clave>.mover (clave: `accion`, o el nombre de la clase sin «Tablero», en minúsculas con _), y la vista de
    mover pasa por el ejecutor. `accion = None` lo deja sin acciones (su `mover` ya llama a otra acción).
    """

    titulo = "Tablero"
    queryset = None
    campo: str | None = None
    columnas: Sequence[Columna] = ()
    filtros: type[forms.Form] | None = None
    plantilla = "djangom/tablero/tablero.html"
    plantilla_tarjeta = ""
    orden: Sequence[str] = ("pk",)
    limite = 50
    permiso_ver: str | None = None
    permiso_mover: str | None = None
    alcance = True
    pista = "Arrastra una tarjeta a otra columna o usa «Mover a…» en la tarjeta."
    accion: str | None = ""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        DECLARADAS.anotar(cls)

    def __init__(self):
        if type(self).columnas_para is Tablero.columnas_para:
            self._revisar_columnas(self.columnas)
        if self.queryset is None or not self.plantilla_tarjeta:
            raise ImproperlyConfigured(f"{type(self).__name__} necesita `queryset` y `plantilla_tarjeta`.")
        if not self.campo and type(self).columna_de is Tablero.columna_de:
            raise ImproperlyConfigured(f"{type(self).__name__} necesita `campo` o `columna_de(objeto)`.")
        if self.limite < 1:
            raise ImproperlyConfigured(f"{type(self).__name__}.limite debe ser 1 o más.")
        for texto in self.orden:
            _orden(texto)
        self._filtros = None

    def _revisar_columnas(self, columnas) -> None:
        if not columnas:
            raise ImproperlyConfigured(f"{type(self).__name__} necesita `columnas` o `columnas_para(request)`.")
        valores = [c.valor for c in columnas]
        if len(set(valores)) != len(valores):
            raise ImproperlyConfigured(f"{type(self).__name__}: hay columnas con el mismo valor.")

    def preparar(self, request) -> None:
        """Resuelve las columnas de esta petición. Lo llaman las vistas, antes de armar o de mover."""
        self.columnas = list(self.columnas_para(request))
        self._revisar_columnas(self.columnas)

    # Para sobreescribir.

    def columnas_para(self, request) -> Sequence[Columna]:
        """Las columnas de esta petición. Por defecto, las declaradas; se sobreescribe si salen de la base."""
        return self.columnas

    def consulta(self, request) -> models.QuerySet:
        """Los registros del tablero para esta petición, con los `filtros` del GET aplicados. Con `alcance`, solo los
        visibles. Lo que capturó el include del proyecto («<int:obra>/tablero/») está en
        `request.resolver_match.kwargs`. Al mover no llega el GET: la tarjeta se busca entre todo lo visible."""
        qs = self.queryset
        if isinstance(qs, models.Manager):
            qs = qs.all()
        elif not isinstance(qs, models.QuerySet):
            qs = qs._default_manager.all()
        else:
            qs = qs.all()  # copia: el atributo de clase no guarda la caché de resultados entre peticiones
        qs = permisos.visibles(request.user, qs) if self.alcance else qs
        form = self.formulario_filtros(request)
        if form is not None:
            form.is_valid()  # un valor inválido no filtra; los demás, sí
            qs = self.filtrar(qs, form.cleaned_data, request)
        return qs

    def filtros_de(self, request) -> forms.Form | None:
        """El formulario de filtros de esta petición; se sobreescribe si el form necesita al usuario."""
        return self.filtros(request.GET) if self.filtros else None

    def filtrar(self, qs, datos: dict, request) -> models.QuerySet:
        """Aplica los filtros válidos: cada campo con valor, `filter(campo=valor)`. Una casilla sin marcar no filtra."""
        return qs.filter(**{campo: valor for campo, valor in datos.items() if not _vacio(valor)})

    def formulario_pide(self, columna: Columna, datos=None) -> forms.Form:
        """El formulario de `columna.pide`, vacío para el <dialog> o con el POST al mover."""
        return columna.pide(datos)

    def columna_de(self, objeto) -> str:
        """En qué columna está el objeto (su `Columna.valor`); "" si en ninguna."""
        valor = getattr(objeto, self._campo().attname)
        return "" if valor is None else str(valor)

    def mover(self, objeto, destino: str, usuario) -> str | None:
        """Pasa `objeto` (ya bloqueado con select_for_update) a la columna `destino`, dentro de una transacción.

        Lo normal es delegar en el servicio del proyecto, que valida, guarda y audita. Para negarse: MovimientoNegado
        (o ValidationError) con el texto para el usuario; lo escrito antes se deshace. Devuelve el aviso de éxito o
        None para el de siempre. Por defecto solo guarda el campo. Si la columna destino `pide` un formulario, se
        llama además con `datos=` (su cleaned_data); las demás columnas no pasan `datos`.
        """
        campo = self._campo()
        setattr(objeto, campo.attname, campo.to_python(destino))
        objeto.save(update_fields=[campo.name])
        return None

    def puede_mover(self, objeto, usuario) -> bool:
        """False deja la tarjeta fija: sin arrastre ni «Mover a…» (Creativo N14: una relación ya enviada)."""
        return True

    def titulo_de(self, objeto) -> str:
        """El nombre de la tarjeta en los avisos y en el lector de pantalla."""
        return str(objeto)

    def url_mas(self, request, columna: Columna) -> str | None:
        """A dónde lleva «ver más» de una columna con tarjetas fuera del límite. Con los filtros del tablero: el
        «+ N más» de cimejal (R25) llevaba a una lista sin el filtro de la columna."""
        return None

    def contexto(self, request) -> dict:
        """Contexto extra de la página (lo ve también cada tarjeta)."""
        return {}

    # Lo demás.

    def columna(self, valor: str) -> Columna | None:
        return next((c for c in self.columnas if c.valor == valor), None)

    def formulario_filtros(self, request) -> forms.Form | None:
        """`filtros_de(request)` una vez por petición, con cada campo listo para enviarse al cambiar."""
        if self._filtros is None and self.filtros is not None:
            self._filtros = self.filtros_de(request)
            for campo in self._filtros.fields.values():
                campo.widget.attrs.setdefault("data-autosubmit", "")
        return self._filtros

    def _campo(self):
        if not self.campo:
            raise ImproperlyConfigured(f"{type(self).__name__} sin `campo`: define columna_de() y mover().")
        modelo = self.queryset if isinstance(self.queryset, type) else self.queryset.model
        return modelo._meta.get_field(self.campo)

    def armar(self, request, puede_mover: bool) -> list[ColumnaArmada]:
        """Las columnas con sus tarjetas. Con `campo`: los conteos en una consulta y las tarjetas en otra, cortadas por
        columna con ROW_NUMBER (cimejal R30 y Creativo H133: antes era una consulta por columna)."""
        qs = self.consulta(request)
        grupos, totales = self._repartir_sql(qs) if self.campo else self._repartir_python(qs)
        usuario = request.user
        armadas = []
        for n, columna in enumerate(self.columnas, 1):
            tarjetas = [
                Tarjeta(o, self.titulo_de(o), fija=not (puede_mover and self.puede_mover(o, usuario)))
                for o in grupos.get(columna.valor, [])
            ]
            total = totales.get(columna.valor, 0)
            mas = self.url_mas(request, columna) if total > len(tarjetas) else None
            pide = self.formulario_pide(columna) if puede_mover and columna.pide else None
            if pide is not None:
                pide.auto_id = f"dm-pide{n}-%s"  # un form por columna en la misma página: ids sin choques
            armadas.append(ColumnaArmada(columna, tarjetas, total, mas, pide))
        return armadas

    def _repartir_sql(self, qs):
        campo = self._campo()
        valores = [campo.to_python(c.valor) for c in self.columnas]
        filtros = {f"c{i}": Count("pk", distinct=True, filter=Q(**{campo.attname: v})) for i, v in enumerate(valores)}
        conteos = qs.order_by().aggregate(**filtros)
        totales = {c.valor: conteos[f"c{i}"] for i, c in enumerate(self.columnas)}
        lugar = Window(RowNumber(), partition_by=F(campo.attname), order_by=[_orden(o) for o in self.orden])
        filas = (
            qs.filter(**{f"{campo.attname}__in": valores})
            .annotate(dm_lugar=lugar)
            .filter(dm_lugar__lte=self.limite)
            .order_by(*self.orden)
        )
        grupos: dict[str, list] = {}
        for objeto in filas:
            grupos.setdefault(self.columna_de(objeto), []).append(objeto)
        return grupos, totales

    def _repartir_python(self, qs):
        grupos: dict[str, list] = {}
        totales: dict[str, int] = {}
        for objeto in qs.order_by(*self.orden):
            valor = self.columna_de(objeto)
            totales[valor] = totales.get(valor, 0) + 1
            if totales[valor] <= self.limite:
                grupos.setdefault(valor, []).append(objeto)
        return grupos, totales

    @classmethod
    def rutas(cls, nombre: str) -> list:
        """La página (GET, nombre `nombre`) y el endpoint de mover (POST «mover/», nombre `<nombre>_mover`):

        path("produccion/", include(TableroPedidos.rutas("produccion")))
        """
        from django.urls import path

        from . import vistas

        cls()  # una declaración incompleta falla al cargar las URL; las columnas de columnas_para(), al pedirlas
        return [
            path("", vistas.tablero, {"tablero": cls}, name=nombre),
            path("mover/", vistas.mover, {"tablero": cls}, name=f"{nombre}_mover"),
        ]
