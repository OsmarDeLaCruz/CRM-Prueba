"""Fichas de registro de comercial: etapas, claves de la cabecera y línea de tiempo (djangom.ui.registro).

Las funciones `etapas_de_*` son puras: leen atributos del objeto y lo que la vista ya trajo, no consultan. Los eventos
se arman de listas ya cargadas (historial con su select_related, adjuntos, seguimientos con prefetch), así la línea de
tiempo no dispara una consulta por evento.
"""

from django.template.defaultfilters import filesizeformat
from django.utils.html import format_html
from djangom import formato
from djangom.iconos.templatetags.djangom_iconos import icon
from djangom.ui.registro import Clave, Etapa, Evento
from djangom.ui.templatetags.djangom_formato import cuando

from .models import EstadoCotizacion, EstadoLevantamiento

E = EstadoCotizacion
L = EstadoLevantamiento
TONOS_REGISTRO = ("bien", "aviso", "error", "info", "neutro")
# Las fichas pintan .dm-estado: el «activo» de los chips del proyecto ahí se llama «info».
EQUIVALENTE = {"activo": "info"}


def tono(valor) -> str:
    valor = EQUIVALENTE.get(valor, valor)
    return valor if valor in TONOS_REGISTRO else "neutro"


def svg(nombre: str):
    return icon(nombre, clase="")


def fecha_urgente(fecha, *, viva: bool = True):
    """La fecha con |cuando (urgencia y fecha exacta en el title) si el registro sigue vivo; si no, la fecha corta."""
    if fecha is None:
        return "—"
    return cuando(fecha) if viva else formato.fecha_corta(fecha)


def nombre_de(usuario, defecto: str = "Sin asignar") -> str:
    if usuario is None:
        return defecto
    return usuario.get_full_name() or usuario.get_username()


def enlace(texto, url):
    return format_html('<a href="{}">{}</a>', url, texto) if url else texto


# Etapas


def _flujo(nombres, actual: int, estado_actual: str = "actual") -> list[Etapa]:
    return [
        Etapa(n, "hecho" if i < actual else (estado_actual if i == actual else "pendiente"))
        for i, n in enumerate(nombres)
    ]


def etapas_de_cotizacion(cot) -> list[Etapa]:
    """Borrador → Enviada → En seguimiento → Aceptada. Vencida es alerta en el lugar del seguimiento; perdida,
    rechazada y cancelada cierran con los pasos que sí ocurrieron; reemplazada queda como el último paso."""
    flujo = ["Borrador", "Enviada", "En seguimiento", "Aceptada"]
    abiertos = {E.BORRADOR: 0, E.ENVIADA: 1, E.EN_SEGUIMIENTO: 2}
    if cot.estado in abiertos:
        return _flujo(flujo, abiertos[cot.estado])
    if cot.estado == E.VENCIDA:
        return [Etapa("Borrador", "hecho"), Etapa("Enviada", "hecho"), Etapa("Vencida", "alerta"), Etapa("Aceptada")]
    v = cot.venta
    ocurridos = ["Borrador"]
    if v.enviada_el or cot.seguimiento_desde or cot.convertida_en or v.aceptada_el:
        ocurridos.append("Enviada")
    if cot.seguimiento_desde:
        ocurridos.append("En seguimiento")
    if cot.estado == E.ACEPTADA:
        return [Etapa(n, "hecho") for n in ocurridos] + [Etapa("Aceptada", "actual")]
    if cot.convertida_en or v.aceptada_el:
        ocurridos.append("Aceptada")
    if cot.estado == E.REEMPLAZADA:
        return [Etapa(n, "hecho") for n in ocurridos] + [Etapa("Reemplazada", "actual")]
    return [Etapa(n, "hecho") for n in ocurridos] + [Etapa(cot.get_estado_display(), "perdida")]


