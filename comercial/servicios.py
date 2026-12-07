"""Escrituras de comercial: cotizaciones (sobre djangom.ventas), versiones, conversión a remisión/OT/apartados/compra,
oportunidades (sobre djangom.embudo) y levantamientos.

La cotización es una Venta de djangoM más `Cotizacion`; los montos los calcula djangom.ventas con djangom.impuestos.
Cada función abre su transacción y deja bitácora; el estado de la Venta acompaña al de la cotización:
enviada -> ventas.enviar, borrador -> ventas.reabrir, aceptada -> ventas.aceptar, perdida/rechazada/cancelada/
reemplazada -> ventas.cancelar.
"""

import secrets
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.documentos.servicios import aplicar_montos
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Oportunidad
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Estado as EstadoVenta
from djangom.ventas.models import PartidaVenta, Venta

from nucleo.folios import folio, folio_cotizacion
from nucleo.models import TerminosCondiciones
from nucleo.montos import fiscal_iva

from . import duplicadas, entregas
from . import servicios_crm as crm
from .models import (
    POR_CONVERTIR,
    UNIDADES_SAT,
    Componente,
    ComponentePaquete,
    Cotizacion,
    EstadoCotizacion,
    EstadoLevantamiento,
    Levantamiento,
    PaqueteComponentes,
    PartidaCotizacion,
    TipoPartida,
    UnidadMedida,
)

# El CRM vive en servicios_crm; quienes escriben comercial siguen entrando por este módulo.
from .servicios_crm import (  # noqa: F401
    CAMPOS_FICHA,
    crear_oportunidad,
    editar_oportunidad,
    eliminar_etapa,
    eliminar_motivo_perdida,
    eliminar_proxima_accion,
    eliminar_resultado,
    guardar_etapa,
    guardar_motivo_perdida,
    guardar_proxima_accion,
    guardar_resultado,
    ligar_cotizacion,
    registrar_seguimiento,
)

E, L = EstadoCotizacion, EstadoLevantamiento
CERO = Decimal("0")
CAMPOS_VENTA = ("cliente", "direccion_entrega", "vendedor", "moneda", "tipo_cambio", "condicion", "dias_credito",
                "fecha", "notas", "notas_internas")  # fmt: skip
CAMPOS_COTIZACION = ("persona", "atencion_a", "vigencia_dias", "descuento_porcentaje", "tiempo_entrega",
                     "condiciones_pago", "lugar_entrega", "terminos", "terminos_texto", "levantamiento", "oc_cliente",
                     "etiquetas", "aplica_iva", "tasa_iva")  # fmt: skip
CAMPOS_COMPONENTE = ("producto", "descripcion", "cantidad", "costo_unitario", "moneda", "requiere_compra", "marca",
                     "tipo", "tiempo_entrega", "imagen", "notas")  # fmt: skip
# Los frecuentes no llevan marca propia (sale del producto) ni foto propia.
SOLO_DE_PIEZA = ("marca", "imagen")
CENTAVO = Decimal("0.01")


def costo_de_producto(producto) -> tuple[Decimal, str] | None:
    """El costo ya registrado del producto y su moneda: el último costo de su ficha (en la moneda en que se compró) o,
    sin él, el costo de referencia del catálogo (pesos). None si no tiene ninguno."""
    if producto is None:
        return None
    ficha = getattr(producto, "ficha", None)
    if ficha is not None and ficha.costo_ultimo:
        return ficha.costo_ultimo, ficha.moneda_costo
    if producto.costo:
        return producto.costo, producto.moneda
    return None


def _estado(objeto, usuario, destino, nota="", **extra) -> None:
    antes = foto(objeto, ["estado"])
    objeto.estado = destino
    for campo, valor in extra.items():
        setattr(objeto, campo, valor)
    objeto.save()
    registrar(objeto, usuario, Evento.ESTADO, cambios_entre(antes, objeto, ["estado"]), nota, estado="estado")


def _bloquear(cotizacion) -> Cotizacion:
    return Cotizacion.objects.select_for_update(of=("self",)).select_related("venta", "razon_social").get(pk=cotizacion.pk)


# Cotizaciones


def _marca_de(producto) -> str:
    ficha = getattr(producto, "ficha", None) if producto is not None else None
    return ficha.marca.nombre if ficha is not None and ficha.marca_id else ""


def _familia_de(producto) -> str:
    """La familia del producto (clave de nucleo.Familia), que la partida copia al capturar como copia la marca."""
    ficha = getattr(producto, "ficha", None) if producto is not None else None
    return ficha.familia if ficha is not None else ""


def _marca_de_piezas(piezas) -> str:
    """Partida sin marca propia, como un equipo armado: la de su primera pieza que tenga, en el orden del acoplamiento."""
    for pieza in piezas:
        if marca := pieza.get("marca") or _marca_de(pieza.get("producto")):
            return marca
    return ""


def _margen_a_guardar(p: dict) -> Decimal | None:
    """El margen que queda en la partida: el capturado o, sin él, el que le toca por su producto o sus piezas."""
    margen = p.get("margen_porcentaje")
    if margen in (None, ""):
        margen = margen_por_defecto(p.get("producto"), p.get("componentes", []))
    return None if margen in (None, "") else Decimal(margen)


def _marca_de_partida_nueva(p: dict, partida) -> str:
    """La marca con que se guarda una partida: la capturada, salvo en un acoplamiento (con piezas o de tipo equipo),
    donde la marca va en cada producto y la partida toma la de su primera pieza que la tenga."""
    es_acoplamiento = bool(p.get("componentes")) or p.get("tipo") == TipoPartida.EQUIPO
    propia = "" if es_acoplamiento else (p.get("marca") or "")
    return propia or _marca_de(partida.producto) or _marca_de_piezas(p.get("componentes", []))


def marca_de_partida(partida) -> str:
    """La marca que le toca a una partida guardada sin ella."""
    piezas = [{"marca": c.marca, "producto": c.producto} for c in partida.componentes.select_related("producto")]
    return _marca_de(partida.producto) or _marca_de_piezas(piezas)


def margen_por_defecto(producto, piezas=()) -> Decimal | None:
    """El margen (%) que le toca a una partida sin uno propio: el sugerido de su producto o, en un acoplamiento, el del
    primer producto de sus piezas que lo tenga."""
    for candidato in (producto, *(c.get("producto") if isinstance(c, dict) else c.producto for c in piezas)):
        ficha = getattr(candidato, "ficha", None) if candidato is not None else None
        if ficha is not None and ficha.margen_sugerido:
            return ficha.margen_sugerido
    return None


def con_margen(costo: Decimal, margen) -> Decimal:
    """Costo más su margen (%): el precio de venta sugerido, a centavos."""
    return (costo * (1 + Decimal(margen or 0) / 100)).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def precio_de_acoplamiento(piezas, moneda: str, tipo_cambio, margen=None) -> Decimal | None:
    """El precio por unidad que sugiere el acoplamiento de una partida: la suma de sus piezas con el margen, si lo hay,
    en la moneda de la cotización y a centavos. None sin piezas o sin tipo de cambio para sumarlas."""
    if not piezas:
        return None
    costo = costo_de_piezas(piezas, moneda, tipo_cambio)
    return None if costo is None else con_margen(costo, margen)


