"""Ficha de registro (djangom.ui.registro) del costo de una venta. `etapas_de_costo` es pura: se prueba sin base."""

from django.utils.html import format_html
from djangom.formato import cantidad, dinero, fecha_corta
from djangom.ui.registro import Cabecera, Clave, Etapa, Relacionado, eventos_de_historial

from nucleo.roles import puede_accion
from operacion.fichas import con_perdida, etapas, icono, monto, nombre, url_segura

from .models import EstadoRevision

ETAPAS_COSTO = ["Pendiente", "En revisión", "Confirmado", "Cobrado"]
INDICE_COSTO = {EstadoRevision.PENDIENTE: 0, EstadoRevision.EN_REVISION: 1, EstadoRevision.CONFIRMADO: 2}


def etapas_de_costo(estado_revision: str, *, cobrada: bool, cancelada: bool = False) -> list[Etapa]:
    """Pendiente → En revisión → Confirmado → Cobrado. Una venta por remisión puede cobrarse antes de confirmar: el
    cobro queda hecho y la revisión sigue en curso. Cancelada (la reemplazó otra versión), perdida."""
    if cancelada:
        return con_perdida(ETAPAS_COSTO, 1, "Cancelada")
    lista = etapas(ETAPAS_COSTO, 4 if cobrada and estado_revision == EstadoRevision.CONFIRMADO
                   else INDICE_COSTO[estado_revision])  # fmt: skip
    if cobrada:
        lista[3] = Etapa("Cobrado", "hecho")
    return lista


def siguiente_costo(*, puede_confirmar: bool, puede_cobrar: bool) -> str:
    return "confirmar" if puede_confirmar else ("cobrar" if puede_cobrar else "")


def clave_cobro(costo, estado, ultimo_cobro) -> Clave:
    """El cobro en la cabecera de la ficha: la fecha si ya está cobrado; si no, lo que falta."""
    m = costo.moneda
    if estado.cobrada:
        return Clave("Cobro", fecha_corta(ultimo_cobro or costo.cobrada_en), tono="bien", nota="Cobrado")
    if estado.parcial:
        return Clave("Saldo por cobrar", monto(estado.saldo, m), tono="aviso", nota=f"Cobrado {dinero(estado.pagado, m)}")
    return Clave("Cobro", "Pendiente", nota=f"Por cobrar {dinero(estado.total, m)}")


def ficha_costo(usuario, costo, *, registros, utilidad_estimada, margen_estimado, margen_real, cobro, ultimo_cobro) -> dict:
    url_cliente = url_segura("catalogos:cliente_detalle", costo.cliente_id)
    cliente = format_html('<a href="{}">{}</a>', url_cliente, costo.cliente.nombre) if url_cliente else costo.cliente.nombre
    m = costo.moneda
    if costo.costo_real is not None:
        costo_clave = Clave("Costo real", monto(costo.costo_real, m), nota=f"Al cierre {dinero(costo.costo_estimado, m)}")
        utilidad = Clave("Utilidad real", monto(costo.utilidad_real, m),
                         nota=f"Margen {cantidad(margen_real)} %" if margen_real is not None else None,
                         tono="error" if costo.utilidad_real is not None and costo.utilidad_real < 0 else None)
    else:
        costo_clave = Clave("Costo estimado", monto(costo.costo_estimado, m), nota="Real sin confirmar", tono="aviso")
        utilidad = Clave("Utilidad estimada", monto(utilidad_estimada, m),
                         nota=f"Margen {cantidad(margen_estimado)} %" if margen_estimado is not None else None)
    claves = [
        Clave("Cliente", cliente),
        Clave("Ingreso sin IVA", monto(costo.ingreso, m), nota=f"Tipo de cambio {cantidad(costo.tipo_cambio)}" if m != "MXN" else None),
        costo_clave, utilidad,
        clave_cobro(costo, cobro, ultimo_cobro),
    ]  # fmt: skip
    confirmado = costo.estado_revision == EstadoRevision.CONFIRMADO
    sub = " · ".join(filter(None, [nombre(costo.vendedor), costo.razon_social.nombre_corto, fecha_corta(costo.fecha)]))
    cab = Cabecera(
        titulo=costo.documento_folio, subtitulo=sub,
        estado="Cobrado" if confirmado and cobro.cobrada else costo.get_estado_revision_display(),
        estado_tono="bien" if confirmado else "aviso", icono=icono("reportes"), claves=claves, nivel=1,
        etapas=etapas_de_costo(costo.estado_revision, cobrada=cobro.cobrada,
                               cancelada=costo.cancelada_en is not None),
    )  # fmt: skip
    rel = []
    if costo.cotizacion_id and puede_accion(usuario, "cotizaciones", "ver"):
        rel.append(Relacionado("Venta", [(costo.cotizacion.folio, url_segura("comercial:cotizacion_detalle",
                               costo.cotizacion_id) or None, None, "Cotización", None)], icono("documento")))  # fmt: skip
    elif costo.remision_id and puede_accion(usuario, "remisiones", "ver"):
        from operacion.fichas import tono_dm
        from operacion.vistas_remisiones import TONO_ESTADO

        r = costo.remision
        rel.append(Relacionado("Venta", [(r.folio, url_segura("operacion:remision_detalle", r.pk) or None,
                               tono_dm(TONO_ESTADO[r.estado]), r.get_estado_display(), "Remisión sin cotización")],
                               icono("file")))  # fmt: skip
    tonos = {EstadoRevision.CONFIRMADO.label: "bien"}
    return {"cab": cab, "eventos": eventos_de_historial(registros, tonos), "relacionados": rel}