def etapas_de_levantamiento(lev, desde: str | None = None) -> list[Etapa]:
    """Pendiente → En revisión → Listo para cotizar → Cotizado. No viable cierra después del estado `desde` (el que
    tenía antes de descartarse, del historial); sin él, después del primero."""
    flujo = [L.PENDIENTE, L.EN_REVISION, L.LISTO, L.COTIZADO]
    nombres = [L(v).label for v in flujo]
    if lev.estado in flujo:
        return _flujo(nombres, flujo.index(lev.estado))
    hasta = flujo.index(desde) if desde in flujo else 0
    return [Etapa(n, "hecho") for n in nombres[: hasta + 1]] + [Etapa(L.NO_VIABLE.label, "perdida")]


def etapas_de_oportunidad(o, etapas, *, desde=None, alerta: bool = False) -> list[Etapa]:
    """Las etapas abiertas del embudo en su orden y al final la ganada. `etapas` son las del embudo (activas, en orden);
    `desde` es la etapa abierta en la que estaba antes de perderse (del historial); `alerta`, la próxima acción vencida."""
    abiertas = [e for e in etapas if e.abierta]
    if o.etapa.abierta and o.etapa not in abiertas:
        abiertas = sorted([*abiertas, o.etapa], key=lambda e: (e.orden, e.pk))
    ganada = next((e.nombre for e in etapas if e.ganada), "Ganada")
    nombres = [e.nombre for e in abiertas]
    if o.etapa.abierta:
        return _flujo(nombres, abiertas.index(o.etapa), "alerta" if alerta else "actual") + [Etapa(ganada)]
    if o.etapa.ganada:
        return [Etapa(n, "hecho") for n in nombres] + [Etapa(o.etapa.nombre, "actual")]
    hasta = abiertas.index(desde) + 1 if desde in abiertas else 0
    return [Etapa(n, "hecho") for n in nombres[:hasta]] + [Etapa(o.etapa.nombre, "perdida")]


def estado_anterior(registros, campo: str, valor) -> str | None:
    """Del historial (del más reciente al más viejo), el valor que tenía `campo` antes de pasar a `valor`."""
    for r in registros:
        par = (r.cambios or {}).get(campo)
        if isinstance(par, list) and len(par) == 2 and str(_crudo(par[1])) == str(valor):
            return _crudo(par[0])
    return None


def _crudo(valor):
    """Una FK se guarda como {"pk", "texto"} (djangom.auditoria); lo demás, con su valor crudo."""
    return valor.get("pk") if isinstance(valor, dict) else valor


# Línea de tiempo


def evento_de_adjunto(a, url: str = "") -> Evento:
    return Evento(a.subido_en, f"Documento «{a.nombre}»", filesizeformat(a.tamano),
                  svg("file"), None, nombre_de(a.subido_por, "El cliente"), url or None)  # fmt: skip


def evento_de_seguimiento(a) -> Evento:
    """Un seguimiento cerrado (djangom.actividades con extra.seguimiento): tipo, resultado, notas y la próxima acción.
    Lee `a.siguientes.all()`: la vista lo trae con prefetch_related."""
    titulo = a.get_tipo_display()
    resultado = a.extra.get("resultado_nombre")
    if resultado:
        titulo = f"{titulo} · {resultado}"
    partes = [a.notas or a.titulo]
    siguiente = next(iter(a.siguientes.all()), None)
    if siguiente is not None:
        partes.append(f"Próxima acción: {siguiente.titulo}, {formato.fecha_corta(siguiente.vence)}")
    return Evento(a.cerrada_en or a.creada_en, titulo, " · ".join(p for p in partes if p), svg("phone"), "info",
                  nombre_de(a.responsable, ""))  # fmt: skip