def con_precio_de_acoplamiento(partidas: list[dict], moneda: str, tipo_cambio) -> list[dict]:
    """Copia de `partidas` donde la que lleva acoplamiento y no tiene precio escrito (vacío, o el que puso el sistema:
    `precio_automatico`) toma la suma de sus piezas; la marca `precio_automatico` dice si el precio es ese."""
    from nucleo.montos import tipo_cambio_de

    tc = tipo_cambio or tipo_cambio_de(moneda)
    salida = []
    for p in partidas:
        p = dict(p)
        if p.get("componentes") and (p.get("precio_unitario") in (None, "") or p.get("precio_automatico")):
            margen = p.get("margen_porcentaje")
            if margen in (None, ""):
                margen = margen_por_defecto(p.get("producto"), p["componentes"])
            suma = precio_de_acoplamiento(p["componentes"], moneda, tc, margen)
            if suma is not None:
                p["precio_unitario"], p["precio_automatico"] = suma, True
                salida.append(p)
                continue
        sin_catalogo = p.get("tipo") == TipoPartida.EQUIPO or p.get("producto") is None
        if sin_catalogo and p.get("precio_unitario") in (None, "") and not p.get("componentes"):
            # Un acoplamiento o una descripción libre recién creados todavía no tienen piezas (se capturan en su
            # pantalla): no se pide precio, queda en cero y toma la suma, con su margen, al guardar el acoplamiento.
            p["precio_unitario"], p["precio_automatico"] = CERO, True
        else:
            p["precio_automatico"] = False
        salida.append(p)
    return salida


def _datos_partidas(partidas, descuento_porcentaje) -> list:
    """Las partidas COEBSA como las recibe djangom.ventas; el descuento global va a cada partida (hueco 2)."""
    return [
        ventas.DatosPartida(
            producto=p.get("producto"), descripcion=p.get("descripcion", ""), cantidad=Decimal(p["cantidad"]),
            precio_unitario=None if p.get("precio_unitario") is None else Decimal(p["precio_unitario"]),
            descuento_porcentaje=descuento_porcentaje or CERO,
        )
        for p in partidas
    ]  # fmt: skip


def _fiscal(aplica_iva, tasa_iva) -> dict:
    try:
        return fiscal_iva(aplica_iva, tasa_iva)
    except ValidationError as error:
        raise ValidationError({"tasa_iva": error.messages}) from None


def _con_iva_de(preparadas, fiscal) -> None:
    """El IVA de la cotización es parejo (spec 1-comercial: switch `aplica_iva` y un solo porcentaje): djangom.ventas
    copia la configuración fiscal de cada producto y aquí se reemplaza por la del documento antes de calcular."""
    for partida in preparadas:
        partida.fiscal = dict(fiscal)


def _guardar(cotizacion, usuario, *, partidas, datos, razon_social=None, folio_dado=None, padre=None, oportunidad=None,
             copia_de=None, abrir_oportunidad=True) -> Cotizacion:  # fmt: skip
    datos = dict(datos or {})
    venta_datos = {k: datos.pop(k) for k in list(datos) if k in CAMPOS_VENTA}
    nueva = cotizacion is None
    if nueva:
        if razon_social is None:
            raise ValidationError({"razon_social": "Elige la razón social emisora."})
        cotizacion = Cotizacion(razon_social=razon_social, padre=padre, version=padre.version + 1 if padre else 1)
        venta = None
    else:
        cotizacion = _bloquear(cotizacion)
        if not cotizacion.editable:
            raise ValidationError("Solo se edita una cotización en borrador: regrésala a borrador o saca una versión.")
        venta = cotizacion.venta
    for campo, valor in datos.items():
        if campo not in CAMPOS_COTIZACION:
            raise ValueError(f"La cotización no escribe «{campo}».")
        setattr(cotizacion, campo, valor)
    fecha = venta_datos.get("fecha") or (venta.fecha if venta else timezone.localdate())
    # La vigencia corre desde la fecha de la cotización (el original la contaba desde hoy, defecto 16).
    venta_datos["vigencia"] = fecha + timedelta(days=cotizacion.vigencia_dias)
    if not cotizacion.terminos_texto and (machote := TerminosCondiciones.de(cotizacion.razon_social)):
        cotizacion.terminos, cotizacion.terminos_texto = machote, machote.texto
    fiscal = _fiscal(cotizacion.aplica_iva, cotizacion.tasa_iva)
    moneda = venta_datos.get("moneda") or (venta.moneda if venta else "MXN")
    partidas = con_precio_de_acoplamiento(partidas, moneda, venta_datos.get("tipo_cambio") or (venta.tipo_cambio if venta else None))
    lineas = _datos_partidas(partidas, cotizacion.descuento_porcentaje)
    venta = ventas.guardar_borrador(venta, usuario, venta_datos, lineas)
    guardadas = list(venta.partidas.all())
    _con_iva_de(guardadas, fiscal)
    PartidaVenta.objects.bulk_update(guardadas, ["fiscal"])
    ventas.recalcular(venta)
    cotizacion.venta = venta
    if nueva:
        cotizacion.folio = folio_dado or folio_cotizacion(venta.fecha)
    cotizacion.save()
    guardadas = list(venta.partidas.select_related("producto").order_by("orden", "pk"))
    calculados = entregas.plazos([(g.producto, g.cantidad) for g in guardadas], cotizacion.razon_social)
    for partida, p, plazo in zip(guardadas, partidas, calculados, strict=True):
        tipo = p.get("tipo") or (TipoPartida.CATALOGO if partida.producto_id else TipoPartida.LIBRE)
        entrega = (p.get("tiempo_entrega") or "").strip()
        automatica = bool(p.get("entrega_automatica")) or not entrega
        PartidaCotizacion.objects.create(
            partida=partida, tipo=tipo,
            marca=_marca_de_partida_nueva(p, partida),
            unidad=p.get("unidad") or "",
            familia=p.get("familia") or _familia_de(partida.producto),
            tiempo_entrega=plazo.entrega if automatica else entrega, entrega_automatica=automatica,
            precio_automatico=bool(p.get("precio_automatico")),
            margen_porcentaje=_margen_a_guardar(p),
            notas_internas=p.get("notas_internas", ""),
            observaciones=p.get("observaciones", ""), datos_tecnicos=p.get("datos_tecnicos") or {},
            imagen=p.get("imagen") or "",
        )  # fmt: skip
        if p.get("unidad"):
            # La unidad elegida manda sobre la copia del producto (djangom.ventas la copia solo al capturar).
            PartidaVenta.objects.filter(pk=partida.pk).update(
                unidad=UNIDADES_SAT[p["unidad"]], unidad_texto=UnidadMedida(p["unidad"]).label.lower())
        for orden, c in enumerate(p.get("componentes", []), start=1):
            Componente.objects.create(partida=partida, orden=orden, **{k: v for k, v in c.items() if k in CAMPOS_COMPONENTE})
    if nueva:
        registrar(cotizacion, usuario, Evento.CREADO, nota=f"Cotización {cotizacion.folio}")
    crm.al_guardar(cotizacion, usuario, nueva=nueva, elegida=oportunidad, copia_de=copia_de, crear=abrir_oportunidad)
    duplicadas.revisar(cotizacion)
    return cotizacion


