"""Lecturas de dinero: saldos de documentos y contactos, antigüedad de saldos y estado de cuenta.

Una sola fuente: la tabla `Pago`. Cada cifra sale de una función de aquí (con sus casos dorados en las pruebas) y la
plantilla solo la pinta. Todas aceptan una fecha `al` (o un periodo) para responder «cómo estaba ese día»: lo que un
documento exigía entonces (`Fuente.cobrable`) menos los pagos con fecha hasta ese día.

Las lecturas de un contacto (`saldo_de_contacto`, `cuentas_de`, `anticipos_con_disponible`, `saldo_al`,
`estado_de_cuenta`) aceptan `usuario=`: con él, los pagos pasan por `permisos.visibles(Pago)` (la membresía por
organización, que `de_organizacion` no revisa sin activa) y los documentos por `permisos.visibles` de su modelo («solo
mis ventas»). Sin él, como servicio, cuentan todo lo de la organización activa. Toda pantalla o acción pasa el usuario
(auditoría de seguridad run-1, 2026-11-15).

Criterio de una vista acotada (consejo del 2026-11-16): el saldo es el de los documentos que el usuario ve más su saldo
a favor (las filas sin documento). Un pago ligado a un documento que no ve no cuenta ni se lista, aunque `Pago` herede
el alcance de su contacto: restarlo de las ventas propias daba un saldo a favor falso y dejaba inferir los cobros de
otros vendedores. Así `saldo_de_contacto`, `saldo_al` y `estado_de_cuenta` dan la misma cifra para el mismo usuario.
"""

