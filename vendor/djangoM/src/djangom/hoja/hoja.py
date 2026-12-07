"""`Hoja`: lo que el proyecto declara sobre un modelo para verlo y editarlo como hoja de cálculo.

Origen: gardenia (`crm/views.py` `_contexto_hoja`, `celda`, `exportar`; `crm/services.py` `editar`, `puede_editar`;
`crm/filtros.py`), donde la hoja de contactos ya se usa a diario. Aquí sin un modelo fijo: columnas, filtros,
búsqueda, orden y permisos se declaran; la escritura pasa siempre por `editar` y `editar_varios`.

Con volumen, el modelo guarda su texto de búsqueda ya normalizado (djangom.texto.CampoBusqueda, con IndiceTrigrama en su
migración) y la hoja lo usa sin recalcular nada por fila (banco de carga 2026-10-31):

    class Cuenta(models.Model):
        busqueda = CampoBusqueda("nombre", "notas")
        nombre_orden = CampoBusqueda("nombre")      # opcional: el orden de la columna «nombre» sin calcular por fila

    class HojaCuentas(Hoja):
        busqueda = ("busqueda", "cliente__busqueda_fiscal")   # la columna propia y la del contacto por FK

Si `busqueda` declara campos sueltos que un CampoBusqueda del modelo cubre enteros («nombre», «notas»), se usa esa
columna (`texto.con_campos_busqueda`); lo mismo en el editor de una FK (`Columna.buscar_en`). Al ordenar por un texto,
un CampoBusqueda de ese solo campo (o `Columna(ordenar_por="nombre_orden")`) evita el SinAcentos por fila.
"""

from copy import copy
from dataclasses import dataclass, field

from django.apps import apps
from django.core.exceptions import NON_FIELD_ERRORS, FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.db import models, transaction
from django.db.models import Case, F, Value, When
from django.http import Http404, QueryDict

from djangom.declaradas import Declaradas
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.texto import CampoBusqueda, SinAcentos, buscar, con_campos_busqueda

from .columnas import Columna, Filtro

# Parámetros GET propios de la hoja: un filtro no puede llamarse así.
RESERVADOS = frozenset({"q", "orden", "pagina", *CLAVES_PERIODO})
ORIGEN = "hoja"
ORIGEN_MASIVO = "hoja-masiva"
# Las hojas con `modulo` ganan sus acciones hoja.<clave>.… (acciones.py); sin módulo no hay permiso que declarar.
DECLARADAS = Declaradas("Hoja", "hoja")


class ErrorMasivo(ValidationError):
    """Una edición masiva que no se guardó: `filas` es [(objeto, mensaje)] de las que no aceptaron el valor."""

    def __init__(self, filas):
        self.filas = list(filas)
        super().__init__(f"{len(self.filas)} fila(s) no aceptan el valor.")


def mensajes(error: ValidationError, campo: str = "") -> str:
    """El texto de un ValidationError para la celda: primero lo del campo, luego lo general, luego lo demás."""
    if hasattr(error, "error_dict"):
        dicc = error.message_dict
        orden = [campo, NON_FIELD_ERRORS, *dicc]
        for clave in orden:
            if dicc.get(clave):
                return " ".join(dicc[clave])
    return " ".join(error.messages)


@dataclass
class Estado:
    """Lo que se pidió por GET, ya validado: lo usa la pantalla para pintar los controles y el Excel para sus
    metadatos."""

    q: str = ""
    filtros: list = field(default_factory=list)  # [(Filtro, valor, opciones)]
    orden: str = ""
    periodo: object = None
    avisos: list[str] = field(default_factory=list)

    @property
    def hay_filtros(self) -> bool:
        return bool(self.q or any(valor for _, valor, _ in self.filtros) or self.periodo is not None)

    def descripcion(self) -> list[tuple[str, str]]:
        pares = [("Búsqueda", self.q)] if self.q else []
        for filtro, valor, opciones in self.filtros:
            if valor:
                pares.append((filtro.titulo, dict(opciones).get(valor, valor)))
        if self.periodo is not None:
            pares.append(("Periodo", self.periodo.etiqueta))
        return pares