def guardar_cotizacion(cotizacion: Cotizacion | None, usuario, *, partidas: list[dict], datos: dict | None = None,
                       razon_social=None, oportunidad=None, abrir_oportunidad=True) -> Cotizacion:  # fmt: skip
    """Alta (cotizacion None, con razon_social y datos["cliente"]) o corrección de un borrador. `datos` mezcla campos de
    la venta (CAMPOS_VENTA) y de la cotización (CAMPOS_COTIZACION). `partidas`: dicts con producto o descripción,
    cantidad, precio_unitario (sin él, el del catálogo), tipo, marca, familia, tiempo_entrega (vacío o con entrega_automatica,
    lo calcula comercial.entregas), notas_internas, componentes e imagen (archivo subido o el nombre de uno ya guardado;
    vacía, sin foto). `oportunidad`: pk de la oportunidad desde la que se cotiza; sin ella, la cotización crea la suya
    (servicios_crm.al_guardar). `abrir_oportunidad` False (autoguardado): se liga a una que ya exista, pero no abre una
    nueva."""
    with transaction.atomic():
        return _guardar(cotizacion, usuario, partidas=partidas, datos=datos, razon_social=razon_social,
                        oportunidad=oportunidad, abrir_oportunidad=abrir_oportunidad)  # fmt: skip


def eliminar_borrador(cotizacion: Cotizacion, usuario) -> None:
    """Borra un borrador que nunca salió de ahí (el que el autoguardado dejó sin «Guardar cotización»), con sus partidas
    y la oportunidad que nació sola de él si nadie más la usa. Una versión o una cotización ya enviada no se borra."""
    from django.db.models import ProtectedError

    with transaction.atomic():
        cot = _bloquear(cotizacion)
        if cot.estado != E.BORRADOR or cot.padre_id:
            raise ValidationError("Solo se elimina un borrador que no es versión de otra cotización.")
        oportunidad = crm.oportunidad_de(cot)
        if oportunidad is not None:
            otras = Cotizacion.objects.filter(oportunidad=oportunidad).exclude(pk=cot.pk).exists()
            if crm._es_automatica(oportunidad) and not otras and crm._sin_historia(oportunidad):
                oportunidad.delete()
            else:
                crm._soltar(oportunidad, cot, usuario)
        registrar(cot, usuario, Evento.BORRADO, nota=f"Borrador {cot.folio} eliminado")
        try:
            cot.venta.delete()
        except ProtectedError:
            raise ValidationError("Este borrador ya tiene documentos ligados y no se puede eliminar.") from None


def cambiar_estado(cotizacion: Cotizacion, usuario, destino: str, *, motivo: str = "", competidor: str = ""):
    """Transiciones válidas (models.TRANSICIONES). Aceptar es `convertir`; reemplazar, `nueva_version`."""
    from finanzas import servicios as finanzas

    if destino in (E.ACEPTADA, E.REEMPLAZADA):
        raise ValidationError("Para aceptar usa convertir; para reemplazar, nueva_version.")
    motivo = (motivo or "").strip()
    if destino in (E.PERDIDA, E.RECHAZADA, E.CANCELADA) and not motivo:
        raise ValidationError({"motivo": "Escribe el motivo."})
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        if not cotizacion.puede_pasar_a(destino):
            raise ValidationError(f"La cotización {cotizacion.folio} está {cotizacion.get_estado_display().lower()}: "
                                  f"no pasa a {E(destino).label.lower()}.")  # fmt: skip
        venta, extra = cotizacion.venta, {}
        if destino == E.ENVIADA:
            cotizacion.venta = ventas.enviar(venta, usuario)
        elif destino == E.BORRADOR:
            cotizacion.venta = ventas.reabrir(venta, usuario)
        elif destino == E.EN_SEGUIMIENTO:
            extra["seguimiento_desde"] = timezone.now()
        elif destino in (E.PERDIDA, E.RECHAZADA, E.CANCELADA):
            if venta.estado != EstadoVenta.CANCELADA:
                cotizacion.venta = ventas.cancelar(venta, usuario, motivo)
            if destino == E.PERDIDA:
                extra.update(motivo_perdida=motivo[:200], competidor=competidor[:120])
            if cotizacion.estado == E.ACEPTADA:
                finanzas.cancelar_costo(cotizacion, usuario, f"Cotización cancelada: {motivo}")
        _estado(cotizacion, usuario, destino, motivo, **extra)
    return cotizacion


def derivados(cotizacion: Cotizacion) -> dict:
    """Lo que nació de la cotización y sigue vivo: lo que se cancela al sacar una versión nueva y lo que no."""
    from abasto.models import POR_ATENDER
    from almacen.models import EstadoApartado
    from operacion.models import OT_ABIERTAS, REMISION_ACTIVA

    remisiones = cotizacion.remisiones.filter(estado__in=REMISION_ACTIVA)
    return {
        "remisiones": list(remisiones.filter(salida_confirmada_en__isnull=True)),
        "remisiones_entregadas": list(remisiones.filter(salida_confirmada_en__isnull=False)),
        "ordenes_trabajo": list(cotizacion.ordenes_trabajo.filter(estado__in=OT_ABIERTAS)),
        "apartados": list(cotizacion.apartados.filter(estado=EstadoApartado.ACTIVO, remision__isnull=True,
                                                      orden_trabajo__isnull=True)),
        "solicitudes_compra": list(cotizacion.solicitudes_compra.filter(estado__in=POR_ATENDER[:3])),
    }  # fmt: skip


def _partidas_de(venta: Venta) -> list[dict]:
    copia = []
    for p in venta.partidas.select_related("producto", "coebsa").prefetch_related("componentes"):
        ext = getattr(p, "coebsa", None)
        copia.append({
            "producto": p.producto, "descripcion": p.descripcion, "cantidad": p.cantidad,
            "precio_unitario": p.precio_unitario, "tipo": ext.tipo if ext else "", "marca": ext.marca if ext else "",
            "familia": ext.familia if ext else "", "unidad": ext.unidad if ext else "",
            "tiempo_entrega": ext.tiempo_entrega if ext else "", "entrega_automatica": ext.entrega_automatica if ext else False,
            "precio_automatico": ext.precio_automatico if ext else False,
            "margen_porcentaje": ext.margen_porcentaje if ext else None,
            "notas_internas": ext.notas_internas if ext else "",
            "observaciones": ext.observaciones if ext else "", "datos_tecnicos": ext.datos_tecnicos if ext else {},
            # La copia apunta al mismo archivo: nada borra fotos de partidas, así que compartirlo es seguro.
            "imagen": ext.imagen.name if ext and ext.imagen else "",
            "componentes": [{k: getattr(c, k) for k in CAMPOS_COMPONENTE} for c in p.componentes.all()],
        })  # fmt: skip
    return copia


