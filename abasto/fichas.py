"""Ficha de registro (djangom.ui.registro) de la orden de compra y de la solicitud de compra. Los ayudantes comunes
(tonos, íconos) son los de operacion.fichas. `etapas_de_*` son puras: se prueban sin base."""

from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from djangom.formato import cantidad, fecha_corta
from djangom.ui.registro import Cabecera, Clave, Etapa, Evento, Relacionado, eventos_de_historial

from nucleo.alcance import ve_costos_de_compra
from nucleo.roles import puede_accion
from operacion.fichas import (
    con_perdida,
    etapas,
    fecha_con_urgencia,
    icono,
    monto,
    nombre,
    tono_dm,
    tonos_dm,
    url_segura,
)

from .models import EstadoSolicitud

ETAPAS_OC = ["Borrador", "Autorizada", "Enviada", "Recibida"]
INDICE_OC = {"borrador": 0, "autorizada": 1, "enviada": 2, "recibida_parcial": 3, "recibida": 4}


def etapas_de_oc(estado: str, *, enviada: bool = False) -> list[Etapa]:
    """Estado como lo ve COEBSA (vistas_ordenes.estado_de): borrador → autorizada → enviada → recibida. Recibida en
    parte es la última etapa en curso; cancelada, perdida después de lo alcanzado (`enviada`: si llegó a enviarse;
    una cancelada no sabe si estuvo autorizada sin la ficha, así que cuenta solo el envío)."""
    if estado == "cancelada":
        return con_perdida(ETAPAS_OC, 3 if enviada else 1, "Cancelada")
    lista = etapas(ETAPAS_OC, INDICE_OC[estado])
    if estado == "recibida_parcial":
        lista[3] = Etapa("Recibida en parte", "actual")
    return lista


S = EstadoSolicitud
ETAPAS_SOLICITUD = ["Pendiente", "Autorizada", "En compra", "Recibida", "Surtida"]
INDICE_SOLICITUD = {S.PENDIENTE: 0, S.EN_COTIZACION: 0, S.AUTORIZADA: 1, S.EN_COMPRA: 2, S.ORDENADA: 2, S.RECIBIDA: 3,
                    S.SURTIDA: 5}  # fmt: skip


def etapas_de_solicitud(estado: str) -> list[Etapa]:
    """Pendiente (o en cotización) → Autorizada → En compra (u ordenada) → Recibida → Surtida. Rechazada y cancelada
    son perdidas después de Pendiente: se rechaza antes de autorizar y de la cancelada no se sabe hasta dónde llegó."""
    if estado == S.RECHAZADA:
        return con_perdida(ETAPAS_SOLICITUD, 1, "Rechazada")
    if estado == S.CANCELADA:
        return con_perdida(ETAPAS_SOLICITUD, 1, "Cancelada")
    lista = etapas(ETAPAS_SOLICITUD, INDICE_SOLICITUD[estado])
    if estado == S.EN_COTIZACION:
        lista[0] = Etapa("En cotización", "actual")
    elif estado == S.ORDENADA:
        lista[2] = Etapa("Ordenada", "actual")
    return lista


def _piezas(total) -> str:
    return f"{cantidad(total)} {'pieza' if total == 1 else 'piezas'}"


def _enlace(url, texto):
    return format_html('<a href="{}">{}</a>', url, texto) if url else texto


