"""Ficha de un registro: cabecera con claves, etapas, línea de tiempo y listas relacionadas.

Patrón de Salesforce (highlights panel + Path), Attio (timeline por día) y las related lists. Sin dominio: el proyecto
arma estos datos en su vista y los pinta con los tags de `djangom_registro`:

    from djangom.ui.registro import Cabecera, Clave, Etapa, Evento, Relacionado

    cab = Cabecera(
        titulo="A-0001", estado="Vigente", estado_tono="bien", subtitulo="Tipo · Persona de ejemplo",
        claves=[Clave("Monto", "$790,000.00"), Clave("Vence", "1 nov 2026", nota="Hoy", tono="error")],
        etapas=[Etapa("Alta", "hecho"), Etapa("En curso", "actual"), Etapa("Cerrado", "pendiente")],
    )

    {% load djangom_registro %}
    <div class="dm-ficha">
      <div class="dm-ficha-principal">
        {% cabecera_registro cab %}<a class="dm-btn" href="…">Editar</a>{% endcabecera_registro %}
        {% linea_tiempo eventos %}
      </div>
      <aside class="dm-ficha-lado">{% relacionados rel %}</aside>
    </div>

`icono` en todos es HTML ya marcado como seguro (un <svg> con mark_safe o format_html) o un texto corto (iniciales);
lo que no esté marcado se escapa. Los tonos son los de `.dm-estado`: bien, aviso, error, info y neutro.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import NamedTuple

from django.utils import timezone

TONOS = ("bien", "aviso", "error", "info", "neutro")
ESTADOS_ETAPA = ("hecho", "actual", "alerta", "pendiente", "perdida")
# La etapa en la que está el registro: lleva aria-current="step" y es la única que se nombra en el teléfono.
ESTADOS_EN_CURSO = ("actual", "alerta", "perdida")
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
# Hasta aquí el rótulo del día es relativo («Hace 3 semanas», «Hace 1 mes»); desde aquí, la fecha («3 dic 2025»).
DIAS_RELATIVOS = 45


def _tono(tono):
    if tono is not None and tono not in TONOS:
        raise ValueError(f"Tono {tono!r} no válido; usa uno de {TONOS}.")
    return tono


@dataclass(frozen=True)
class Clave:
    """Un dato de la franja de claves. `nota` va abajo, en chico, con el color de `tono` (o tenue sin tono)."""

    etiqueta: str
    valor: object
    nota: object = None
    tono: str | None = None

    def __post_init__(self):
        _tono(self.tono)


@dataclass(frozen=True)
class Etapa:
    nombre: str
    estado: str = "pendiente"

    def __post_init__(self):
        if self.estado not in ESTADOS_ETAPA:
            raise ValueError(f"Estado de etapa {self.estado!r} no válido; usa uno de {ESTADOS_ETAPA}.")

    @property
    def en_curso(self) -> bool:
        return self.estado in ESTADOS_EN_CURSO


@dataclass(frozen=True)
class Cabecera:
    """Cabecera de la ficha. `nivel` es el del encabezado: 1 si la página no pinta otro h1 (base.html lo pinta en el
    bloque `encabezado`; déjalo vacío o usa nivel=2). Con `etapas`, la barra va dentro de la misma tarjeta."""

    titulo: str
    subtitulo: object = None
    estado: str | None = None
    estado_tono: str = "neutro"
    icono: object = None
    claves: list[Clave] = field(default_factory=list)
    etapas: list[Etapa] = field(default_factory=list)
    nivel: int = 1

    def __post_init__(self):
        _tono(self.estado_tono)
        if self.nivel not in range(1, 7):
            raise ValueError("nivel va de 1 a 6.")

    @property
    def palabras_titulo(self) -> list[str]:
        """El título por palabras: la plantilla pinta cada una sin corte interno (un folio no se parte en el guion)."""
        return str(self.titulo).split()


@dataclass(frozen=True)
class Evento:
    """Un renglón de la línea de tiempo. `cuando` con hora (datetime) muestra la hora en los grupos de un solo día."""

    cuando: datetime | date
    titulo: str
    detalle: object = None
    icono: object = None
    tono: str | None = None
    autor: str | None = None
    url: str | None = None

    def __post_init__(self):
        _tono(self.tono)


class FilaRelacionada(NamedTuple):
    folio: str
    url: str | None = None
    estado_tono: str | None = None
    estado_texto: str | None = None
    detalle: object = None


@dataclass(frozen=True)
class Relacionado:
    """Tarjeta de registros relacionados. `filas` acepta tuplas (folio, url, estado_tono, estado_texto, detalle);
    se pintan las primeras `limite`. `cuenta` es el total real (por omisión, cuántas filas llegaron)."""

    titulo: str
    filas: list = field(default_factory=list)
    icono: object = None
    cuenta: int | None = None
    ver_todas: str | None = None
    texto_ver_todas: str = "Ver todas"
    vacio: str = "Sin registros."
    limite: int = 5

    def __post_init__(self):
        filas = [f if isinstance(f, FilaRelacionada) else FilaRelacionada(*f) for f in self.filas]
        for fila in filas:
            _tono(fila.estado_tono)
        object.__setattr__(self, "filas", filas)
        if self.cuenta is None:
            object.__setattr__(self, "cuenta", len(filas))

    @property
    def visibles(self) -> list[FilaRelacionada]:
        return self.filas[: self.limite]


@dataclass(frozen=True)
class EventoEnGrupo:
    evento: Evento
    marca: str  # lo que va a la derecha: la hora, la fecha corta o nada
    iso: str  # para <time datetime>
    completo: str  # para el title: «3 dic 2025, 08:00»


@dataclass(frozen=True)
class GrupoDia:
    rotulo: str
    eventos: list[EventoEnGrupo]


def _local(cuando):
    if isinstance(cuando, datetime) and timezone.is_aware(cuando):
        return timezone.localtime(cuando)
    return cuando


def _dia(cuando) -> date:
    return cuando.date() if isinstance(cuando, datetime) else cuando


def fecha_corta(dia: date, *, con_anio=True) -> str:
    """«3 dic 2025»; sin año, «3 dic»."""
    texto = f"{dia.day} {MESES[dia.month - 1]}"
    return f"{texto} {dia.year}" if con_anio else texto


def _plural(n, singular, plural):
    return f"{n} {singular if n == 1 else plural}"


def rotulo_dia(dia: date, hoy: date) -> str:
    """Hoy, Ayer, Hace N días (2–6), Hace N semanas (7–29), Hace 1 mes (30–44); Mañana; si no, la fecha.

    Dos días con el mismo rótulo comparten grupo: «Hace 2 semanas» junta los eventos de esa semana."""
    dias = (hoy - dia).days
    if dias == 0:
        return "Hoy"
    if dias == 1:
        return "Ayer"
    if dias == -1:
        return "Mañana"
    if 2 <= dias <= 6:
        return f"Hace {dias} días"
    if 7 <= dias <= 29:
        return f"Hace {_plural(dias // 7, 'semana', 'semanas')}"
    if 30 <= dias < DIAS_RELATIVOS:
        return "Hace 1 mes"
    return fecha_corta(dia)


def _un_solo_dia(dia: date, hoy: date) -> bool:
    """El rótulo nombra un único día (Hoy, Ayer, Mañana o una fecha): a la derecha basta la hora."""
    return not 2 <= (hoy - dia).days < DIAS_RELATIVOS


def agrupar_por_dia(eventos, hoy: date | None = None) -> list[GrupoDia]:
    """Eventos del más reciente al más viejo, en grupos con rótulo (ver `rotulo_dia`). Un evento con fecha sin hora
    cuenta como el inicio de su día. `hoy` por omisión es la fecha local."""
    hoy = hoy or timezone.localdate()

    def orden(e):
        cuando = _local(e.cuando)
        return (
            cuando.replace(tzinfo=None)
            if isinstance(cuando, datetime)
            else datetime(cuando.year, cuando.month, cuando.day)
        )

    grupos: list[GrupoDia] = []
    for evento in sorted(eventos, key=orden, reverse=True):
        cuando = _local(evento.cuando)
        dia = _dia(cuando)
        rotulo = rotulo_dia(dia, hoy)
        con_hora = isinstance(cuando, datetime)
        hora = f"{cuando.hour}:{cuando.minute:02d}" if con_hora else ""
        if _un_solo_dia(dia, hoy):
            marca = hora
        else:
            marca = fecha_corta(dia, con_anio=dia.year != hoy.year)
        completo = f"{fecha_corta(dia)}, {hora}" if con_hora else fecha_corta(dia)
        fila = EventoEnGrupo(evento, marca, cuando.isoformat(), completo)
        if grupos and grupos[-1].rotulo == rotulo:
            grupos[-1].eventos.append(fila)
        else:
            grupos.append(GrupoDia(rotulo, [fila]))
    return grupos


def _svg(trazo: str):
    from django.utils.safestring import mark_safe

    return mark_safe(
        '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
        f'stroke-linejoin="round">{trazo}</svg>'
    )


# Íconos por evento de djangom.auditoria; `iconos=` en eventos_de_historial los reemplaza (por evento).
_TRAZOS_EVENTO = {
    "creado": '<path d="M8 3v10M3 8h10"/>',
    "estado": '<path d="M3 8h10M9 4l4 4-4 4"/>',
    "campo": '<path d="M10.5 2.5l3 3L6 13H3v-3z"/>',
    "nota": '<path d="M4 1.8h5.5L12.5 5v9.2H4z"/><path d="M9.5 1.8V5h3M6 8.5h4M6 11h4"/>',
    "archivado": '<rect x="2" y="3" width="12" height="3" rx="1"/><path d="M3 6v7h10V6M6.5 9h3"/>',
    "borrado": '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.7 9h5.6l.7-9"/>',
}


def _mayuscula(texto: str) -> str:
    return texto[:1].upper() + texto[1:]


def evento_de_registro(r, tonos: dict | None = None, iconos: dict | None = None) -> Evento:
    """Un Registro de djangom.auditoria como Evento: «Alta», «Pasó a «Cerrada»», «Cambió monto» con «antes → después»,
    «Cambió 3 campos» con cada uno, una nota con su texto. La nota del registro va al detalle; el autor, `r.quien`.

    `tonos` da el tono de un cambio de estado por el valor guardado (`estado_valor`, p. ej. Estado.CERRADA) o, si no
    lo trae, por su texto visible («Cerrada»). Un estado sin tono queda neutro. No consulta la base si los registros
    vienen de `historial()` (trae usuario y content_type)."""
    tonos = tonos or {}
    lineas = r.lineas
    detalle, tono = "", None
    if r.evento == "creado":
        titulo, tono = "Alta", "info"
    elif r.evento == "nota":
        titulo = r.nota[:160] or "Nota"
    elif r.es_cambio and len(lineas) == 1:
        linea = lineas[0]
        if r.evento == "estado":
            titulo = f"Pasó a «{linea.despues or '—'}»"
        else:
            titulo = f"Cambió {linea.etiqueta[:1].lower()}{linea.etiqueta[1:]}"
            detalle = f"{linea.antes or '—'} → {linea.despues or '—'}"
    elif r.es_cambio and lineas:
        titulo = f"Cambió {len(lineas)} campos"
        detalle = " · ".join(f"{ln.etiqueta}: {ln.antes or '—'} → {ln.despues or '—'}" for ln in lineas)
    else:
        titulo = _mayuscula(r.frase)
    if r.evento == "estado":
        despues = lineas[0].despues if len(lineas) == 1 else None
        tono = tonos.get(r.estado_valor) if r.estado_valor in tonos else tonos.get(despues)
    if r.nota and r.evento != "nota":
        detalle = f"{detalle} · {r.nota}" if detalle else r.nota
    elif r.evento == "nota" and len(r.nota) > 160:
        detalle = r.nota
    iconos = iconos or {}
    icono = iconos[r.evento] if r.evento in iconos else _svg(_TRAZOS_EVENTO.get(r.evento, _TRAZOS_EVENTO["campo"]))
    return Evento(r.fecha, titulo, detalle or None, icono, tono, r.quien)


def eventos_de_historial(registros, tonos: dict | None = None, iconos: dict | None = None) -> list[Evento]:
    """La bitácora de djangom.auditoria como eventos de la línea de tiempo (ver `evento_de_registro`):

        eventos = eventos_de_historial(historial(orden), tonos={Estado.CERRADA: "bien", Estado.CANCELADA: "error"})
        eventos += [Evento(f.subido_en, "Foto", ...) for f in fotos]    # lo que no está en la bitácora
        {% linea_tiempo eventos %}

    `iconos` reemplaza el ícono de un tipo de evento ({"estado": svg, …}); el valor None lo quita."""
    return [evento_de_registro(r, tonos, iconos) for r in registros]


def ejemplo(hoy: date | None = None) -> dict:
    """Datos de relleno, neutros, para la muestra de componentes (muestra.html con {% ejemplo_registro as reg %})."""
    from datetime import timedelta

    from django.utils.html import format_html

    hoy = hoy or timezone.localdate()

    def a_las(dias, hora, minuto=0):
        return datetime.combine(hoy - timedelta(days=dias), datetime.min.time()).replace(hour=hora, minute=minuto)

    escudo = _svg('<path d="M8 1.8l5 2v4c0 3-2.2 5.3-5 6.4-2.8-1.1-5-3.4-5-6.4v-4z"/>')
    cabecera = Cabecera(
        titulo="A-0001262",
        estado="Vigente",
        estado_tono="bien",
        subtitulo=format_html(
            'Servicio anual · <a href="#">{}</a> ante <a href="#">{}</a>',
            "Empresa de ejemplo S.A. de C.V.",
            "Cliente de ejemplo",
        ),
        icono=escudo,
        nivel=2,
        claves=[
            Clave("Monto", "$790,000.00"),
            Clave("Cuota", "$14,220.00", nota="Pagada el 3 dic 2025", tono="bien"),
            Clave("Vence", fecha_corta(hoy), nota="Hoy", tono="error"),
            Clave("Proveedor", "Proveedor uno", nota="Desde el alta"),
            Clave("Responsable", "Persona uno"),
        ],
        etapas=[
            Etapa("En trámite", "hecho"),
            Etapa("Vigente", "hecho"),
            Etapa("Vence hoy", "alerta"),
            Etapa("Renovación o baja", "pendiente"),
            Etapa("Cerrada", "pendiente"),
        ],
    )
    eventos = [
        Evento(
            a_las(0, 8),
            "Aviso de vencimiento por aprobar",
            "Para el cliente, por correo",
            _svg('<path d="M4 11V7a4 4 0 018 0v4l1 1.5H3zM6.5 14h3"/>'),
            "aviso",
        ),
        Evento(
            a_las(30, 10, 15),
            "Aviso a 30 días enviado",
            "Por correo",
            _svg('<rect x="2" y="3.5" width="12" height="9" rx="1.5"/><path d="M2.5 4.5L8 9l5.5-4.5"/>'),
            autor="Persona uno",
        ),
        Evento(
            hoy - timedelta(days=333),
            "Pago de cuota",
            "$14,220.00",
            _svg('<rect x="1.8" y="4" width="12.4" height="8" rx="1.5"/><circle cx="8" cy="8" r="1.8"/>'),
            "bien",
            "Persona dos",
        ),
        Evento(hoy - timedelta(days=333), "Recibo adjunto", "recibo-A-0001262.pdf · 182 KB", url="#"),
        Evento(a_las(365, 9, 30), "Alta", "Vigencia de un año", escudo, "info", "Persona dos"),
    ]
    relacionados = [
        Relacionado(
            "Servicios ligados",
            [("S-000064", "#", "bien", "Vigente", "Monto $11,000,000.00 · vence en 94 días")],
            icono=_svg('<path d="M4 1.8h5.5L12.5 5v9.2H4z"/><path d="M9.5 1.8V5h3"/>'),
        ),
        Relacionado(
            "Otros registros del contrato",
            [
                ("A-0000245", "#", "error", "Vencida", "Servicio anual · venció hace 1 año"),
                ("A-0000310", "#", "neutro", "Cancelada", "Servicio anual"),
                ("A-0000402", "#", "aviso", "Por vencer", "Vence en 12 días"),
            ],
            icono=escudo,
            cuenta=7,
            ver_todas="#",
            texto_ver_todas="Ver todos",
            limite=2,
        ),
        Relacionado("Documentos", [], vacio="Todavía no hay documentos."),
    ]
    otras_etapas = [
        [Etapa("Prospecto", "hecho"), Etapa("Propuesta", "actual"), Etapa("Negociación"), Etapa("Ganada")],
        [Etapa("Prospecto", "hecho"), Etapa("Propuesta", "hecho"), Etapa("Perdida", "perdida")],
    ]
    return {
        "cabecera": cabecera,
        "eventos": eventos,
        "relacionados": relacionados,
        "otras_etapas": otras_etapas,
        "sin_eventos": [],
    }