def nueva_version(cotizacion: Cotizacion, usuario, *, confirmar: bool = False):
    """Sin confirmar: devuelve `derivados` (para el diálogo). Confirmada: crea `<folio base>-V<n>` en borrador con las
    mismas partidas; la anterior queda «reemplazada» (solo consulta) y se cancelan sus remisiones sin salida, OT
    abiertas, apartados y solicitudes sin orden; su costo de venta se cancela (la versión aceptada lo reactiva)."""
    from abasto import servicios as abasto
    from almacen import servicios as almacen
    from finanzas import servicios as finanzas
    from operacion import servicios as operacion

    if not confirmar:
        return derivados(cotizacion)
    with transaction.atomic():
        anterior = _bloquear(cotizacion)
        if not anterior.puede_pasar_a(E.REEMPLAZADA):
            raise ValidationError(f"La cotización {anterior.folio} está {anterior.get_estado_display().lower()}: "
                                  "no admite versión nueva.")  # fmt: skip
        venta = anterior.venta
        copiar = {k: getattr(venta, k) for k in CAMPOS_VENTA if k != "fecha"}
        copiar.update({k: getattr(anterior, k) for k in CAMPOS_COTIZACION})
        version = anterior.version + 1
        nueva = _guardar(
            None, usuario, partidas=_partidas_de(venta), datos=copiar, razon_social=anterior.razon_social,
            folio_dado=f"{anterior.folio_base}-V{version}", padre=anterior,
        )  # fmt: skip
        motivo = f"Reemplazada por {nueva.folio}"
        vivos = derivados(anterior)
        for remision in vivos["remisiones"]:
            operacion.cancelar_remision(remision, usuario, motivo)
        for ot in vivos["ordenes_trabajo"]:
            operacion.cancelar_ot(ot, usuario, motivo)
        for apartado in vivos["apartados"]:
            almacen.liberar(apartado, usuario, motivo)
        # Otra vez de la base: cancelar la OT ya canceló las solicitudes que pidió.
        for solicitud in derivados(anterior)["solicitudes_compra"]:
            abasto.cambiar_estado_solicitud(solicitud, usuario, "cancelada", motivo)
        if venta.estado != EstadoVenta.CANCELADA:
            ventas.cancelar(venta, usuario, motivo)
        finanzas.cancelar_costo(anterior, usuario, motivo)
        _estado(anterior, usuario, E.REEMPLAZADA, motivo, reemplazada_en=timezone.now())
        tipo_venta = ContentType.objects.get_for_model(Venta)
        for oportunidad in Oportunidad.objects.filter(documento_tipo=tipo_venta, documento_id=str(venta.pk)):
            embudo.enlazar_documento(oportunidad, usuario, nueva.venta)
    return nueva


ACCIONES = ("remision", "ot", "apartado", "compra", "ninguna")


def accion_sugerida(partida, razon_social=None) -> str:
    """La acción por defecto en el diálogo de conversión: OT si es libre o lleva acoplamiento; remisión si hay
    disponible en el almacén de `razon_social` (la de la cotización); si no, compra."""
    from almacen import servicios as almacen

    if partida.producto_id is None or partida.componentes.exists():
        return "ot"
    if almacen.disponible(partida.producto, razon_social) >= partida.cantidad:
        return "remision"
    return "compra"


def convertir(cotizacion: Cotizacion, usuario, *, oc_cliente: str, acciones: list[dict]) -> dict:
    """Acepta la cotización con la OC del cliente y, por partida, según `accion` ({partida, accion, cantidad}):
    remisión (una para todas las de remisión), OT (una, con un equipo y su material por partida), apartado para el
    cliente, compra (aparta lo disponible y pide el resto) o nada. Genera el costo de venta una sola vez."""
    from abasto import servicios as abasto
    from abasto.models import OrigenSolicitud
    from almacen import servicios as almacen
    from almacen.models import Origen
    from finanzas import servicios as finanzas
    from operacion import servicios as operacion

    oc_cliente = (oc_cliente or "").strip()
    if not oc_cliente:
        raise ValidationError({"oc_cliente": "Captura la OC del cliente."})
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        if cotizacion.estado not in POR_CONVERTIR or cotizacion.convertida_en:
            raise ValidationError("Envía primero esta versión; una cotización convertida o reemplazada no se convierte.")
        venta = cotizacion.venta
        partidas = {p.pk: p for p in venta.partidas.select_related("producto").prefetch_related("componentes")}
        plan = {a: [] for a in ACCIONES}
        for a in acciones:
            partida = partidas.get(getattr(a["partida"], "pk", a["partida"]))
            accion = a.get("accion", "ninguna")
            if partida is None or accion not in ACCIONES:
                raise ValidationError("Partida o acción no válida.")
            cantidad = Decimal(a.get("cantidad") or partida.cantidad)
            if accion != "ninguna" and cantidad <= 0:
                raise ValidationError(f"«{partida.descripcion[:60]}»: la cantidad debe ser mayor que cero.")
            if accion in ("remision", "apartado") and partida.producto_id is None:
                raise ValidationError(f"«{partida.descripcion[:60]}» no es del catálogo: no se remisiona ni se aparta.")
            plan[accion].append((partida, cantidad))
        venta = cotizacion.venta = ventas.aceptar(venta, usuario)
        _estado(cotizacion, usuario, E.ACEPTADA, f"OC {oc_cliente}", oc_cliente=oc_cliente,
                convertida_en=timezone.now())  # fmt: skip
        resultado = {"remision": None, "ordenes_trabajo": [], "apartados": [], "solicitudes_compra": []}
        comun = {"cliente": venta.cliente, "cotizacion": cotizacion, "oc_cliente": oc_cliente, "vendedor": venta.vendedor}
        if plan["remision"]:
            resultado["remision"] = operacion.guardar_remision(
                None, usuario, razon_social=cotizacion.razon_social,
                datos={**comun, "moneda": venta.moneda, "tipo_cambio": venta.tipo_cambio,
                       "direccion_entrega": venta.direccion_entrega, "aplica_iva": cotizacion.aplica_iva,
                       "tasa_iva": cotizacion.tasa_iva},
                partidas=[{"producto": p.producto, "codigo": p.codigo, "descripcion": p.descripcion, "cantidad": c,
                           "precio_unitario": p.precio_unitario, "partida_venta": p} for p, c in plan["remision"]],
            )  # fmt: skip
        if plan["ot"]:
            ot = operacion.crear_ot(
                usuario, razon_social=cotizacion.razon_social,
                datos={**comun, "descripcion": "\n".join(p.descripcion for p, _ in plan["ot"])},
                equipos=[{"bomba": p.descripcion[:160], "cantidad": max(int(c), 1)} for p, c in plan["ot"]],
            )  # fmt: skip
            por_comprar = []
            for (partida, cantidad), equipo in zip(plan["ot"], ot.equipos.order_by("orden"), strict=True):
                piezas = list(partida.componentes.all())
                for c in piezas:
                    material = operacion.agregar_material(ot, usuario, producto=c.producto, descripcion=c.descripcion,
                                                          cantidad=c.cantidad * cantidad, equipo=equipo,
                                                          componente=c)  # fmt: skip
                    if c.requiere_compra:
                        por_comprar.append(material)
                if not piezas and partida.producto_id:
                    operacion.agregar_material(ot, usuario, producto=partida.producto, cantidad=cantidad, equipo=equipo)
            if por_comprar and (solicitud := operacion.solicitar_compra_ot(ot, usuario, por_comprar, exigir=False)):
                resultado["solicitudes_compra"].append(solicitud)
            resultado["ordenes_trabajo"].append(ot)
        apartar = {"origen": Origen.COTIZACION, "razon_social": cotizacion.razon_social, "usuario": usuario,
                   "cliente": venta.cliente, "cotizacion": cotizacion}  # fmt: skip
        for partida, cantidad in plan["apartado"]:
            resultado["apartados"].append(almacen.apartar(partida.producto, cantidad, **apartar))
        pedir = []
        for partida, cantidad in plan["compra"]:
            hay = almacen.disponible(partida.producto, cotizacion.razon_social) if partida.producto_id else CERO
            ahora = min(max(hay, CERO), cantidad) if partida.producto and partida.producto.inventariable else CERO
            if ahora > 0:
                resultado["apartados"].append(almacen.apartar(partida.producto, ahora, **apartar))
            if cantidad - ahora > 0:
                pedir.append({"producto": partida.producto, "descripcion": partida.descripcion,
                              "cantidad": cantidad - ahora, "partida_venta": partida})  # fmt: skip
        if pedir:
            resultado["solicitudes_compra"].append(abasto.crear_solicitud(
                usuario, razon_social=cotizacion.razon_social, partidas=pedir, origen=OrigenSolicitud.COTIZACION,
                cliente=venta.cliente, cotizacion=cotizacion,
            ))  # fmt: skip
        finanzas.generar_costo_cotizacion(cotizacion, usuario)
        crm.al_aceptar(cotizacion, usuario)
    return resultado