def eventos_de_pasos(cot, registros) -> list[Evento]:
    """Los pasos con fecha propia de la cotización (enviada_el, convertida_en…) que el historial no trae: cotizaciones
    importadas o anteriores a la auditoría. Uno que el historial ya registró no se repite."""
    v = cot.venta
    con_registro = {r.estado_valor for r in registros if r.evento == "estado"}
    if any(r.evento == "creado" for r in registros):
        con_registro.add("creado")
    pasos = [("creado", "Alta", cot.creado), (E.ENVIADA, "Pasó a «Enviada»", v.enviada_el),
             (E.EN_SEGUIMIENTO, "Pasó a «En seguimiento»", cot.seguimiento_desde),
             (E.ACEPTADA, "Pasó a «Aceptada»", cot.convertida_en or v.aceptada_el),
             (E.REEMPLAZADA, "Reemplazada por otra versión", cot.reemplazada_en)]  # fmt: skip
    if cot.estado in (E.PERDIDA, E.RECHAZADA, E.CANCELADA):
        pasos.append((cot.estado, f"Pasó a «{cot.get_estado_display()}»", v.cancelada_el))
    return [Evento(fecha, texto, None, svg("plus" if clave == "creado" else "arrow-right"))
            for clave, texto, fecha in pasos if fecha and clave not in con_registro]  # fmt: skip


# Claves


def claves_cotizacion(cot, vigencia: dict, url_cliente: str) -> list[Clave]:
    v = cot.venta
    viva = cot.estado in (E.BORRADOR, E.ENVIADA, E.EN_SEGUIMIENTO, E.VENCIDA)
    vence = Clave("Vence", fecha_urgente(v.vigencia, viva=viva),
                  nota=vigencia.get("texto") or None, tono=tono(vigencia["tono"]) if vigencia.get("tono") else None)  # fmt: skip
    notas = ["Sin IVA"] if not cot.aplica_iva else []
    if v.moneda != "MXN" and v.tipo_cambio:
        notas.append(f"T.C. {formato.cantidad(v.tipo_cambio)}")
    total_nota = " · ".join(notas) or None
    return [
        Clave("Total", formato.dinero(v.total, v.moneda), nota=total_nota),
        Clave("Cliente", enlace(v.cliente.nombre, url_cliente)),
        Clave("Vendedor", nombre_de(v.vendedor)),
        vence,
        Clave("Emitida", formato.fecha_corta(v.fecha)),
    ]


def claves_oportunidad(o, ficha, url_cliente: str) -> list[Clave]:
    abierta = o.etapa.abierta
    monto_nota = f"Ponderado {formato.dinero(o.monto_ponderado, o.moneda)}" if abierta else None
    if abierta:
        cierre = Clave("Cierre estimado", fecha_urgente(o.cierre_estimado))
    else:
        cierre = Clave("Cerrada el", formato.fecha_corta(o.fecha_cierre) if o.fecha_cierre else "—")
    claves = [
        Clave("Monto estimado", formato.dinero(o.monto, o.moneda), nota=monto_nota),
        Clave("Cliente", enlace(o.contacto.nombre, url_cliente)),
        Clave("Vendedor", nombre_de(o.responsable)),
        cierre,
    ]
    if abierta:
        vencida = ficha.accion_vencida
        claves.append(Clave("Próxima acción", fecha_urgente(ficha.fecha_proxima_accion),
                            nota=ficha.proxima_accion or None, tono="error" if vencida else None))  # fmt: skip
    return claves


# Del estado al que avanza un levantamiento: el botón primario de su ficha.
AVANCE_LEVANTAMIENTO = {L.PENDIENTE: L.EN_REVISION, L.EN_REVISION: L.LISTO}


def claves_levantamiento(lev, url_cliente: str) -> list[Clave]:
    claves = [
        Clave("Cliente", enlace(lev.cliente.nombre, url_cliente) if lev.cliente_id else "Sin cliente"),
        Clave("Vendedor", nombre_de(lev.vendedor)),
        Clave("Aplicación", lev.aplicacion or "—"),
        Clave("Fecha", formato.fecha_corta(lev.fecha), nota=f"Revisión {lev.rev}"),
    ]
    if lev.enlace_vigente:
        claves.append(Clave("El enlace vence", fecha_urgente(lev.token_expira), nota="El cliente aún no lo envía"))
    elif lev.enviado_por_cliente_en:
        claves.append(Clave("El cliente lo envió", formato.fecha_corta(lev.enviado_por_cliente_en)))
    return claves
