"""Los recursos de referencia, cada uno opcional: `DJANGOM["PORTAL_RECURSOS"] = ("ventas", "solicitudes")`.

Costos, márgenes, notas internas y vendedor de una venta no salen: no están en la lista. Las cifras vienen de
`djangom.pagos.saldos`, nunca se recalculan aquí. Las importaciones van dentro porque ventas y pagos son opcionales.
"""

from django.core.exceptions import ImproperlyConfigured

from djangom.formato import dinero, fecha_corta, fecha_hora

from .recursos import de_clave, registrar_recurso


def _ventas() -> None:
    from django.apps import apps

    from djangom.ventas.models import Estado, Venta

    def total(venta):
        return dinero(venta.total, venta.moneda)

    def acotar(qs, contactos):
        return qs.filter(cliente__in=contactos).exclude(estado=Estado.BORRADOR).order_by("-fecha", "-pk")

    def conceptos(venta):
        return "; ".join(f"{p.cantidad.normalize():f} x {p.descripcion}" for p in venta.partidas.all())

    campos = [("Folio", lambda v: v.folio_pedido or v.folio), ("Estado", "get_estado_display"),
              ("Fecha", lambda v: fecha_corta(v.fecha)), ("Total", total)]  # fmt: skip
    if apps.is_installed("djangom.pagos"):
        from djangom.pagos import saldos

        campos.append(("Saldo", lambda v: dinero(saldos.saldo_de(v), v.moneda)))
    registrar_recurso(
        "ventas", "Ventas", modelo=Venta, campos=campos, campos_detalle=[*campos, ("Conceptos", conceptos)],
        acotar=acotar, campo_fecha="fecha", orden=10,
    )  # fmt: skip


def _estado_cuenta() -> None:
    from djangom.contactos.models import Contacto
    from djangom.pagos import saldos
    from djangom.pagos.models import Direccion

    def filas(contacto: Contacto):
        return [
            {"moneda": c["moneda"], "por_cobrar": dinero(c["saldo"].por_cobrar, c["moneda"]),
             "a_favor": dinero(c["saldo"].a_favor, c["moneda"]), "vencido": dinero(c["saldo"].vencido, c["moneda"]),
             "neto": dinero(c["saldo"].neto, c["moneda"])}
            for c in saldos.cuentas_de(contacto) if c["direccion"] == Direccion.COBRO
        ]  # fmt: skip

    registrar_recurso(
        "estado_cuenta", "Estado de cuenta", filas=filas, orden=20,
        campos=[("Moneda", "moneda"), ("Por pagar", "por_cobrar"), ("A favor", "a_favor"), ("Vencido", "vencido"),
                ("Saldo", "neto")],
    )  # fmt: skip


def _documentos() -> None:
    from .models import RevisionDocumento

    registrar_recurso(
        "documentos", "Documentos", modelo=RevisionDocumento, pantalla="djangom_portal:documentos", orden=30,
        acotar=lambda qs, contactos: qs.filter(contacto__in=contactos).select_related("adjunto", "adjunto__tipo"),
        campos=[("Archivo", lambda r: r.adjunto.nombre), ("Documento", lambda r: r.adjunto.tipo or ""),
                ("Estado", "get_estatus_display"), ("Motivo", "motivo")],
    )  # fmt: skip


def _solicitudes() -> None:
    from .models import Solicitud

    campos = [("Asunto", "asunto"), ("Estado", "get_estado_display"), ("Fecha", lambda s: fecha_hora(s.creada))]
    registrar_recurso(
        "solicitudes", "Solicitudes", modelo=Solicitud, pantalla="djangom_portal:solicitudes", orden=40,
        acotar=lambda qs, contactos: qs.filter(contacto__in=contactos), campo_fecha="creada", campos=campos,
        campos_detalle=[*campos, ("Detalle", "detalle"), ("Respuesta", "respuesta")],
    )  # fmt: skip


_DISPONIBLES = {"ventas": _ventas, "estado_cuenta": _estado_cuenta, "documentos": _documentos, "solicitudes": _solicitudes}


def activar(*nombres: str) -> None:
    for nombre in nombres:
        if nombre not in _DISPONIBLES:
            raise ImproperlyConfigured(f"PORTAL_RECURSOS: {nombre!r} no existe ({', '.join(_DISPONIBLES)}).")
        if de_clave(nombre) is None:
            _DISPONIBLES[nombre]()