# Pantallas de cotizaciones: vista previa, copia, acoplamientos y costo interno


def vista_previa(*, moneda: str, fecha, partidas: list[dict], descuento_porcentaje=CERO, aplica_iva=True,
                 tasa_iva=Decimal("16"), tipo_cambio=None):
    """(venta sin guardar con sus montos, partidas preparadas, documento calculado) sin guardar nada: el recálculo del editor en el servidor, con el
    mismo cálculo que guardar (djangom.ventas con djangom.impuestos). ValidationError con `partidas-<i>-<campo>`."""
    venta = Venta(moneda=moneda, fecha=fecha or timezone.localdate())
    partidas = con_precio_de_acoplamiento(partidas, moneda, tipo_cambio)
    preparadas = ventas.preparar(venta, _datos_partidas(partidas, descuento_porcentaje))
    _con_iva_de(preparadas, _fiscal(aplica_iva, tasa_iva))
    documento = ventas.calculo(preparadas, moneda)
    aplicar_montos(venta, preparadas, documento)
    return venta, preparadas, documento


def duplicar_cotizacion(cotizacion: Cotizacion, usuario) -> Cotizacion:
    """Copia en una cotización nueva: folio nuevo, versión 1, borrador, fecha de hoy y la misma vigencia en días; con
    sus partidas, acoplamientos, términos, descuento, moneda y tipo de cambio. La OC del cliente no se copia."""
    venta = cotizacion.venta
    datos = {k: getattr(venta, k) for k in CAMPOS_VENTA if k != "fecha"}
    datos.update({k: getattr(cotizacion, k) for k in CAMPOS_COTIZACION if k != "oc_cliente"})
    with transaction.atomic():
        copia = _guardar(None, usuario, partidas=_partidas_de(venta), datos=datos,
                         razon_social=cotizacion.razon_social, copia_de=cotizacion)  # fmt: skip
        registrar(copia, usuario, Evento.NOTA, nota=f"Copia de la cotización {cotizacion.folio}")
    return copia


def _componentes_validos(componentes: list[dict], modelo) -> list:
    piezas, errores = [], {}
    for i, c in enumerate(componentes):
        datos = {k: v for k, v in c.items() if k in CAMPOS_COMPONENTE and (modelo is Componente or k not in SOLO_DE_PIEZA)}
        if not (datos.get("descripcion") or "").strip() and datos.get("producto") is not None:
            datos["descripcion"] = datos["producto"].nombre
        pieza = modelo(orden=i + 1, **datos)
        try:
            pieza.full_clean(exclude=["partida", "paquete"])
        except ValidationError as error:
            for campo, mensajes in error.message_dict.items():
                errores[f"componentes-{i}-{campo}"] = mensajes
        piezas.append(pieza)
    if errores:
        raise ValidationError(errores)
    return piezas


def guardar_componentes(cotizacion: Cotizacion, usuario, partida, componentes: list[dict]) -> list[Componente]:
    """Reemplaza el acoplamiento (costo interno, no se imprime) de una partida de un borrador. `componentes`: dicts
    con producto, descripcion, cantidad, costo_unitario, moneda, requiere_compra, marca y notas."""
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        if not cotizacion.editable:
            raise ValidationError("Solo se edita una cotización en borrador: regrésala a borrador o saca una versión.")
        partida = cotizacion.venta.partidas.select_for_update().get(pk=getattr(partida, "pk", partida))
        piezas = _componentes_validos(componentes, Componente)
        previas = list(partida.componentes.select_related("producto"))
        antes = [str(c) for c in previas]
        marca_previa = _marca_de_piezas([{"marca": c.marca, "producto": c.producto} for c in previas])
        partida.componentes.all().delete()
        for pieza in piezas:
            pieza.partida = partida
            pieza.save()
        PartidaCotizacion.objects.filter(partida=partida, tipo=TipoPartida.CATALOGO).filter(
            partida__producto__isnull=True).update(tipo=TipoPartida.EQUIPO)  # fmt: skip
        # Solo la marca que salió de las piezas sigue a las piezas; la capturada en la partida se respeta.
        PartidaCotizacion.objects.filter(partida=partida, marca__in=["", marca_previa]).update(
            marca=marca_de_partida(partida))  # fmt: skip
        registrar(cotizacion, usuario, Evento.CAMPO,
                  {f"Acoplamiento de la partida {partida.orden}": ["; ".join(antes), "; ".join(map(str, piezas))]})  # fmt: skip
        _repreciar_por_acoplamiento(cotizacion, usuario, partida)
    return piezas


def _repreciar_por_acoplamiento(cotizacion: Cotizacion, usuario, partida) -> None:
    """Al cambiar el acoplamiento, la partida sin precio escrito (o cuyo precio ya era la suma) toma la suma nueva; la
    partida con precio propio no se toca. Quien llama ya tiene la cotización con candado."""
    ext, _ = PartidaCotizacion.objects.get_or_create(partida=partida)
    venta = cotizacion.venta
    piezas = list(partida.componentes.all())
    margen = ext.margen_porcentaje if ext.margen_porcentaje is not None else margen_por_defecto(partida.producto, piezas)
    suma = precio_de_acoplamiento(piezas, venta.moneda, venta.tipo_cambio or None, margen)
    if suma is None or not (ext.precio_automatico or partida.precio_unitario is None):
        return
    antes = partida.precio_unitario
    ext.precio_automatico = True
    ext.save(update_fields=["precio_automatico"])
    if antes != suma:
        partida.precio_unitario = suma
        partida.save(update_fields=["precio_unitario"])
        ventas.recalcular(venta)
        registrar(cotizacion, usuario, Evento.CAMPO,
                  {f"Precio de la partida {partida.orden}": [str(antes) if antes is not None else None, str(suma)]})  # fmt: skip


def guardar_ficha_tecnica(cotizacion: Cotizacion, usuario, partida, observaciones: str, datos: dict | None = None) -> None:
    """Las observaciones y los datos de la aplicación (fluido y operación) de una partida del borrador: se imprimen en la
    segunda hoja del PDF. `datos`, si se da, reemplaza los que la partida ya traía guardados."""
    observaciones = (observaciones or "").strip()
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        if not cotizacion.editable:
            raise ValidationError("Solo se edita una cotización en borrador: regrésala a borrador o saca una versión.")
        partida = cotizacion.venta.partidas.select_for_update().get(pk=getattr(partida, "pk", partida))
        ext, _ = PartidaCotizacion.objects.get_or_create(partida=partida)
        datos = ext.datos_tecnicos if datos is None else datos
        if ext.observaciones != observaciones or ext.datos_tecnicos != datos:
            registrar(cotizacion, usuario, Evento.CAMPO, {f"Ficha técnica de la partida {partida.orden}": [
                f"{len(ext.datos_tecnicos)} datos", f"{len(datos)} datos"]})  # fmt: skip
            ext.observaciones, ext.datos_tecnicos = observaciones, datos
            ext.save(update_fields=["observaciones", "datos_tecnicos"])