def ficha_oc(usuario, orden, *, estado: str, tono: str, nombre_estado: str, vencida: bool, pedido, llegado, para: str,
             registros, recepciones, solicitudes) -> dict:  # fmt: skip
    from .vistas_solicitudes import tono as tono_solicitud

    ficha = orden.coebsa
    abierta = estado not in ("recibida", "cancelada")
    entrega = Clave("Entrega estimada", fecha_corta(orden.fecha_esperada) if orden.fecha_esperada else "Sin fecha",
                    nota=fecha_con_urgencia(orden.fecha_esperada) if abierta and orden.fecha_esperada else None,
                    tono="error" if vencida else None)  # fmt: skip
    claves = [
        Clave("Proveedor", _enlace(url_segura("catalogos:proveedor_detalle", orden.proveedor_id), orden.proveedor.nombre)
              if puede_accion(usuario, "proveedores", "ver") else orden.proveedor.nombre),
        *([Clave("Total", monto(orden.total, orden.moneda), nota=orden.moneda if orden.moneda != "MXN" else None)]
          if ve_costos_de_compra(usuario) else []),
        entrega,
        Clave("Recibido", f"{cantidad(llegado)} de {cantidad(pedido)}",
              tono="bien" if pedido and llegado >= pedido else None),
        Clave("Para", para),
    ]  # fmt: skip
    condiciones = ficha.condiciones_pago or orden.get_condicion_display()
    cab = Cabecera(
        titulo=orden.folio, subtitulo=" · ".join(filter(None, [ficha.razon_social.nombre_corto, condiciones])),
        estado=nombre_estado, estado_tono=tono_dm(tono), icono=icono("building"), claves=claves, nivel=1,
        etapas=etapas_de_oc(estado, enviada=orden.enviada_el is not None),
    )  # fmt: skip
    from djangom.compras.models import Estado

    from .vistas_ordenes import TONOS

    eventos = eventos_de_historial(registros, tonos_dm({Estado(e).label: TONOS[e] for e in Estado.values}))
    rel_rec = []
    for r in recepciones:
        partidas = len(r.partidas.all())
        detalle = f"{partidas} {'partida' if partidas == 1 else 'partidas'}"
        extra = r.coebsa
        detalle = " · ".join(filter(None, [
            detalle, extra.get_medio_display(), extra.folio_guia and f"guía {extra.folio_guia}",
            extra.factura_proveedor and f"factura {extra.factura_proveedor}",
            extra.folio_fiscal and f"folio fiscal {extra.folio_fiscal}", r.notas,
        ]))  # fmt: skip
        # La hora de captura ordena la recepción entre los cambios del mismo día; si se fechó otro día, manda la fecha.
        momento = r.creado if timezone.localtime(r.creado).date() == r.fecha else r.fecha
        eventos.append(Evento(momento, f"Recepción {r.numero}" + ("" if r.vigente else " (revertida)"), detalle,
                              icono("download"), "bien" if r.vigente else "neutro", nombre(r.creado_por) or None))  # fmt: skip
        rel_rec.append((f"Recepción {r.numero}", None, "bien" if r.vigente else "neutro",
                        "Registrada" if r.vigente else "Revertida", f"{fecha_corta(r.fecha)} · {detalle}"[:160]))  # fmt: skip
    rel = [Relacionado("Recepciones", rel_rec, icono("download"), vacio="Todavía no llega nada de esta orden.")]
    rel.append(Relacionado("Solicitudes que cubre", [
        (s.folio, reverse("compras:solicitud_detalle", args=[s.pk]), tono_dm(tono_solicitud(s.estado)),
         s.get_estado_display(), None) for s in solicitudes], icono("tareas"), vacio="No viene de una solicitud."))  # fmt: skip
    if ficha.orden_trabajo_id and puede_accion(usuario, "ordenes_trabajo", "ver"):
        from operacion.vistas_ot import TONO_ESTADO

        ot = ficha.orden_trabajo
        rel.append(Relacionado("Orden de trabajo", [(ot.folio, url_segura("operacion:ot_detalle", ot.pk) or None,
                               tono_dm(TONO_ESTADO.get(ot.estado)), ot.get_estado_display(), None)], icono("tareas")))  # fmt: skip
    if ficha.cotizacion_id and puede_accion(usuario, "cotizaciones", "ver"):
        rel.append(Relacionado("Cotización al cliente", [(ficha.cotizacion.folio,
                               url_segura("comercial:cotizacion_detalle", ficha.cotizacion_id) or None, None, None, None)],
                               icono("documento")))  # fmt: skip
    return {"cab": cab, "eventos": eventos, "relacionados": rel}


def ficha_solicitud(usuario, s, *, tono: str, dias: int, para: str, partidas, ordenes, registros) -> dict:
    if s.cliente_id:
        para = _enlace(url_segura("catalogos:cliente_detalle", s.cliente_id), s.cliente.nombre)
    n = len(partidas)
    claves = [
        Clave("Para", para),
        Clave("Solicitó", nombre(s.solicitante) or "—"),
        Clave("Fecha", fecha_corta(s.fecha), nota=f"Hace {dias} {'día' if dias == 1 else 'días'}" if dias else "Hoy"),
        Clave("Partidas", f"{n}", nota=_piezas(sum((p.cantidad for p in partidas), 0)) if n else None),
        Clave("Proveedor sugerido", s.proveedor_sugerido.nombre if s.proveedor_sugerido_id else "Sin sugerencia"),
    ]  # fmt: skip
    sub = [s.get_origen_display(), s.razon_social.nombre_corto]
    if s.urgencia == "urgente":
        sub.insert(0, "Urgente")
    cab = Cabecera(titulo=s.folio, subtitulo=" · ".join(sub), estado=s.get_estado_display(), estado_tono=tono_dm(tono),
                   icono=icono("tareas"), claves=claves, etapas=etapas_de_solicitud(s.estado), nivel=1)  # fmt: skip
    from .vistas_ordenes import TONOS

    rel = [Relacionado("Órdenes de compra", [
        (o.folio, reverse("compras:orden_detalle", args=[o.pk]), tono_dm(TONOS.get(o.estado)), o.get_estado_display(),
         o.proveedor.nombre) for o in ordenes], icono("building"), vacio="Todavía no está en una orden de compra.")]  # fmt: skip
    if s.orden_trabajo_id and puede_accion(usuario, "ordenes_trabajo", "ver"):
        from operacion.vistas_ot import TONO_ESTADO

        ot = s.orden_trabajo
        rel.append(Relacionado("Orden de trabajo", [(ot.folio, url_segura("operacion:ot_detalle", ot.pk) or None,
                               tono_dm(TONO_ESTADO.get(ot.estado)), ot.get_estado_display(), None)], icono("tareas")))  # fmt: skip
    if s.cotizacion_id and puede_accion(usuario, "cotizaciones", "ver"):
        rel.append(Relacionado("Cotización", [(s.cotizacion.folio, url_segura("comercial:cotizacion_detalle", s.cotizacion_id)
                               or None, None, None, None)], icono("documento")))  # fmt: skip
    tonos = {S(e).label: t for e, t in {S.RECIBIDA: "bien", S.SURTIDA: "bien", S.RECHAZADA: "error"}.items()}
    return {"cab": cab, "eventos": eventos_de_historial(registros, tonos), "relacionados": rel}
