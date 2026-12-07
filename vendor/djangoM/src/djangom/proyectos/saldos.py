"""La cuenta del saldo de horas, una sola vez y sin base de datos: las pruebas la fijan con casos dorados
(tests/test_proyectos.py) y todo lo demás (pantallas, acciones, avisos) la llama.

Reglas de `calcular`:

1. Solo cuenta lo que ya pasó al día `al`: paquetes ya iniciados y cargos con fecha hasta ese día. Un paquete que
   empieza después se reporta en `por_iniciar` y no se toca.
2. Un cargo anterior al primer paquete no consume (`antes_de_contratar`): las horas cuentan desde que se contrató.
3. Los cargos se toman en orden de fecha y cada uno sale de los paquetes vigentes ese día. Con paquetes que se traslapan
   se gasta primero el que vence antes, y los que no vencen al final: es el orden que menos horas deja perder.
   Un cargo se puede repartir entre varios paquetes.
4. Lo que un cargo no alcanzó a cubrir (paquetes agotados, o ninguno vigente ese día) se le cobra a los paquetes que
   empezaron después: una recarga absorbe primero el exceso. Lo que siga sin cubrirse es `excedidas`.
5. `vence` es inclusive. Lo que le quedó a un paquete ya vencido se pierde (`vencidas`), no se traslada a otro.

Siempre se cumple: `contratadas == cubiertas + disponibles + vencidas` y `consumidas == cubiertas + excedidas`.
`disponibles` y `excedidas` no pueden ser positivas a la vez: por las reglas 3 y 4, una hora sin cubrir ya pasó por todo
paquete que seguía con horas y seguía vigente.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

CERO = Decimal("0.00")
AVISO_DESDE = Decimal("80")
VIGENTE = "vigente"
VENCIDO = "vencido"
POR_INICIAR = "por_iniciar"
TEXTOS_DE_PAQUETE = {VIGENTE: "Vigente", VENCIDO: "Vencido", POR_INICIAR: "Por iniciar"}


@dataclass(frozen=True)
class SaldoPaquete:
    id: int | None
    inicio: date
    vence: date | None
    contratadas: Decimal
    consumidas: Decimal
    restantes: Decimal  # vigente: lo que le queda; vencido: 0; por iniciar: todas
    vencidas: Decimal
    estado: str

    @property
    def estado_texto(self) -> str:
        return TEXTOS_DE_PAQUETE[self.estado]


@dataclass(frozen=True)
class Saldo:
    al: date
    contratadas: Decimal
    consumidas: Decimal
    disponibles: Decimal
    vencidas: Decimal
    excedidas: Decimal
    antes_de_contratar: Decimal
    por_iniciar: Decimal
    paquetes: tuple[SaldoPaquete, ...] = ()
    aviso_desde: Decimal = AVISO_DESDE

    @property
    def saldo(self) -> Decimal:
        """Positivo: horas disponibles. Negativo: horas excedidas."""
        return self.disponibles - self.excedidas

    @property
    def contratadas_vigentes(self) -> Decimal:
        return sum((p.contratadas for p in self.paquetes if p.estado == VIGENTE), CERO)

    @property
    def porcentaje(self) -> int:
        """Lo consumido de los paquetes vigentes, truncado: un 99.9 % no se lee como agotado."""
        base = self.contratadas_vigentes
        return int((base - self.disponibles + self.excedidas) * 100 / base) if base else 0

    @property
    def tono(self) -> str:
        if self.excedidas > 0:
            return "error"
        base = self.contratadas_vigentes
        if not base:
            return "neutro"
        return "aviso" if (base - self.disponibles) * 100 >= self.aviso_desde * base else "bien"

    @property
    def estado(self) -> str:
        textos = {"error": "Excedida", "neutro": "Sin paquete vigente", "aviso": "Por agotarse", "bien": "Con horas"}
        return textos[self.tono]

    @property
    def por_agotarse(self) -> bool:
        return self.tono in ("aviso", "error")


def _vigente(paquete, dia: date) -> bool:
    return paquete.inicio <= dia and (paquete.vence is None or dia <= paquete.vence)


def _orden_de_consumo(paquete) -> tuple:
    return (paquete.vence is None, paquete.vence or date.max, paquete.inicio, paquete.pk or 0)


def _tomar(horas: Decimal, paquetes: Iterable, resto: dict) -> Decimal:
    """Descuenta `horas` de `paquetes`, en ese orden, y devuelve lo que faltó."""
    for paquete in paquetes:
        if not horas:
            break
        tomadas = min(horas, resto[id(paquete)])
        resto[id(paquete)] -= tomadas
        horas -= tomadas
    return horas


def calcular(paquetes: Iterable, cargos: Iterable[tuple[date, Decimal]], al: date, aviso_desde=AVISO_DESDE) -> Saldo:
    """`paquetes`: objetos con pk, horas, inicio y vence (PaqueteHoras o un doble). `cargos`: (fecha, horas) de lo
    facturable y no anulado. Ver las reglas en el docstring del módulo."""
    todos = list(paquetes)
    iniciados = sorted((p for p in todos if p.inicio <= al), key=_orden_de_consumo)
    sin_iniciar = sorted((p for p in todos if p.inicio > al), key=lambda p: (p.inicio, p.pk or 0))
    primero = min((p.inicio for p in iniciados), default=None)
    resto = {id(p): p.horas for p in iniciados}
    antes = CERO
    sin_cubrir = []
    for fecha, horas in sorted(((f, h) for f, h in cargos if f <= al), key=lambda c: c[0]):
        if primero is None or fecha < primero:
            antes += horas
            continue
        faltan = _tomar(horas, (p for p in iniciados if _vigente(p, fecha)), resto)
        if faltan:
            sin_cubrir.append((fecha, faltan))
    excedidas = CERO
    for fecha, faltan in sin_cubrir:
        excedidas += _tomar(faltan, (p for p in iniciados if p.inicio > fecha), resto)

    filas = []
    for p in sorted(iniciados, key=lambda p: (p.inicio, p.pk or 0)):
        vigente = _vigente(p, al)
        queda = resto[id(p)]
        filas.append(
            SaldoPaquete(
                p.pk, p.inicio, p.vence, p.horas, p.horas - queda, queda if vigente else CERO,
                CERO if vigente else queda, VIGENTE if vigente else VENCIDO,
            )
        )  # fmt: skip
    filas += [SaldoPaquete(p.pk, p.inicio, p.vence, p.horas, CERO, p.horas, CERO, POR_INICIAR) for p in sin_iniciar]
    cubiertas = sum((f.consumidas for f in filas), CERO)
    return Saldo(
        al=al,
        contratadas=sum((p.horas for p in iniciados), CERO),
        consumidas=cubiertas + excedidas,
        disponibles=sum((f.restantes for f in filas if f.estado == VIGENTE), CERO),
        vencidas=sum((f.vencidas for f in filas), CERO),
        excedidas=excedidas,
        antes_de_contratar=antes,
        por_iniciar=sum((p.horas for p in sin_iniciar), CERO),
        paquetes=tuple(filas),
        aviso_desde=Decimal(aviso_desde),
    )