def completar_con_paquete(cotizacion: Cotizacion, usuario, partida, paquete: PaqueteComponentes) -> None:
    """Al cargar un acoplamiento frecuente en una partida, como en la plataforma original: la partida toma su nombre
    como descripción si la tenía vacía (o con el nombre de otro frecuente cargado antes) y su foto si no tenía una."""
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        if not cotizacion.editable:
            return
        partida = cotizacion.venta.partidas.select_for_update().get(pk=getattr(partida, "pk", partida))
        actual = (partida.descripcion or "").strip()
        if not actual or PaqueteComponentes.objects.filter(nombre=actual).exclude(pk=paquete.pk).exists():
            if actual != paquete.nombre:
                registrar(cotizacion, usuario, Evento.CAMPO,
                          {f"Descripción de la partida {partida.orden}": [actual, paquete.nombre]})  # fmt: skip
            partida.descripcion = paquete.nombre
            partida.save(update_fields=["descripcion"])
        if paquete.imagen:
            PartidaCotizacion.objects.filter(partida=partida, imagen="").update(imagen=paquete.imagen.name)


def guardar_paquete(usuario, *, nombre: str, componentes: list[dict], descripcion: str = "") -> PaqueteComponentes:
    """Guarda un acoplamiento frecuente. Con un nombre que ya existe, lo actualiza (reemplaza sus piezas)."""
    nombre = " ".join((nombre or "").split())
    if not nombre:
        raise ValidationError({"nombre": "Ponle nombre al acoplamiento frecuente."})
    if not componentes:
        raise ValidationError("El acoplamiento no tiene piezas.")
    with transaction.atomic():
        piezas = _componentes_validos(componentes, ComponentePaquete)
        paquete, nuevo = PaqueteComponentes.objects.select_for_update().get_or_create(
            nombre=nombre, defaults={"descripcion": descripcion, "creado_por": usuario})  # fmt: skip
        if not nuevo:
            paquete.componentes.all().delete()
            paquete.activo = True
            paquete.descripcion = descripcion or paquete.descripcion
            paquete.save(update_fields=["activo", "descripcion"])
        for pieza in piezas:
            pieza.paquete = paquete
            pieza.save()
        registrar(paquete, usuario, Evento.CREADO if nuevo else Evento.CAMPO, nota=f"{len(piezas)} piezas")
    return paquete


def _convertir_moneda(monto, de: str, a: str, tc_destino) -> Decimal | None:
    from nucleo.montos import a_mxn, tipo_cambio_de

    if de == a:
        return Decimal(monto)
    pesos = a_mxn(monto, de, tipo_cambio_de(de))
    if pesos is None:
        return None
    if a == "MXN":
        return pesos
    return pesos / Decimal(tc_destino) if tc_destino and Decimal(tc_destino) > 0 else None


def costo_de_piezas(piezas, moneda: str, tipo_cambio) -> Decimal | None:
    """Costo de una unidad de la partida: la suma de cantidad × costo de cada pieza de su acoplamiento, en `moneda`.
    `piezas`: dicts u objetos con cantidad, costo_unitario y moneda. None si falta un tipo de cambio."""
    total = CERO
    for c in piezas:
        dato = c.get if isinstance(c, dict) else lambda k, c=c: getattr(c, k)
        convertido = _convertir_moneda(
            Decimal(dato("cantidad")) * Decimal(dato("costo_unitario")), dato("moneda") or "MXN", moneda, tipo_cambio)
        if convertido is None:
            return None
        total += convertido
    return total


def partidas_bajo_costo(cotizacion: Cotizacion) -> list[tuple[int, object, Decimal, Decimal]]:
    """[(número de partida, partida, precio unitario, costo de sus componentes por unidad)] de las partidas con
    acoplamiento cuyo precio queda por debajo de lo que suman sus piezas (en la moneda de la cotización). Sin tipo de
    cambio para convertir una pieza, esa partida no se puede comparar y no entra."""
    venta = cotizacion.venta
    salida = []
    partidas = venta.partidas.prefetch_related("componentes").order_by("orden", "pk")
    for n, p in enumerate(partidas, start=1):
        piezas = list(p.componentes.all())
        if not piezas or p.precio_unitario is None:
            continue
        costo = costo_de_piezas(piezas, venta.moneda, venta.tipo_cambio)
        if costo is not None and p.precio_unitario < costo.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
            salida.append((n, p, p.precio_unitario, costo))
    return salida


def costo_estimado(cotizacion: Cotizacion) -> Decimal | None:
    """Costo interno en la moneda de la cotización: por partida, su acoplamiento (cantidad × costo, convertido) o,
    sin él, el costo de referencia del producto (pesos); por la cantidad de la partida. None si falta un tipo de
    cambio. No se imprime."""
    venta = cotizacion.venta
    total = CERO
    for p in venta.partidas.prefetch_related("componentes"):
        piezas = list(p.componentes.all())
        if piezas:
            unitario = costo_de_piezas(piezas, venta.moneda, venta.tipo_cambio)
            if unitario is None:
                return None
        elif p.costo_unitario is not None:
            unitario = _convertir_moneda(p.costo_unitario, "MXN", venta.moneda, venta.tipo_cambio)
            if unitario is None:
                return None
        else:
            continue
        total += unitario * p.cantidad
    return total.quantize(Decimal("0.01"))


# Levantamientos


def crear_levantamiento(usuario, *, razon_social, datos: dict | None = None) -> Levantamiento:
    """Se crea al guardar (el original creaba uno vacío al abrir la pantalla y dejaba borradores huérfanos)."""
    with transaction.atomic():
        levantamiento = Levantamiento(razon_social=razon_social, vendedor=usuario, creado_por=usuario)
        for campo, valor in (datos or {}).items():
            setattr(levantamiento, campo, valor)
        levantamiento.folio = folio(razon_social, "levantamiento", levantamiento.fecha)
        levantamiento.full_clean(exclude=["folio"])
        levantamiento.save()
        registrar(levantamiento, usuario, Evento.CREADO)
    return levantamiento


def levantamiento_remoto(cotizacion: Cotizacion, usuario) -> tuple[Levantamiento, bool]:
    """Cuestionario remoto desde una cotización: el cliente llena el levantamiento a distancia, por un enlace, cuando no
    se puede ir en persona. La cotización ya ligada a uno devuelve ese (sin crear otro) y el enlace vigente se conserva;
    si no, se crea con el cliente, el contacto, el vendedor y la razón social de la cotización, se liga y se genera el
    enlace de 30 días. Devuelve (levantamiento, creado)."""
    with transaction.atomic():
        cotizacion = _bloquear(cotizacion)
        venta = cotizacion.venta
        if cotizacion.levantamiento_id:
            lev = cotizacion.levantamiento
            if not lev.enlace_vigente and lev.estado not in (L.COTIZADO, L.NO_VIABLE):
                generar_enlace(lev, usuario)
            return lev, False
        if not cotizacion.editable:
            raise ValidationError("Solo una cotización en borrador se liga a un levantamiento nuevo.")
        lev = crear_levantamiento(usuario, razon_social=cotizacion.razon_social, datos={
            "cliente": venta.cliente, "persona": cotizacion.persona, "vendedor": venta.vendedor or usuario})  # fmt: skip
        cotizacion.levantamiento = lev
        cotizacion.save(update_fields=["levantamiento"])
        registrar(cotizacion, usuario, Evento.CAMPO, {"Levantamiento": [None, lev.folio]})
        generar_enlace(lev, usuario)
    return lev, True