class Hoja:
    """Hoja de un modelo. El proyecto la declara y la monta con `path("cuentas/", HojaCuentas.urls())`.

        class HojaCuentas(Hoja):
            modelo = Cuenta
            titulo = "Cuentas"
            modulo = "cuentas"                      # djangom.permisos: «ver» para mirar, «editar» para escribir
            columnas = [Columna("nombre", ancho=24), Columna("saldo", editor="dinero"), Columna("estado")]
            filtros = [Filtro("estado"), Filtro("responsable")]
            busqueda = ("busqueda",)                # un CampoBusqueda del modelo, o campos sueltos
            busqueda_telefono = ("telefono",)
            periodo = "alta"                        # campo de fecha del selector de djangom.periodo
            orden = "-alta"

    Sin `modulo`, basta la sesión y las filas son las de `queryset(usuario)`; con `modulo`, además
    `permisos.visibles` (alcance por fila: lo ajeno no aparece y su celda responde 404).
    Lo que el proyecto suele reemplazar: `queryset`, `puede_editar`, `editar`, `editar_varios`.

    Con `modulo` y djangom.acciones instalada, la hoja gana las acciones hoja.<clave>.filas, .opciones,
    .editar_celda, .previa_varios y .editar_varios (clave: `accion`, o el nombre de la clase sin «Hoja» en
    minúsculas con _), y sus vistas escriben por el ejecutor (djangom.hoja.acciones).
    """

    modelo: type[models.Model] | None = None
    titulo = ""
    modulo = ""
    columnas: list[Columna] = []
    filtros: list[Filtro] = []
    busqueda: tuple[str, ...] = ()
    busqueda_telefono: tuple[str, ...] = ()
    orden = "-pk"
    periodo = ""
    titulo_periodo = ""
    periodo_defecto: str | None = None  # sin periodo pedido, todas las fechas (agenda de djangom.actividades)
    por_pagina = 50
    max_masivo = 500
    campo_estado = ""  # si se edita, la bitácora lo registra como cambio de estado (ultimo_paso_a)
    nombre = ""  # namespace de sus URLs; por defecto «hoja_<modelo>»
    # Método `url_detalle(self, objeto)` → URL de su ficha: agrega la columna «Abrir», lo que se toca en el teléfono.
    url_detalle = None
    accion: str | None = ""  # clave de sus acciones; None, sin acciones

    _preparadas: dict = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        DECLARADAS.anotar(cls)

    # --- Declaración ---

    @classmethod
    def preparadas(cls) -> tuple[list[Columna], list[Filtro]]:
        """Copias de las columnas y los filtros completadas con el modelo (una vez por clase)."""
        if cls not in Hoja._preparadas:
            if cls.modelo is None or not cls.columnas:
                raise ImproperlyConfigured(f"{cls.__name__} necesita `modelo` y `columnas`.")
            columnas = [copy(c).preparar(cls.modelo) for c in cls.columnas]
            filtros = [copy(f).preparar(cls.modelo) for f in cls.filtros]
            claves = [c.campo for c in columnas]
            if len(set(claves)) != len(claves):
                raise ImproperlyConfigured(f"{cls.__name__}: columna repetida.")
            for f in filtros:
                if f.campo in RESERVADOS:
                    raise ImproperlyConfigured(f"{cls.__name__}: el filtro {f.campo!r} choca con un parámetro.")
            if cls.periodo and not isinstance(cls.modelo._meta.get_field(cls.periodo), models.DateField):
                raise ImproperlyConfigured(f"{cls.__name__}.periodo debe ser un DateField o DateTimeField.")
            Hoja._preparadas[cls] = (columnas, filtros)
        return Hoja._preparadas[cls]

    @classmethod
    def nombre_urls(cls) -> str:
        return cls.nombre or f"hoja_{cls.modelo._meta.model_name}"

    @classmethod
    def urls(cls):
        """Para `path("cuentas/", HojaCuentas.urls())`: hoja, celda, masivo, opciones y exportar."""
        from django.urls import include

        from .vistas import patrones

        return include((patrones(cls), cls.nombre_urls()), namespace=cls.nombre_urls())

    @property
    def lista_columnas(self) -> list[Columna]:
        return self.preparadas()[0]

    def columna(self, campo: str) -> Columna | None:
        return next((c for c in self.lista_columnas if c.campo == campo), None)

    # --- Quién ve y quién escribe ---

    def puede_ver(self, usuario) -> bool:
        if not getattr(usuario, "is_authenticated", False):
            return False
        if not self.modulo:
            return True
        from djangom import permisos

        return permisos.puede(usuario, self.modulo, "ver")

    def puede_escribir(self, usuario) -> bool:
        """El permiso de escribir en la hoja (nivel «editar» del módulo), sin mirar fila ni campo."""
        if not getattr(usuario, "is_authenticated", False):
            return False
        if not self.modulo:
            return True
        from djangom import permisos

        return permisos.puede(usuario, self.modulo, "editar")

    def puede_editar(self, usuario, objeto, campo: str) -> bool:
        """¿Puede cambiar este campo de esta fila? Por defecto: la columna es editable, tiene «editar» en el módulo y,
        si la columna pide `permiso`, también ese. El proyecto lo reemplaza para reglas por fila («no se toca el saldo
        de una cuenta cancelada») llamando a super()."""
        columna = self.columna(campo)
        if columna is None or not columna.editable or not self.puede_escribir(usuario):
            return False
        if columna.permiso:
            from djangom import permisos

            return permisos.puede(usuario, columna.permiso)
        return True

    # --- Filas ---

    def queryset(self, usuario) -> models.QuerySet:
        """Las filas de la hoja antes del alcance por fila. Por defecto todas, con sus FK en la misma consulta."""
        relaciones = [c.campo for c in self.lista_columnas if c.modelo_campo is not None and c.modelo_campo.is_relation]
        qs = self.modelo._default_manager.all()
        return qs.select_related(*relaciones) if relaciones else qs

    def visibles(self, usuario) -> models.QuerySet:
        qs = self.queryset(usuario)
        if not self.modulo:
            return qs
        from djangom import permisos

        return permisos.visibles(usuario, qs)

    def obtener(self, usuario, pk: str, *, bloquear: bool = False):
        """La fila `pk` si el usuario la ve; si no (o la pk no es válida), Http404: lo ajeno no se confirma."""
        try:
            pk = self.modelo._meta.pk.to_python(pk)
        except ValidationError:
            raise Http404("Fila no encontrada") from None
        qs = self.visibles(usuario)
        if bloquear:
            qs = qs.select_for_update(of=("self",)) if _admite_of() else qs.select_for_update()
        try:
            return qs.get(pk=pk)
        except self.modelo.DoesNotExist:
            raise Http404("Fila no encontrada") from None

    def filtrar(self, usuario, params, hoy=None) -> tuple[models.QuerySet, Estado]:
        """Filtros, búsqueda, periodo y orden de `params` (un QueryDict), sobre lo visible. Lo inválido se ignora con
        aviso (gardenia `filtros.aplicar`: mes inválido, orden desconocido)."""
        _, filtros = self.preparadas()
        qs = self.visibles(usuario)
        estado = Estado(q=(params.get("q") or "").strip()[:200])
        for filtro in filtros:
            opciones = filtro.lista(usuario, alcance=bool(self.modulo))
            valor = params.get(filtro.campo) or ""
            if valor and valor not in dict(opciones):
                estado.avisos.append(f"Se ignoró el filtro «{filtro.titulo}»: esa opción ya no existe.")
                valor = ""
            if valor:
                qs = filtro.filtrar(qs, valor)
            estado.filtros.append((filtro, valor, opciones))
        if estado.q and (self.busqueda or self.busqueda_telefono):
            campos = con_campos_busqueda(self.modelo, self.busqueda) if self.busqueda else self.busqueda_telefono
            qs = buscar(qs, estado.q, campos, self.busqueda_telefono)
        if self.periodo:
            periodo, aviso = periodo_y_aviso(params, hoy, defecto=self.periodo_defecto)
            if aviso:
                estado.avisos.append(aviso)
            if periodo is not None:
                estado.periodo = periodo
                if isinstance(self.modelo._meta.get_field(self.periodo), models.DateTimeField):
                    qs = qs.filter(
                        **{f"{self.periodo}__gte": periodo.inicio_dt(), f"{self.periodo}__lt": periodo.fin_dt()}
                    )
                else:
                    qs = qs.filter(**{f"{self.periodo}__range": (periodo.desde, periodo.hasta)})
        return self.ordenar(qs, params.get("orden") or "", estado), estado

    def ordenables(self) -> dict[str, Columna]:
        return {c.campo: c for c in self.lista_columnas if c.ordenable and (c.ordenar_por or c.modelo_campo)}

    def ordenar(self, qs, pedido: str, estado: Estado) -> models.QuerySet:
        """Por la columna pedida («saldo» o «-saldo»), con los vacíos al final en los dos sentidos y la pk de desempate
        (gardenia: «Sin nombre» va al final al ordenar por nombre). Un orden desconocido vuelve al de la hoja."""
        columnas = self.ordenables()
        columna = columnas.get(pedido.lstrip("-"))
        if columna is not None:
            estado.orden = pedido
            return self._ordenar_por(qs, columna, pedido.startswith("-"))
        if pedido:
            estado.avisos.append("Se ignoró un orden desconocido.")
        claves = [self.orden] if isinstance(self.orden, str) else list(self.orden)
        if len(claves) == 1 and claves[0].lstrip("-") in columnas:
            return self._ordenar_por(qs, columnas[claves[0].lstrip("-")], claves[0].startswith("-"))
        return qs.order_by(*claves) if {"pk", "-pk"} & set(claves) else qs.order_by(*claves, "pk")

    def _ordenar_por(self, qs, columna: Columna, desc: bool) -> models.QuerySet:
        """El texto se ordena sin acentos ni mayúsculas: SQLite ponía «Ánfora» después de «Zapata». Si el modelo guarda
        ese texto ya normalizado (un CampoBusqueda de ese solo campo, o `ordenar_por` que apunta a uno), se ordena por
        la columna: sin eso, cada carga calculaba SinAcentos en todas las filas de la tabla."""
        ruta = columna.ordenar_por or columna.campo
        final = _campo_de_ruta(self.modelo, ruta)
        expresion, vacios = F(ruta), []
        if isinstance(final, CampoBusqueda):
            vacios = [Case(When(**{ruta: ""}, then=Value(1)), default=Value(0))]
        elif isinstance(final, models.CharField | models.TextField) and not final.choices:
            vacios = [Case(When(**{ruta: ""}, then=Value(1)), default=Value(0))]
            guardada = _normalizada(final, ruta)
            expresion = F(guardada) if guardada else SinAcentos(ruta)
        orden = expresion.desc(nulls_last=True) if desc else expresion.asc(nulls_last=True)
        return qs.order_by(*vacios, orden, "-pk" if desc else "pk")

    # --- Escritura ---

    def convertir(self, campo: str, texto: str, usuario):
        """Lo tecleado en la celda → valor de Python (una FK, el objeto, solo si el usuario lo puede elegir: lo mismo que
        ofrece `opciones_fk`, con `modulo` pasado por `permisos.visibles`)."""
        columna = self.columna(campo)
        if columna.editor != "fk":
            return columna.convertir(texto, usuario)
        return columna.convertir(texto, usuario, relacionados=self.opciones_fk(campo, usuario))

    def opciones_fk(self, campo: str, usuario) -> models.QuerySet:
        """Lo que el editor de una FK ofrece: con `modulo`, lo que el usuario ve del modelo relacionado."""
        qs = self.columna(campo).consulta_relacionados(usuario)
        if not self.modulo:
            return qs
        from djangom import permisos

        return permisos.visibles(usuario, qs)

    def editar(self, objeto, campo: str, valor, usuario):
        """Guarda una celda: valida con el campo del modelo (y su clean), guarda solo ese campo y lo anota en la
        bitácora, todo en una transacción. Lanza ValidationError con el texto para la celda."""
        with transaction.atomic():
            self.guardar(objeto, {campo: valor}, usuario, ORIGEN)
        return objeto

    def editar_varios(self, objetos, cambios: dict, usuario) -> list:
        """El mismo cambio en varias filas, todo o nada: si una no lo acepta, ninguna cambia y se lanza ErrorMasivo
        con cada fila que falló."""
        objetos = list(objetos)
        fallas = []
        with transaction.atomic():
            for objeto in objetos:
                try:
                    with transaction.atomic():
                        self.guardar(objeto, cambios, usuario, ORIGEN_MASIVO)
                except ValidationError as error:
                    fallas.append((objeto, mensajes(error, next(iter(cambios)))))
            if fallas:
                raise ErrorMasivo(fallas)
        return objetos

    def guardar(self, objeto, cambios: dict, usuario, origen: str = ORIGEN) -> None:
        """Asigna, valida con full_clean (solo los campos cambiados, más el clean del modelo y sus restricciones),
        guarda esos campos (y los auto_now) y registra en djangom.auditoria si está instalada. Va dentro de una
        transacción del que llama."""
        nombres = list(cambios)
        auditar = apps.is_installed("djangom.auditoria")
        if auditar:
            from djangom.auditoria import foto

            antes = foto(objeto, nombres)
        for nombre, valor in cambios.items():
            setattr(objeto, nombre, valor)
        modelo = type(objeto)
        objeto.full_clean(exclude=[f.name for f in modelo._meta.concrete_fields if f.name not in nombres])
        automaticos = [f.name for f in modelo._meta.concrete_fields if getattr(f, "auto_now", False)]
        objeto.save(update_fields=[*nombres, *(a for a in automaticos if a not in nombres)])
        if auditar:
            from djangom.auditoria import Evento, cambios_entre, registrar

            diferencias = cambios_entre(antes, objeto, nombres)
            es_estado = bool(self.campo_estado) and self.campo_estado in diferencias
            registrar(
                objeto,
                usuario,
                Evento.ESTADO if es_estado else Evento.CAMPO,
                diferencias,
                estado=self.campo_estado if es_estado else "",
                origen=origen,
            )

    # --- Excel ---

    def tabla(self, usuario, params, hoy=None):
        """La `djangom.exportar.Tabla` de todo lo filtrado (no solo la página), con los tipos reales de cada columna
        (gardenia `exportar`: lo filtrado y solo lo visible)."""
        from djangom.exportar import Columna as ColumnaExcel
        from djangom.exportar import Tabla

        qs, estado = self.filtrar(usuario, params, hoy)
        columnas = [c for c in self.lista_columnas if c.exportar]
        tipos = {c.campo: _tipo_excel(c) for c in columnas}
        excel = [ColumnaExcel(c.campo, c.titulo, tipos[c.campo], ancho=c.ancho) for c in columnas]
        filas = []
        for objeto in qs.iterator(chunk_size=500):
            fila = {}
            for c in columnas:
                tipo = tipos[c.campo]
                fila[c.campo] = c.valor(objeto) if tipo != "texto" else c.texto(objeto)
            filas.append(fila)
        return Tabla(self.titulo, excel, filas, periodo=estado.periodo), estado