import inspect
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.db.models import (
    Case,
    CharField,
    Count,
    DateField,
    DecimalField,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce, Collate, Round
from django.utils import timezone

from djangom import permisos
from djangom.organizacion.activa import de_organizacion
from djangom.sat import Moneda

from .fuentes import Fuente, fuente_de, fuentes
from .models import CERO, Direccion, Pago

TRAMOS = (
    ("por_vencer", "Por vencer"),
    ("1_30", "1 a 30 días"),
    ("31_60", "31 a 60 días"),
    ("61_90", "61 a 90 días"),
    ("mas_90", "Más de 90 días"),
)
NOMBRE_TRAMO = dict(TRAMOS)
# Las cuentas de dinero en la base: totales y sumas de pagos caben de sobra, siempre a centavos.
DINERO_SQL = DecimalField(max_digits=20, decimal_places=2)


def _pagos(qs, usuario):
    """`qs` (de Pago) en la organización activa y, con `usuario`, solo lo que él ve."""
    return de_organizacion(qs if usuario is None else permisos.visibles(usuario, qs))


def _filtrar_de(usuario):
    """El `filtrar` de `Pendientes` que deja los documentos que `usuario` ve; sin usuario, None (no filtra: servicio)."""
    return None if usuario is None else lambda fuente, qs: permisos.visibles(usuario, qs)


def _contados(qs, direccion: str, usuario):
    """`_pagos(qs, usuario)` sin las filas ligadas a un documento que `usuario` no ve (ver el criterio arriba)."""
    qs = _pagos(qs, usuario)
    if usuario is None:
        return qs
    for f in fuentes(direccion):
        docs = permisos.visibles(usuario, f.modelo._default_manager.all())
        if f.campo_pago:
            qs = qs.filter(Q(**{f"{f.campo_pago}__isnull": True}) | Q(**{f"{f.campo_pago}__in": docs}))
        else:
            tipo = ContentType.objects.get_for_model(f.modelo)
            pks = docs.annotate(dm_pk=Cast("pk", CharField())).values("dm_pk")
            qs = qs.filter(~Q(documento_tipo=tipo) | Q(documento_id__in=pks))
    return qs


def _acepta_usuario(funcion) -> bool:
    """Si `funcion` recibe `usuario=`: una `Fuente.acreditaciones` de un CRM anterior a la auditoría run-1 no lo recibe."""
    try:
        parametros = inspect.signature(funcion).parameters
    except (TypeError, ValueError):
        return False
    return "usuario" in parametros or any(p.kind is p.VAR_KEYWORD for p in parametros.values())


def _acreditaciones(fuente: Fuente, contacto, moneda, desde, hasta, usuario):
    """Las acreditaciones de la fuente. Con usuario, una que no recibe `usuario=` (CRM anterior a run-1) no se llama:
    sin filtro listaría las notas de documentos que no ve. Falla cerrada; el check djangom_pagos.E002 lo avisa antes."""
    if usuario is None:
        return fuente.acreditaciones(contacto, moneda, desde, hasta)
    if not _acepta_usuario(fuente.acreditaciones):
        raise ImproperlyConfigured(
            f"La fuente de {fuente.modelo._meta.label} tiene acreditaciones sin `usuario=` (djangom_pagos.E002)."
        )
    return fuente.acreditaciones(contacto, moneda, desde, hasta, usuario=usuario)


def tramo_de(dias_vencido: int) -> str:
    """El tramo de antigüedad de un saldo con `dias_vencido` días desde su vencimiento (0 o menos: por vencer)."""
    if dias_vencido <= 0:
        return "por_vencer"
    if dias_vencido <= 30:
        return "1_30"
    if dias_vencido <= 60:
        return "31_60"
    if dias_vencido <= 90:
        return "61_90"
    return "mas_90"


@dataclass
class Pendiente:
    """Un documento con su saldo a una fecha."""

    documento: object
    fuente: Fuente
    total: Decimal
    pagado: Decimal
    saldo: Decimal
    fecha: date | None
    vence: date | None
    dias_vencido: int
    al: date

    @property
    def contacto(self):
        return self.fuente.contacto_de(self.documento)

    @property
    def titulo(self) -> str:
        return self.fuente.titulo(self.documento)

    @property
    def url(self) -> str:
        return self.fuente.url(self.documento)

    @property
    def moneda(self) -> str:
        return self.documento.moneda

    @property
    def tramo(self) -> str:
        return tramo_de(self.dias_vencido)

    @property
    def tramo_texto(self) -> str:
        return NOMBRE_TRAMO[self.tramo]

    @property
    def vencido(self) -> bool:
        return self.dias_vencido > 0


def pagado_por_documento(fuente: Fuente, pks, al: date | None = None) -> dict[str, Decimal]:
    """{pk como texto: Σ monto} de los pagos de esos documentos, con fecha hasta `al` (todos si no se da)."""
    pks = list(pks)
    if not pks:
        return {}
    qs = Pago.objects.filter(fuente.filtro(pks), direccion=fuente.direccion)
    if al is not None:
        qs = qs.filter(fecha__lte=al)
    llave = fuente.campo_pago or "documento_id"
    filas = qs.order_by().values(llave).annotate(suma=Sum("monto"))
    return {str(f[llave]): f["suma"] for f in filas}


def _pendiente(fuente: Fuente, doc, pagado: Decimal, al: date) -> Pendiente:
    cobrable = fuente.cobrable(doc, al)
    vence = fuente.vencimiento(doc)
    dias = (al - vence).days if vence is not None else 0
    return Pendiente(doc, fuente, cobrable, pagado, cobrable - pagado, fuente.fecha(doc), vence, dias, al)


def estado_de(documento, al: date | None = None) -> Pendiente:
    """Total que exige, pagado y saldo de un documento a la fecha `al` (hoy si no se da)."""
    fuente = fuente_de(documento)
    al = al or timezone.localdate()
    pagado = pagado_por_documento(fuente, [documento.pk], al).get(str(documento.pk), CERO)
    return _pendiente(fuente, documento, pagado, al)


def saldo_de(documento, al: date | None = None) -> Decimal:
    """Lo que falta cobrar (o pagar) del documento: lo que exige menos sus pagos. Negativo si se pagó de más (una
    venta cancelada con cobros: lo que hay que devolver)."""
    return estado_de(documento, al).saldo


def pendientes(
    direccion: str,
    *,
    al: date | None = None,
    contacto=None,
    moneda: str | None = None,
    filtrar=None,
    con_saldo: bool = True,
) -> list[Pendiente]:
    """Los documentos de la `direccion` con saldo distinto de cero a la fecha `al`, ordenados por vencimiento.

    `filtrar(fuente, qs)` acota cada consulta (permisos, vendedor, periodo). Con `con_saldo=False` también van los
    saldados (el estado de cuenta los necesita). Lee todos los que cumplen: para contar, paginar o sumar sin leerlos,
    `Pendientes`.
    """
    return list(Pendientes(direccion, al=al, contacto=contacto, moneda=moneda, filtrar=filtrar, con_saldo=con_saldo))


def _orden(p: Pendiente) -> tuple:
    return (p.vence or date.max, p.fecha or date.max, str(p.documento.pk))


def _abiertos(fuente: Fuente, contacto, moneda, filtrar):
    qs = de_organizacion(fuente.abiertos(fuente.modelo._default_manager.all()))
    if contacto is not None:
        qs = qs.filter(**{fuente.contacto: contacto})
    if moneda:
        qs = qs.filter(moneda=moneda)
    if filtrar is not None:
        qs = filtrar(fuente, qs)
    return qs


def _pendientes_en_python(direccion: str, *, al: date, contacto=None, moneda=None, filtrar=None,
                          con_saldo: bool = True) -> list[Pendiente]:  # fmt: skip
    """El cálculo de referencia: cada documento abierto leído y su saldo hecho en Python. Lo usan las fuentes sin
    expresiones SQL y las pruebas, que comparan contra él lo que resuelve la base."""
    resultado = []
    for fuente in fuentes(direccion):
        docs = list(_abiertos(fuente, contacto, moneda, filtrar).select_related(fuente.contacto))
        pagado = pagado_por_documento(fuente, [d.pk for d in docs], al)
        for doc in docs:
            p = _pendiente(fuente, doc, pagado.get(str(doc.pk), CERO), al)
            if p.fecha is None or p.fecha > al:
                continue
            if p.saldo or not con_saldo:
                resultado.append(p)
    resultado.sort(key=_orden)
    return resultado


def _pagado_sql(fuente: Fuente, al: date) -> Subquery:
    """Σ monto de los pagos del documento de la fila con fecha hasta `al` (NULL si no tiene)."""
    pagos = Pago.objects.filter(direccion=fuente.direccion, fecha__lte=al)
    if fuente.campo_pago:
        llave = fuente.campo_pago
        pagos = pagos.filter(**{llave: OuterRef("pk")})
    else:
        llave = "documento_id"
        tipo = ContentType.objects.get_for_model(fuente.modelo)
        pagos = pagos.filter(documento_tipo=tipo, documento_id=Cast(OuterRef("pk"), CharField()))
    suma = Subquery(pagos.order_by().values(llave).annotate(s=Sum("monto")).values("s"), output_field=DINERO_SQL)
    if not fuente.acumulado:
        return suma
    # Banco de carga, 2026-10-31: la subconsulta corría una vez por documento abierto (22 mil) y por cada vez que la
    # consulta la nombra; leída del acumulado es un JOIN. Solo se suma si hay pagos después de `al` (una fecha pasada).
    r = fuente.acumulado
    return Case(
        When(**{f"{r}__hasta__lte": al}, then=F(f"{r}__cobrado")),
        When(**{f"{r}__isnull": True}, then=Value(None)),
        default=suma,
        output_field=DINERO_SQL,
    )


def anotados(fuente: Fuente, al: date, *, contacto=None, moneda=None, filtrar=None):
    """Los documentos abiertos de una fuente ya exigibles a la fecha `al` (`fecha` ≤ `al`), con su cuenta hecha en la
    base: `dm_inicio`, `dm_fin` y `dm_vence` (fechas), `dm_cobrable`, `dm_pagado` (NULL sin pagos), `dm_saldo` y
    `dm_saldo_r` (redondeado a centavos, para comparar con cero sin el error de flotante de SQLite) y `dm_tramo`."""
    fin = fuente.cancelado_sql if fuente.cancelado_sql is not None else Value(None, output_field=DateField())
    pagado = _pagado_sql(fuente, al)
    exigible = fuente.exigible_sql(al) if fuente.exigible_sql is not None else F("total")
    return (
        _abiertos(fuente, contacto, moneda, filtrar)
        .annotate(dm_inicio=fuente.fecha_sql, dm_fin=fin, dm_vence=fuente.vence_sql)
        .filter(dm_inicio__lte=al)
        .annotate(
            dm_cobrable=Case(When(dm_fin__lte=al, then=Value(CERO)), default=exigible, output_field=DINERO_SQL),
            dm_pagado=pagado,
        )
        .annotate(
            dm_saldo=ExpressionWrapper(
                F("dm_cobrable") - Coalesce(F("dm_pagado"), Value(CERO), output_field=DINERO_SQL),
                output_field=DINERO_SQL,
            )
        )
        .annotate(dm_saldo_r=Round("dm_saldo", 2, output_field=DINERO_SQL), dm_tramo=_tramo_sql(al))
    )


def _tramo_sql(al: date) -> Case:
    """`tramo_de((al - vence).days)` en la base: los cortes de días son fechas fijas antes de `al`."""
    return Case(
        When(dm_vence__isnull=True, then=Value("por_vencer")),
        When(dm_vence__gte=al, then=Value("por_vencer")),
        When(dm_vence__gte=al - timedelta(days=30), then=Value("1_30")),
        When(dm_vence__gte=al - timedelta(days=60), then=Value("31_60")),
        When(dm_vence__gte=al - timedelta(days=90), then=Value("61_90")),
        default=Value("mas_90"),
        output_field=CharField(),
    )


# Días vencido (desde, hasta) de cada tramo; None: sin límite.
DIAS_TRAMO = {"por_vencer": (None, 0), "1_30": (1, 30), "31_60": (31, 60), "61_90": (61, 90), "mas_90": (91, None)}


def _cumple_vencimiento(p: Pendiente, clave: str) -> bool:
    return p.vencido if clave == "vencidos" else p.tramo == clave


def _q_vencimiento(clave: str, al: date) -> Q:
    if clave == "vencidos":
        return Q(dm_vence__lt=al)
    desde, hasta = DIAS_TRAMO[clave]
    q = Q()
    if desde is not None:
        q &= Q(dm_vence__lte=al - timedelta(days=desde))
    if hasta is not None:
        q &= Q(dm_vence__gte=al - timedelta(days=hasta))
    return q | Q(dm_vence__isnull=True) if clave == "por_vencer" else q


class Pendientes:
    """Los pendientes de una dirección sin leerlos todos: se cuentan (`count`, `len`), se rebanan (`[a:b]`, lo que pide
    el Paginator) y se suman por contacto, moneda o tramo (`agrupar`) en la base, y se recorren en el orden de
    `pendientes` (del que vence primero). Mismos filtros que `pendientes`, más `positivos` (solo saldo por cobrar),
    `desde`/`hasta` (sobre `fecha`, el día en que se volvió exigible) y `vencimiento` («vencidos» o un tramo).

    Banco de carga 2026-10-31 (30 mil ventas, 55 mil pagos, 1 vCPU): la bandeja, la antigüedad y los saldos leían cada
    documento abierto y sus pagos en Python en cada petición. Ahora las consultas no crecen con los datos; si una fuente
    no trae expresiones SQL (Fuente.en_sql), todo se lee en Python como antes.
    """

    def __init__(self, direccion: str, *, al: date | None = None, contacto=None, moneda: str | None = None,
                 filtrar=None, con_saldo: bool = True, positivos: bool = False, desde: date | None = None,
                 hasta: date | None = None, vencimiento: str = ""):  # fmt: skip
        if vencimiento and vencimiento != "vencidos" and vencimiento not in DIAS_TRAMO:
            raise ValueError(f"Vencimiento desconocido: {vencimiento!r}.")
        self.direccion = direccion
        self.al = al or timezone.localdate()
        self.contacto, self.moneda, self.filtrar = contacto, moneda, filtrar
        self.con_saldo, self.positivos = con_saldo, positivos
        self.desde, self.hasta, self.vencimiento = desde, hasta, vencimiento
        self.fuentes = fuentes(direccion)
        self._lista: list[Pendiente] | None = None
        self._n: int | None = None

    @property
    def en_python(self) -> bool:
        return not all(f.en_sql for f in self.fuentes)

    def _cumple(self, p: Pendiente) -> bool:
        if self.positivos and p.saldo <= 0:
            return False
        if self.desde is not None and not (p.fecha and p.fecha >= self.desde):
            return False
        if self.hasta is not None and not (p.fecha and p.fecha <= self.hasta):
            return False
        return not self.vencimiento or _cumple_vencimiento(p, self.vencimiento)

    def _todos_en_python(self) -> list[Pendiente]:
        if self._lista is None:
            todos = _pendientes_en_python(self.direccion, al=self.al, contacto=self.contacto, moneda=self.moneda,
                                          filtrar=self.filtrar, con_saldo=self.con_saldo)  # fmt: skip
            self._lista = [p for p in todos if self._cumple(p)]
        return self._lista

    def consulta(self, fuente: Fuente):
        """El queryset anotado (ver `anotados`) de una fuente con todos los filtros, sin orden."""
        qs = anotados(fuente, self.al, contacto=self.contacto, moneda=self.moneda, filtrar=self.filtrar)
        if self.positivos:
            qs = qs.filter(dm_saldo_r__gt=0)
        elif self.con_saldo:
            qs = qs.exclude(dm_saldo_r=0)
        if self.desde is not None:
            qs = qs.filter(dm_inicio__gte=self.desde)
        if self.hasta is not None:
            qs = qs.filter(dm_inicio__lte=self.hasta)
        if self.vencimiento:
            qs = qs.filter(_q_vencimiento(self.vencimiento, self.al))
        return qs

    def _pendiente(self, fuente: Fuente, doc) -> Pendiente:
        # Las cifras del renglón salen de las mismas funciones que en Python; la base solo filtró, ordenó y sumó.
        return _pendiente(fuente, doc, doc.dm_pagado if doc.dm_pagado is not None else CERO, self.al)

    def _leer(self, fuente: Fuente, qs) -> list[Pendiente]:
        return [self._pendiente(fuente, d) for d in qs.select_related(fuente.contacto)]

    def count(self) -> int:
        if self.en_python:
            return len(self._todos_en_python())
        if self._n is None:
            self._n = sum(self.consulta(f).count() for f in self.fuentes)
        return self._n

    def __len__(self) -> int:
        return self.count()

    def __iter__(self):
        if self.en_python:
            return iter(self._todos_en_python())
        todos = [p for f in self.fuentes for p in self._leer(f, self.consulta(f))]
        todos.sort(key=_orden)
        return iter(todos)

    def __getitem__(self, indice):
        if self.en_python:
            return self._todos_en_python()[indice]
        if isinstance(indice, int):
            fila = self[indice : indice + 1] if indice >= 0 else list(self)[indice : indice + 1 or None]
            if not fila:
                raise IndexError(indice)
            return fila[0]
        if indice.step not in (None, 1) or (indice.start or 0) < 0 or (indice.stop is not None and indice.stop < 0):
            return list(self)[indice]
        orden = ("dm_vence", "dm_inicio", "dm_pk")
        if len(self.fuentes) == 1:
            # Primero el corte en filas ligeras y luego los documentos de la página: ordenar las filas completas (con su
            # contacto) de todos los pendientes costaba 60 ms en la bandeja (banco de carga, 2026-10-31).
            fuente = self.fuentes[0]
            qs = self.consulta(fuente).annotate(dm_pk=Cast("pk", CharField())).order_by(*orden)
            pks = list(qs.values_list("pk", flat=True)[indice])
            if not pks:
                return []
            leidos = {p.documento.pk: p for p in self._leer(fuente, self.consulta(fuente).filter(pk__in=pks))}
            # Un documento que se saldó entre las dos lecturas ya no viene: se omite en vez de dar 500 (consejo 2026-10-31).
            return [leidos[pk] for pk in pks if pk in leidos]
        if not self.fuentes:
            return []
        # Varias fuentes: el orden y el corte salen de una unión de filas ligeras; luego cada fuente lee sus documentos.
        partes = [
            self.consulta(f).annotate(dm_pk=Cast("pk", CharField()), dm_fuente=Value(i)).order_by()
            .values_list("dm_vence", "dm_inicio", "dm_pk", "dm_fuente")
            for i, f in enumerate(self.fuentes)
        ]  # fmt: skip
        filas = list(partes[0].union(*partes[1:], all=True).order_by(*orden)[indice])
        por_fuente: dict[int, list[str]] = defaultdict(list)
        for _, _, pk, i in filas:
            por_fuente[i].append(pk)
        leidos = {}
        for i, pks in por_fuente.items():
            fuente = self.fuentes[i]
            for p in self._leer(fuente, self.consulta(fuente).filter(pk__in=pks)):
                leidos[(i, str(p.documento.pk))] = p
        return [leidos[(i, pk)] for _, _, pk, i in filas if (i, pk) in leidos]

    def agrupar(self, *campos: str) -> list[dict]:
        """Sumas por `campos` (de «contacto», «moneda» y «tramo»): [{campo: valor, …, "n", "saldo", "exigido",
        "por_cobrar" (Σ saldos positivos), "de_mas" (Σ de lo pagado de más, en positivo), "vencido" (Σ saldos
        positivos ya vencidos)}]. «contacto» es el pk. Sin campos, una sola fila con el total (si hay documentos)."""
        if any(c not in ("contacto", "moneda", "tramo") for c in campos):
            raise ValueError(f"Solo se agrupa por contacto, moneda o tramo: {campos!r}.")
        grupos: dict[tuple, dict] = {}
        for fila in self._filas_agrupadas(campos):
            llave = tuple(fila[c] for c in campos)
            g = grupos.setdefault(
                llave, {**dict(zip(campos, llave, strict=True)), "n": 0, **dict.fromkeys(SUMAS, CERO)}
            )
            g["n"] += fila["n"]
            for s in SUMAS:
                g[s] += fila[s] if fila[s] is not None else CERO
        # Los grupos parten todo el conjunto: su n es el count() que pide después el Paginator, sin otra consulta.
        if self._n is None and not self.en_python:
            self._n = sum(g["n"] for g in grupos.values())
        return list(grupos.values())

    def _filas_agrupadas(self, campos):
        if self.en_python:
            for p in self:
                yield {"contacto": p.fuente.contacto_id_de(p.documento), "moneda": p.moneda, "tramo": p.tramo, "n": 1,
                       "saldo": p.saldo, "exigido": p.total, "por_cobrar": max(p.saldo, CERO),
                       "de_mas": max(-p.saldo, CERO), "vencido": p.saldo if p.saldo > 0 and p.vencido else CERO}  # fmt: skip
            return
        positivo = Q(dm_saldo_r__gt=0)
        sumas = {
            "n": Count("pk"),
            "saldo": Sum("dm_saldo", output_field=DINERO_SQL),
            "exigido": Sum("dm_cobrable", output_field=DINERO_SQL),
            "por_cobrar": Sum("dm_saldo", filter=positivo, output_field=DINERO_SQL),
            "de_mas": Sum(-F("dm_saldo"), filter=Q(dm_saldo_r__lt=0), output_field=DINERO_SQL),
            "vencido": Sum("dm_saldo", filter=positivo & Q(dm_vence__lt=self.al), output_field=DINERO_SQL),
        }
        for fuente in self.fuentes:
            columnas = {"contacto": F(f"{fuente.contacto}_id"), "moneda": F("moneda"), "tramo": F("dm_tramo")}
            qs = self.consulta(fuente).order_by()
            if campos:
                for f in qs.values(**{f"dm_g_{c}": columnas[c] for c in campos}).annotate(**sumas):
                    yield {**{c: f[f"dm_g_{c}"] for c in campos}, **{s: f[s] for s in sumas}}
            else:
                fila = qs.aggregate(**sumas)
                if fila["n"]:
                    yield fila


SUMAS = ("saldo", "exigido", "por_cobrar", "de_mas", "vencido")


@dataclass
class SaldoContacto:
    """`por_cobrar`: lo que deben sus documentos. `a_favor`: anticipos sin aplicar y lo pagado de más. `neto`: la
    diferencia (positivo, nos debe; negativo, le debemos). En pagos a proveedores es lo mismo visto del otro lado."""

    por_cobrar: Decimal
    a_favor: Decimal
    vencido: Decimal

    @property
    def neto(self) -> Decimal:
        return self.por_cobrar - self.a_favor


def saldo_sin_documento(contacto, direccion: str, moneda: str = "MXN", al: date | None = None, *, usuario=None) -> Decimal:
    """Σ de las filas sin documento: anticipos menos lo aplicado y devuelto."""
    qs = _pagos(Pago.objects.sin_documento().filter(contacto=contacto, direccion=direccion, moneda=moneda), usuario)
    if al is not None:
        qs = qs.filter(fecha__lte=al)
    return qs.aggregate(s=Sum("monto"))["s"] or CERO


def _saldos_por_moneda(contacto, direccion: str, moneda: str | None = None, al=None, usuario=None) -> dict[str, SaldoContacto]:
    """{moneda: SaldoContacto} del contacto en un GROUP BY por moneda de sus documentos y otro de sus filas sin
    documento (`moneda` lo acota a una). Una moneda sin nada no aparece."""
    pendientes = Pendientes(direccion, al=al, contacto=contacto, moneda=moneda, filtrar=_filtrar_de(usuario))
    sumas = {g["moneda"]: g for g in pendientes.agrupar("moneda")}
    sin_doc = _pagos(Pago.objects.sin_documento().filter(contacto=contacto, direccion=direccion), usuario)
    if moneda:
        sin_doc = sin_doc.filter(moneda=moneda)
    if al is not None:
        sin_doc = sin_doc.filter(fecha__lte=al)
    a_favor = {f["moneda"]: f["s"] for f in sin_doc.order_by().values("moneda").annotate(s=Sum("monto"))}
    saldos = {}
    for m in sumas.keys() | a_favor.keys():
        g = sumas.get(m, {})
        de_mas = g.get("de_mas", CERO)
        saldos[m] = SaldoContacto(g.get("por_cobrar", CERO), (a_favor.get(m) or CERO) + de_mas, g.get("vencido", CERO))
    return saldos


def saldo_de_contacto(
    contacto, direccion: str = Direccion.COBRO, moneda: str = "MXN", al=None, *, usuario=None
) -> SaldoContacto:
    vacio = SaldoContacto(CERO, CERO, CERO)
    return _saldos_por_moneda(contacto, direccion, moneda, al, usuario).get(moneda, vacio)


def cuentas_de(contacto, *, usuario=None) -> list[dict]:
    """Las cuentas de la pestaña «Cuenta» del contacto: por cobrar si es cliente y por pagar si es proveedor (o si ya
    tiene pagos de ese lado), en pesos y en cada moneda en que tenga pagos, con su SaldoContacto."""
    usadas: dict[str, set] = defaultdict(set)
    for direccion, moneda in _pagos(contacto.pagos.all(), usuario).order_by().values_list("direccion", "moneda").distinct():
        usadas[direccion].add(moneda)
    cuentas = []
    for direccion, titulo in ((Direccion.COBRO, "Por cobrar"), (Direccion.PAGO, "Por pagar")):
        rol = contacto.es_cliente if direccion == Direccion.COBRO else contacto.es_proveedor
        if not (rol or usadas[direccion]):
            continue
        saldos = _saldos_por_moneda(contacto, direccion, usuario=usuario)
        for moneda in sorted(usadas[direccion] | {Moneda.MXN}):
            cuentas.append({"direccion": direccion, "titulo": titulo, "moneda": moneda,
                            "saldo": saldos.get(moneda, SaldoContacto(CERO, CERO, CERO))})  # fmt: skip
    return cuentas


def disponible_de(anticipo: Pago) -> Decimal:
    """Lo que queda de un anticipo: su monto más las filas sin documento que lo consumen (ver models)."""
    consumido = Pago.objects.sin_documento().filter(anticipo=anticipo).aggregate(s=Sum("monto"))["s"] or CERO
    return anticipo.monto + consumido


def anticipos_con_disponible(
    contacto, direccion: str, moneda: str | None = None, *, usuario=None
) -> list[tuple[Pago, Decimal]]:
    """[(anticipo, disponible)] del contacto con algo por aplicar, del más viejo al más nuevo."""
    qs = _pagos(Pago.objects.filter(contacto=contacto, direccion=direccion, tipo="anticipo"), usuario)
    qs = qs.order_by("fecha", "pk")
    if moneda:
        qs = qs.filter(moneda=moneda)
    # Lo consumido de cada anticipo en la misma consulta (antes, una por anticipo); la resta, en Decimal como disponible_de.
    consumido = Pago.objects.sin_documento().filter(anticipo=OuterRef("pk")).order_by().values("anticipo")
    qs = qs.annotate(dm_consumido=Subquery(consumido.annotate(s=Sum("monto")).values("s"), output_field=DINERO_SQL))
    disponibles = [(a, a.monto + (a.dm_consumido if a.dm_consumido is not None else CERO)) for a in qs]
    return [(a, d) for a, d in disponibles if d > 0]


# --- Antigüedad de saldos -----------------------------------------------------------------------------------------


@dataclass
class FilaAntiguedad:
    """`documentos` (los Pendiente del contacto) se lee solo si se pide: la tabla y la gráfica salen de las sumas."""

    contacto: object
    por_tramo: dict = field(default_factory=lambda: dict.fromkeys(NOMBRE_TRAMO, CERO))
    cargar: Callable[[], list] | None = field(default=None, repr=False, compare=False)
    _documentos: list | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def documentos(self) -> list:
        if self._documentos is None:
            self._documentos = self.cargar() if self.cargar is not None else []
        return self._documentos

    @property
    def total(self) -> Decimal:
        return sum(self.por_tramo.values(), CERO)

    @property
    def tramos(self) -> list[Decimal]:
        return [self.por_tramo[c] for c, _ in TRAMOS]


@dataclass
class Antiguedad:
    corte: date
    direccion: str
    moneda: str
    filas: list[FilaAntiguedad]
    totales: dict

    @property
    def total(self) -> Decimal:
        return sum(self.totales.values(), CERO)

    @property
    def tramos(self) -> list[tuple[str, str, Decimal]]:
        return [(c, t, self.totales[c]) for c, t in TRAMOS]

    @property
    def vencido(self) -> Decimal:
        return self.total - self.totales["por_vencer"]


class FilasAntiguedad:
    """Las filas de la antigüedad sin armarlas todas: `count()` y `[a:b]` (lo que pide el Paginator) sobre la suma por
    contacto hecha en la base, en el mismo orden que `antiguedad` (del que más debe al que menos y, si empatan, por
    nombre en orden de código, como `str` en Python). Solo para una fuente en SQL (ver `antiguedad(paginada=True)`).

    Banco de carga (2026-10-31): la pantalla pintaba los 3,451 contactos, 2.4 MB y 236 ms, para leer los primeros."""

    def __init__(self, pendientes: Pendientes, n: int, nueva_fila: Callable):
        self.pendientes, self.n, self.nueva_fila = pendientes, n, nueva_fila

    def count(self) -> int:
        return self.n

    def __len__(self) -> int:
        return self.n

    def _por_contacto(self):
        fuente = self.pendientes.fuentes[0]
        sumas = {f"dm_t_{c}": Sum("dm_saldo", filter=Q(dm_tramo=c), output_field=DINERO_SQL) for c in NOMBRE_TRAMO}
        # Postgres compara nombres con la intercalación de la base (en_US ignora mayúsculas y acentos); «C» y la
        # BINARY de SQLite comparan por código, igual que el sort en Python que da el orden de `antiguedad`.
        intercalacion = "C" if connection.vendor == "postgresql" else "BINARY"
        return (
            self.pendientes.consulta(fuente).order_by()
            .values(dm_g_contacto=F(f"{fuente.contacto}_id"))
            .annotate(**sumas, dm_total=Sum("dm_saldo", output_field=DINERO_SQL))
            .order_by("-dm_total", Collate(F(f"{fuente.contacto}__nombre"), intercalacion), "dm_g_contacto")
        )  # fmt: skip

    def __getitem__(self, indice):
        if not isinstance(indice, slice):
            return self[indice : indice + 1][0]
        grupos = list(self._por_contacto()[indice])
        contactos = _modelo_contacto()._default_manager.in_bulk([g["dm_g_contacto"] for g in grupos])
        filas = []
        for g in grupos:
            fila = self.nueva_fila(contactos[g["dm_g_contacto"]])
            for c in NOMBRE_TRAMO:
                fila.por_tramo[c] += g[f"dm_t_{c}"] or CERO
            filas.append(fila)
        return filas

    def __iter__(self):
        return iter(self[0 : self.n])


def _modelo_contacto():
    return Pago._meta.get_field("contacto").related_model


def antiguedad(fecha_corte: date, direccion: str = Direccion.COBRO, *, moneda: str = "MXN", filtrar=None,
               contacto=None, paginada: bool = False) -> Antiguedad:  # fmt: skip
    """Los saldos por cobrar (o por pagar) a la `fecha_corte` repartidos por días de vencidos: por vencer, 1-30, 31-60,
    61-90 y más de 90, por contacto (del que más debe al que menos). Solo saldos positivos: lo pagado de más y los
    anticipos no son antigüedad. El vencimiento sale de la fuente del documento (ver fuentes).

    Con `paginada`, `filas` es un FilasAntiguedad (se cuenta y se rebana en la base, para `paginar`) y los totales salen
    de una suma en la base; si la dirección tiene varias fuentes o alguna sin SQL, `filas` es la lista de siempre."""
    filtros = {"al": fecha_corte, "moneda": moneda, "filtrar": filtrar, "positivos": True}
    pendientes = Pendientes(direccion, contacto=contacto, **filtros)

    def nueva_fila(c):
        return FilaAntiguedad(c, cargar=lambda: list(Pendientes(direccion, contacto=c, **filtros)))

    # shortcut: varias fuentes en una dirección se leen enteras; mejorarlo con una unión agrupada si alguna app lo pide.
    if paginada and len(pendientes.fuentes) == 1 and not pendientes.en_python:
        fuente = pendientes.fuentes[0]
        sumas = {c: Sum("dm_saldo", filter=Q(dm_tramo=c), output_field=DINERO_SQL) for c in NOMBRE_TRAMO}
        cifras = (
            pendientes.consulta(fuente)
            .order_by()
            .aggregate(dm_n=Count(f"{fuente.contacto}_id", distinct=True), **sumas)
        )
        n = cifras.pop("dm_n")
        totales = {c: cifras[c] or CERO for c in NOMBRE_TRAMO}
        return Antiguedad(fecha_corte, direccion, moneda, FilasAntiguedad(pendientes, n, nueva_fila), totales)
    grupos = pendientes.agrupar("contacto", "tramo")
    contactos = _modelo_contacto()._default_manager.in_bulk({g["contacto"] for g in grupos})
    por_contacto: dict = {}
    totales = dict.fromkeys(NOMBRE_TRAMO, CERO)
    for g in grupos:
        c = contactos[g["contacto"]]
        fila = por_contacto.get(c.pk)
        if fila is None:
            fila = por_contacto[c.pk] = nueva_fila(c)
        fila.por_tramo[g["tramo"]] += g["saldo"]
        totales[g["tramo"]] += g["saldo"]
    filas = sorted(por_contacto.values(), key=lambda f: (-f.total, str(f.contacto)))
    return Antiguedad(fecha_corte, direccion, moneda, filas, totales)


# --- Estado de cuenta ---------------------------------------------------------------------------------------------


@dataclass
class Movimiento:
    fecha: date
    concepto: str
    documento: str
    cargo: Decimal
    abono: Decimal
    saldo: Decimal = CERO
    url: str = ""
    pago: Pago | None = None
    orden: tuple = ()


@dataclass
class EstadoDeCuenta:
    contacto: object
    direccion: str
    moneda: str
    desde: date
    hasta: date
    saldo_inicial: Decimal
    movimientos: list[Movimiento]

    @property
    def cargos(self) -> Decimal:
        return sum((m.cargo for m in self.movimientos), CERO)

    @property
    def abonos(self) -> Decimal:
        return sum((m.abono for m in self.movimientos), CERO)

    @property
    def saldo_final(self) -> Decimal:
        return self.saldo_inicial + self.cargos - self.abonos


def saldo_al(contacto, direccion: str, moneda: str, al: date, *, usuario=None) -> Decimal:
    """Lo que el contacto debe (positivo) o se le debe (negativo) al cierre del día `al`: lo que exigían sus
    documentos ese día menos todo el dinero que se movió hasta ese día. Las parejas de un anticipo aplicado suman
    cero, salvo en la vista que solo ve una mitad: esa mitad es la que cuadra con sus documentos y su saldo a favor."""
    filas = Pendientes(
        direccion, al=al, contacto=contacto, moneda=moneda, con_saldo=False, filtrar=_filtrar_de(usuario)
    ).agrupar()
    exigido = filas[0]["exigido"] if filas else CERO
    qs = Pago.objects.filter(contacto=contacto, direccion=direccion, moneda=moneda, fecha__lte=al)
    return exigido - (_contados(qs, direccion, usuario).aggregate(s=Sum("monto"))["s"] or CERO)


def _filas_de_la_vista(direccion: str, usuario=None):
    """Lo que el estado de cuenta pinta en la vista: lo que movió dinero y la mitad visible de una pareja de anticipo
    cuya otra mitad queda fuera (en otra organización, sin membresía o en un documento que el usuario no ve). Las dos
    mitades suman cero: pintar solo la visible es lo que cuadra con `saldo_al`."""
    vista = _contados(Pago.objects.filter(direccion=direccion), direccion, usuario)
    fuera = Pago.objects.filter(grupo=OuterRef("grupo"), en_caja=False).exclude(pk__in=vista.values("pk"))
    return vista.filter(Q(en_caja=True) | Exists(fuera))


def _concepto(pago: Pago) -> str:
    if pago.tipo == "reverso":
        return f"Reverso de {pago.revierte.folio}"
    texto = pago.get_tipo_display()
    return f"{texto} · {pago.get_forma_pago_display()}" if pago.forma_pago else texto


def _documentos_del_periodo(contacto, direccion: str, moneda: str, desde: date, hasta: date, usuario=None) -> list:
    """[(documento, fuente)] del contacto que se volvieron exigibles o se cancelaron entre `desde` y `hasta`, en el
    orden de `pendientes` (solo esos dan movimientos; el saldo inicial suma el resto en la base)."""
    lista = []
    visibles = _filtrar_de(usuario) or (lambda fuente, qs: qs)
    for f in fuentes(direccion):
        if f.en_sql:
            periodo = Q(dm_inicio__range=(desde, hasta)) | Q(dm_fin__range=(desde, hasta))
            qs = anotados(f, hasta, contacto=contacto, moneda=moneda, filtrar=visibles)
            lista += [_pendiente(f, d, CERO, hasta) for d in qs.filter(periodo).select_related(f.contacto)]
        else:
            lista += _pendientes_en_python(direccion, al=hasta, contacto=contacto, moneda=moneda, con_saldo=False,
                                           filtrar=lambda fuente, qs, f=f: visibles(fuente, qs) if fuente is f else qs.none())  # fmt: skip
    lista.sort(key=_orden)
    return [(p.documento, p.fuente) for p in lista]


def estado_de_cuenta(
    contacto, periodo, direccion: str = Direccion.COBRO, moneda: str = "MXN", *, usuario=None
) -> EstadoDeCuenta:
    """Saldo inicial (al cierre del día anterior al periodo), movimientos del periodo con su saldo corrido y saldo
    final. Cargos: cada documento el día que se volvió exigible y, si se canceló, su cancelación como abono. Abonos:
    cada fila de caja (un monto negativo, como una devolución o un reverso, va como cargo). `periodo` es un Periodo de
    djangom.periodo o cualquier objeto con `desde` y `hasta`."""
    desde, hasta = periodo.desde, periodo.hasta
    inicial = saldo_al(contacto, direccion, moneda, desde - timedelta(days=1), usuario=usuario)
    movimientos = []
    for doc, f in _documentos_del_periodo(contacto, direccion, moneda, desde, hasta, usuario):
        inicio, fin = f.fecha(doc), f.cancelado(doc)
        if inicio is None or (fin is not None and fin <= inicio):
            continue
        titulo, url = f.titulo(doc), f.url(doc)
        if desde <= inicio <= hasta:
            movimientos.append(Movimiento(inicio, titulo, titulo, doc.total, CERO, url=url, orden=(0, str(doc.pk))))
        if fin is not None and desde <= fin <= hasta:
            movimientos.append(
                Movimiento(fin, f"Cancelación de {titulo}", titulo, CERO, doc.total, url=url, orden=(1, str(doc.pk)))
            )
    for f in fuentes(direccion):
        if f.acreditaciones is not None:
            for dia, concepto, documento, monto, url in _acreditaciones(f, contacto, moneda, desde, hasta, usuario):
                movimientos.append(Movimiento(dia, concepto, documento, CERO, monto, url=url, orden=(1, concepto)))
    caja = (
        _filas_de_la_vista(direccion, usuario)
        .filter(contacto=contacto, moneda=moneda, fecha__range=(desde, hasta))
        .select_related("revierte")
        .order_by("fecha", "pk")
    )
    for pago in caja:
        cargo, abono = (CERO, pago.monto) if pago.monto > 0 else (-pago.monto, CERO)
        movimientos.append(
            Movimiento(pago.fecha, _concepto(pago), pago.documento_texto, cargo, abono, pago=pago, orden=(2, pago.pk))
        )
    movimientos.sort(key=lambda m: (m.fecha, m.orden))
    saldo = inicial
    for m in movimientos:
        saldo += m.cargo - m.abono
        m.saldo = saldo
    return EstadoDeCuenta(contacto, direccion, moneda, desde, hasta, inicial, movimientos)


@dataclass
class CorteCaja:
    """El dinero que entró y salió en una moneda. `por_forma`: {clave de forma de pago: neto}; sin forma, la llave vacía."""

    moneda: str
    entradas: Decimal
    salidas: Decimal
    por_forma: dict[str, Decimal]

    @property
    def neto(self) -> Decimal:
        return self.entradas - self.salidas


def filas_de_caja(desde: date, hasta: date, *, persona=None):
    """Las filas que movieron dinero entre dos fechas, en la organización activa: cobros, pagos a proveedores y a personas,
    devoluciones y reversos, de la más nueva a la más vieja."""
    qs = de_organizacion(Pago.objects.caja()).filter(fecha__range=(desde, hasta))
    if persona is not None:
        qs = qs.filter(persona=persona)
    return qs.select_related("contacto", "persona", "revierte").order_by("-fecha", "-pk")


def corte_de_caja(filas) -> list[CorteCaja]:
    """Las sumas de `filas_de_caja`, por moneda. El monto ya trae su signo (ver models): un reverso o una devolución resta
    de su propio lado, así que `entradas` es Σ de los cobros y `salidas` Σ de los pagos, sin casos por tipo."""
    sumas: dict[str, CorteCaja] = {}
    grupos = filas.order_by().values("moneda", "direccion", "forma_pago").annotate(s=Sum("monto"))
    for g in grupos.order_by("moneda", "direccion", "forma_pago"):
        corte = sumas.setdefault(g["moneda"], CorteCaja(g["moneda"], CERO, CERO, {}))
        entra = g["direccion"] == Direccion.COBRO
        if entra:
            corte.entradas += g["s"]
        else:
            corte.salidas += g["s"]
        corte.por_forma[g["forma_pago"]] = corte.por_forma.get(g["forma_pago"], CERO) + (g["s"] if entra else -g["s"])
    return list(sumas.values())


def recibo(grupo) -> list[Pago]:
    """Las filas de un recibo, en el orden en que se registraron."""
    return list(
        Pago.objects.filter(grupo=grupo)
        .select_related("contacto", "persona", "venta", "usuario", "revierte", "reverso", "anticipo", "documento_tipo")
        .order_by("pk")
    )


def por_documento(pagos) -> dict[str, list]:
    agrupado = defaultdict(list)
    for p in pagos:
        agrupado[p.documento_texto].append(p)
    return dict(agrupado)