def generar_enlace(levantamiento: Levantamiento, usuario, dias: int = 30) -> str:
    """Token público de 64 caracteres, vigente `dias`. Reemplaza al anterior."""
    with transaction.atomic():
        levantamiento = Levantamiento.objects.select_for_update().get(pk=levantamiento.pk)
        levantamiento.token = secrets.token_hex(32)
        levantamiento.token_expira = timezone.localdate() + timedelta(days=dias)
        levantamiento.save(update_fields=["token", "token_expira", "actualizado"])
        registrar(levantamiento, usuario, Evento.NOTA, nota=f"Enlace público hasta {levantamiento.token_expira}")
    return levantamiento.token


def revocar_enlace(levantamiento: Levantamiento, usuario) -> None:
    with transaction.atomic():
        Levantamiento.objects.filter(pk=levantamiento.pk).update(token=None, token_expira=None)
        registrar(levantamiento, usuario, Evento.NOTA, nota="Enlace público revocado")


def levantamiento_publico(token: str) -> Levantamiento | None:
    """El levantamiento de un enlace vigente, o None (vencido, revocado o ya enviado)."""
    if not token:
        return None
    levantamiento = Levantamiento.objects.filter(token=token).first()
    return levantamiento if levantamiento is not None and levantamiento.enlace_vigente else None


def guardar_publico(token: str, datos: dict, *, enviar: bool = False) -> Levantamiento:
    """Lo que el cliente captura sin cuenta: solo campos técnicos (nunca los internos, el folio ni el cliente). Al
    enviar pasa a revisión técnica y el enlace deja de servir."""
    permitidos = {f.name for f in Levantamiento._meta.concrete_fields} - set(Levantamiento.CAMPOS_INTERNOS) - {
        "id", "folio", "razon_social", "cliente", "persona", "vendedor", "estado", "fecha", "rev", "token",
        "token_expira", "enviado_por_cliente_en", "seleccionado_por", "seleccionado_fecha", "creado_por", "creado",
        "actualizado",
    }  # fmt: skip
    with transaction.atomic():
        levantamiento = levantamiento_publico(token)
        if levantamiento is None:
            raise ValidationError("Este enlace ya no está disponible.")
        levantamiento = Levantamiento.objects.select_for_update().get(pk=levantamiento.pk)
        antes = foto(levantamiento, sorted(permitidos))
        for campo, valor in datos.items():
            if campo in permitidos:
                setattr(levantamiento, campo, valor)
        levantamiento.full_clean(exclude=["folio"])
        levantamiento.save()
        registrar(levantamiento, None, Evento.CAMPO, cambios_entre(antes, levantamiento, sorted(permitidos)),
                  origen="enlace público")  # fmt: skip
        if enviar:
            if levantamiento.puede_pasar_a(L.EN_REVISION):
                _estado(levantamiento, None, L.EN_REVISION, "Enviado por el cliente")
            Levantamiento.objects.filter(pk=levantamiento.pk).update(
                token=None, token_expira=None, enviado_por_cliente_en=timezone.now()
            )
    return levantamiento


def cambiar_estado_levantamiento(levantamiento: Levantamiento, usuario, destino: str) -> Levantamiento:
    """«Listo para cotizar» exige los datos mínimos y registra quién lo seleccionó."""
    with transaction.atomic():
        levantamiento = Levantamiento.objects.select_for_update().get(pk=levantamiento.pk)
        if not levantamiento.puede_pasar_a(destino):
            raise ValidationError(f"El levantamiento está {levantamiento.get_estado_display().lower()}: no pasa a "
                                  f"{L(destino).label.lower()}.")  # fmt: skip
        extra = {}
        if destino == L.LISTO:
            faltan = levantamiento.faltantes()
            if faltan:
                raise ValidationError("Faltan datos mínimos: " + ", ".join(faltan) + ".")
            extra = {"seleccionado_por": usuario, "seleccionado_fecha": timezone.localdate()}
        _estado(levantamiento, usuario, destino, **extra)
    return levantamiento


def guardar_levantamiento(levantamiento: Levantamiento, usuario, datos: dict) -> Levantamiento:
    """Guardado manual del detalle: todos los campos editables (también los internos). Se permite incompleto; los
    mínimos los exige «listo para cotizar». Un levantamiento cotizado ya no se edita."""
    prohibidos = {"id", "folio", "razon_social", "estado", "token", "token_expira", "enviado_por_cliente_en",
                  "seleccionado_por", "seleccionado_fecha", "creado_por", "creado", "actualizado"}  # fmt: skip
    campos = sorted({f.name for f in Levantamiento._meta.concrete_fields} - prohibidos)
    with transaction.atomic():
        levantamiento = Levantamiento.objects.select_for_update().get(pk=levantamiento.pk)
        if levantamiento.estado == L.COTIZADO:
            raise ValidationError("El levantamiento ya está cotizado: solo se consulta.")
        antes = foto(levantamiento, campos)
        for campo, valor in datos.items():
            if campo not in campos:
                raise ValueError(f"El levantamiento no escribe «{campo}».")
            setattr(levantamiento, campo, valor)
        levantamiento.full_clean(exclude=["folio"])
        levantamiento.save()
        cambios = cambios_entre(antes, levantamiento, campos)
        if cambios:
            registrar(levantamiento, usuario, Evento.CAMPO, cambios)
    return levantamiento


# Portal de clientes


def cuenta_de(usuario):
    """La CuentaPortal activa del usuario, o None."""
    from .models import CuentaPortal

    if not getattr(usuario, "is_authenticated", False):
        return None
    return CuentaPortal.objects.select_related("cliente").filter(usuario=usuario, activo=True).first()


def razon_que_vende(cliente):
    """La razón social que le vende a `cliente`, para leer su disponibilidad en el portal.

    El cliente no tiene razón social propia (ni su ficha ni su vendedor la definen) y una solicitud del portal se cotiza
    con la empresa que tenga activa quien la atiende; lo que sí dice quién le vende es su cotización más reciente (no
    cancelada ni reemplazada) de una razón social activa. Sin cotizaciones, COEBSA: la dueña del almacén por defecto
    (y si no hubiera, la primera razón social activa). None solo si no hay ninguna razón social activa.
    """
    from nucleo.models import RazonSocial

    from .models import Cotizacion, EstadoCotizacion

    ultima = (Cotizacion.objects.filter(venta__cliente=cliente, razon_social__activo=True)
              .exclude(estado__in=[EstadoCotizacion.CANCELADA, EstadoCotizacion.REEMPLAZADA])
              .select_related("razon_social").order_by("-venta__fecha", "-pk").first())  # fmt: skip
    if ultima is not None:
        return ultima.razon_social
    activas = RazonSocial.objects.activas()
    return activas.filter(almacen__por_defecto=True).first() or activas.first()


def portal_activo(cliente) -> bool:
    from .models import FichaCliente

    return FichaCliente.objects.filter(contacto=cliente, portal_activo=True).exists()


def activar_portal(cliente, usuario, activo: bool = True):
    from .models import FichaCliente

    with transaction.atomic():
        ficha, _ = FichaCliente.objects.select_for_update().get_or_create(contacto=cliente)
        if ficha.portal_activo != activo:
            ficha.portal_activo = activo
            ficha.save(update_fields=["portal_activo"])
            registrar(cliente, usuario, Evento.NOTA, nota="Portal habilitado" if activo else "Portal deshabilitado")
    return ficha