def _tipo_excel(columna: Columna) -> str:
    campo = columna.modelo_campo
    if columna.mostrar is not None:
        return "texto"
    if columna.editor == "dinero":
        return "dinero"
    if columna.editor == "numero":
        return "entero" if isinstance(campo, models.IntegerField) else "decimal"
    if columna.editor == "fecha":
        return "fecha"
    if isinstance(campo, models.DateTimeField):
        return "fecha_hora"
    return "texto"


def _campo_de_ruta(modelo, ruta: str):
    """El campo al final de «responsable__nombre», o None si la ruta no es de campos."""
    campo = None
    for parte in ruta.split("__"):
        try:
            campo = modelo._meta.get_field(parte)
        except FieldDoesNotExist:
            return None
        if campo.is_relation:
            modelo = campo.related_model
    return campo


def _normalizada(campo, ruta: str) -> str:
    """La ruta del CampoBusqueda que guarda solo `campo` ya sin acentos, en su mismo modelo; o "" si no hay."""
    prefijo = ruta.rpartition("__")[0]
    for otro in campo.model._meta.concrete_fields:
        if isinstance(otro, CampoBusqueda) and otro.campos == (campo.name,):
            return f"{prefijo}__{otro.name}" if prefijo else otro.name
    return ""


def _admite_of() -> bool:
    from django.db import connection

    return connection.features.has_select_for_update_of


def sin_parametros(params: QueryDict, quitar) -> str:
    """El querystring sin los parámetros de `quitar`."""
    copia = params.copy()
    for clave in quitar:
        copia.pop(clave, None)
    return copia.urlencode()