def alta_cuenta_portal(cliente, usuario, *, nombre: str, apellidos: str, correo: str, contrasena: str):
    """Cuenta con rol cliente_portal ligada al cliente, con contraseña temporal (se cambia al entrar)."""
    from django.contrib.auth import get_user_model
    from djangom import permisos
    from djangom.web.contrasena_temporal import marcar_contrasena_temporal

    from .cuentas_portal import cuentas_con_correo
    from .models import CuentaPortal

    correo = (correo or "").strip().lower()
    Usuario = get_user_model()
    if cuentas_con_correo(correo).exists():
        raise ValidationError({"correo": "Ya existe una cuenta con ese correo."})
    with transaction.atomic():
        cuenta = Usuario.objects.create_user(username=correo, email=correo, password=contrasena,
                                             first_name=nombre.strip(), last_name=apellidos.strip())  # fmt: skip
        permisos.asignar_rol(cuenta, "cliente_portal")
        marcar_contrasena_temporal(cuenta, por=usuario)
        enlace = CuentaPortal.objects.create(usuario=cuenta, cliente=cliente)
        registrar(cliente, usuario, Evento.NOTA, nota=f"Cuenta del portal para {correo}")
    return enlace


def cambiar_cuenta_portal(cuenta, usuario, activo: bool):
    """Activa o desactiva la cuenta (y su usuario). Nada se borra."""
    with transaction.atomic():
        cuenta.activo = activo
        cuenta.save(update_fields=["activo"])
        cuenta.usuario.is_active = activo
        cuenta.usuario.save(update_fields=["is_active"])
        estado = "activada" if activo else "desactivada"
        registrar(cuenta.cliente, usuario, Evento.NOTA, nota=f"Cuenta del portal {cuenta.usuario.username} {estado}")
    return cuenta


def guardar_pieza_portal(cliente, usuario, *, producto, datos: dict | None = None):
    """Alta o edición (por cliente y producto) de una pieza del portal; una pieza desactivada se reactiva."""
    from .models import PiezaPortal

    permitidos = {"alias_cliente", "equipo_relacionado", "consumo_estimado_mensual", "notas", "activo"}
    with transaction.atomic():
        pieza, nueva = PiezaPortal.objects.select_for_update().get_or_create(cliente=cliente, producto=producto)
        for campo, valor in {"activo": True, **(datos or {})}.items():
            if campo not in permitidos:
                raise ValueError(f"La pieza del portal no escribe «{campo}».")
            setattr(pieza, campo, valor)
        pieza.full_clean()
        pieza.save()
        registrar(cliente, usuario, Evento.NOTA,
                  nota=f"Pieza del portal {producto.codigo} {'agregada' if nueva else 'actualizada'}")  # fmt: skip
    return pieza


def crear_solicitudes_portal(usuario, piezas: list[tuple], mensaje: str = "") -> list:
    """Una SolicitudPortal por pieza (producto, cantidad>0) del cliente de la cuenta. Solo piezas activas de su portal."""
    from .models import PiezaPortal, SolicitudPortal

    cuenta = cuenta_de(usuario)
    if cuenta is None or not portal_activo(cuenta.cliente):
        raise ValidationError("Tu acceso al portal no está habilitado.")
    mensaje = (mensaje or "").strip()[:2000]
    permitidos = set(PiezaPortal.objects.filter(cliente=cuenta.cliente, activo=True).values_list("producto_id", flat=True))
    filas = [(p, Decimal(c)) for p, c in piezas if Decimal(c) > 0]
    if not filas:
        raise ValidationError("Indica la cantidad de al menos una pieza.")
    if any(getattr(p, "pk", p) not in permitidos for p, _ in filas):
        raise ValidationError("Esa pieza no está en tu portal.")
    with transaction.atomic():
        creadas = [SolicitudPortal.objects.create(cliente=cuenta.cliente, usuario=usuario, producto=p, cantidad=c,
                                                  mensaje=mensaje) for p, c in filas]  # fmt: skip
        for s in creadas:
            registrar(s, usuario, Evento.CREADO, origen="portal")
    return creadas


def atender_solicitudes(solicitudes, usuario) -> int:
    """Marca como atendidas las que siguen nuevas."""
    from .models import EstadoSolicitudPortal, SolicitudPortal

    with transaction.atomic():
        nuevas = list(SolicitudPortal.objects.select_for_update().filter(
            pk__in=[s.pk for s in solicitudes], estado=EstadoSolicitudPortal.NUEVA))  # fmt: skip
        for s in nuevas:
            antes = foto(s, ["estado"])
            s.estado, s.atendida_por = EstadoSolicitudPortal.ATENDIDA, usuario
            s.save(update_fields=["estado", "atendida_por"])
            registrar(s, usuario, Evento.ESTADO, cambios_entre(antes, s, ["estado"]), estado="estado")
    return len(nuevas)


def cotizar_solicitudes(solicitudes, usuario, *, razon_social) -> Cotizacion:
    """Cotización en borrador (MXN, vigencia 15 días) con una partida por solicitud, de un solo cliente. El precio de
    lista se convierte a MXN con el tipo de cambio de Parámetros (el original lo copiaba sin convertir)."""
    from nucleo.montos import a_mxn, tipo_cambio_de

    from .models import EstadoSolicitudPortal, SolicitudPortal

    with transaction.atomic():
        filas = list(SolicitudPortal.objects.select_for_update(of=("self",)).select_related("producto").filter(
            pk__in=[s.pk for s in solicitudes]).order_by("fecha", "pk"))  # fmt: skip
        if not filas:
            raise ValidationError("Elige al menos una solicitud.")
        if any(s.producto_id is None for s in filas):
            raise ValidationError("Una visita no se cotiza: créale una oportunidad o un levantamiento.")
        if len({s.cliente_id for s in filas}) > 1:
            raise ValidationError("Cotiza las solicitudes de un solo cliente a la vez.")
        if any(s.estado == EstadoSolicitudPortal.COTIZADA for s in filas):
            raise ValidationError("Una de las solicitudes ya está cotizada.")
        partidas = []
        for s in filas:
            precio = a_mxn(s.producto.precio, s.producto.moneda, tipo_cambio_de(s.producto.moneda))
            if precio is None:
                raise ValidationError(f"Falta el tipo de cambio de {s.producto.moneda} en Parámetros.")
            partidas.append({"producto": s.producto, "cantidad": s.cantidad, "precio_unitario": precio,
                             "tipo": TipoPartida.CATALOGO, "notas_internas": s.mensaje})  # fmt: skip
        cotizacion = _guardar(None, usuario, partidas=partidas, razon_social=razon_social, datos={
            "cliente": filas[0].cliente, "vendedor": usuario, "moneda": "MXN", "vigencia_dias": 15,
            "notas_internas": "Generada desde el portal de clientes.",
        })  # fmt: skip
        for s in filas:
            antes = foto(s, ["estado"])
            s.estado, s.cotizacion, s.atendida_por = EstadoSolicitudPortal.COTIZADA, cotizacion, usuario
            s.save(update_fields=["estado", "cotizacion", "atendida_por"])
            registrar(s, usuario, Evento.ESTADO, cambios_entre(antes, s, ["estado"]), estado="estado")
    return cotizacion
