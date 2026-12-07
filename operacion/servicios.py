"""Escrituras de operación: órdenes de trabajo, su material, actas de equipo y remisiones.

Cada cambio de estado pasa por las transiciones de models.py y queda en djangom.auditoria (la bitácora de la OT).
El material se aparta y se surte con almacen.servicios (sin existencias negativas); lo que falta se pide con
abasto.servicios.crear_solicitud.
"""

from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Movimiento

from nucleo.folios import folio
from nucleo.models import Parametros
from nucleo.montos import montos

from .models import (
    CON_DEVOLUCION,
    Equipo,
    EquipoOT,
    EstadoActa,
    EstadoFaltante,
    EstadoMaterial,
    EstadoOT,
    EstadoRemision,
    MaterialOT,
    OrdenTrabajo,
    PartidaRemision,
    Remision,
    SerieEquipo,
    TipoOT,
    TipoRemision,
)

EO, R, M = EstadoOT, EstadoRemision, EstadoMaterial
CERO = Decimal("0")
CAMPOS_OT = ("cliente", "cotizacion", "oc_cliente", "referencia", "vendedor", "asignado_a", "tipo", "prioridad", "fecha",
             "fecha_compromiso", "descripcion", "observaciones")  # fmt: skip
CAMPOS_EQUIPO = tuple(
    f.name for f in EquipoOT._meta.get_fields() if f.concrete and f.name not in ("id", "orden_trabajo", "orden")
)


def _estado(ot, usuario, destino, nota="", **extra) -> None:
    antes = foto(ot, ["estado"])
    ot.estado = destino
    for campo, valor in extra.items():
        setattr(ot, campo, valor)
    ot.save()
    registrar(ot, usuario, Evento.ESTADO, cambios_entre(antes, ot, ["estado"]), nota, estado="estado")


def nota_ot(ot: OrdenTrabajo, usuario, texto: str) -> None:
    """Una nota de avance en la bitácora de la OT (las fotos van con djangom.adjuntos.subir sobre la OT)."""
    registrar(ot, usuario, Evento.NOTA, nota=texto)


def atender_faltantes(ot: OrdenTrabajo, usuario, resolucion: str, faltantes=None) -> int:
    """Marca atendidos los faltantes pendientes de la OT (o solo `faltantes`): salen de los avisos."""
    qs = ot.faltantes.filter(estado=EstadoFaltante.PENDIENTE)
    if faltantes is not None:
        qs = qs.filter(pk__in=[f.pk for f in faltantes])
    n = qs.update(estado=EstadoFaltante.ATENDIDO, atendido_por=usuario, atendido_en=timezone.now(),
                  resolucion=resolucion[:300])  # fmt: skip
    if n:
        nota_ot(ot, usuario, f"Faltante de material atendido: {resolucion}")
    return n


# Órdenes de trabajo


def crear_ot(usuario, *, razon_social, datos: dict, equipos: list[dict] | None = None) -> OrdenTrabajo:
    """`datos` con llaves de CAMPOS_OT (cliente y descripción obligatorios); `equipos`, dicts con CAMPOS_EQUIPO."""
    if datos.get("cliente") is None:
        raise ValidationError({"cliente": "Elige el cliente: sin él no hay remisión ni acta."})
    if not (datos.get("descripcion") or "").strip():
        raise ValidationError({"descripcion": "Captura el trabajo solicitado."})
    with transaction.atomic():
        ot = OrdenTrabajo(razon_social=razon_social, creado_por=usuario, vendedor=usuario)
        for campo, valor in datos.items():
            if campo not in CAMPOS_OT:
                raise ValueError(f"crear_ot no escribe «{campo}».")
            setattr(ot, campo, valor)
        ot.folio = folio(razon_social, "orden_trabajo", ot.fecha)
        ot.save()
        renglones = equipos or [{}]
        if ot.por_pieza:
            errores = [_falta_pieza(n) for n, e in enumerate(renglones, start=1) if not (e.get("pieza") or "").strip()]
            if errores:
                raise ValidationError(errores)
        for orden, equipo in enumerate(renglones, start=1):
            EquipoOT.objects.create(orden_trabajo=ot, orden=orden, **{k: v for k, v in equipo.items() if k in CAMPOS_EQUIPO})
        registrar(ot, usuario, Evento.CREADO, nota=ot.descripcion[:200])
    return ot


def _falta_pieza(orden: int) -> str:
    return f"Pieza {orden}: describe la pieza o el trabajo."


def _faltan_al_terminar(ot: OrdenTrabajo, equipo: EquipoOT, series: list[str]) -> list[str]:
    """Lo que impide terminar un renglón. Un equipo lleva una serie por pieza. Una pieza (OT por_pieza) no exige serie
    (si se capturan, no más que las piezas) y pide lo que el taller necesitó para hacerla: la descripción y, en
    fabricación o maquinado, el material y el plano o las medidas."""
    nombre = f"{ot.nombre_renglon} {equipo.orden}"
    if not ot.por_pieza:
        if len(series) != equipo.cantidad:
            return [f"{nombre}: lleva {equipo.cantidad} serie(s) y llegaron {len(series)}."]
        return []
    errores = []
    if len(series) > equipo.cantidad:
        errores.append(f"{nombre}: son {equipo.cantidad} pieza(s) y llegaron {len(series)} series.")
    faltan = [] if equipo.pieza.strip() else ["la descripción"]
    if ot.tipo == TipoOT.FABRICACION:
        faltan += [] if equipo.material.strip() else ["el material"]
        faltan += [] if equipo.plano_medidas.strip() else ["el plano o las medidas"]
    if faltan:
        errores.append(f"{nombre}: falta {', '.join(faltan)}.")
    return errores


def _bloquear(ot) -> OrdenTrabajo:
    return OrdenTrabajo.objects.select_for_update().get(pk=ot.pk)


def cambiar_estado_ot(ot: OrdenTrabajo, usuario, destino: str, nota: str = "") -> OrdenTrabajo:
    """Iniciar, esperar material, volver a proceso, entregar y cerrar. Terminar y cancelar tienen su función."""
    if destino in (EO.TERMINADA, EO.CANCELADA):
        raise ValidationError("Para terminar o cancelar una OT usa terminar_ot o cancelar_ot.")
    with transaction.atomic():
        ot = _bloquear(ot)
        if not ot.puede_pasar_a(destino):
            raise ValidationError(f"La OT {ot.folio} está {ot.get_estado_display().lower()}: no pasa a "
                                  f"{EO(destino).label.lower()}.")  # fmt: skip
        extra = {}
        if destino == EO.ENTREGADA:
            extra["entregada_en"] = timezone.now()
        if destino == EO.CERRADA:
            extra.update(cerrada_en=timezone.now(), cerrada_por=usuario)
        venia_esperando = ot.estado == EO.ESPERANDO_MATERIAL
        _estado(ot, usuario, destino, nota, **extra)
        if venia_esperando and destino == EO.EN_PROCESO:
            atender_faltantes(ot, usuario, "llegó el material y la OT volvió a proceso")
    return ot


def cerrar_ot(ot: OrdenTrabajo, usuario, nota: str = "") -> OrdenTrabajo:
    return cambiar_estado_ot(ot, usuario, EO.CERRADA, nota)


def cancelar_ot(ot: OrdenTrabajo, usuario, motivo: str) -> OrdenTrabajo:
    """Cancela con motivo: libera sus apartados, cancela su material pendiente y sus solicitudes aún sin orden."""
    from abasto import servicios as abasto
    from almacen import servicios as almacen

    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la cancelación."})
    with transaction.atomic():
        ot = _bloquear(ot)
        if not ot.puede_pasar_a(EO.CANCELADA):
            raise ValidationError(f"La OT {ot.folio} está {ot.get_estado_display().lower()}: ya no se cancela.")
        almacen.liberar_de(usuario, f"Se canceló la OT {ot.folio}", orden_trabajo=ot)
        ot.materiales.exclude(estado=M.SURTIDO).update(estado=M.CANCELADO)
        abasto.cancelar_pendientes(usuario, f"Se canceló la OT {ot.folio}", orden_trabajo=ot)
        atender_faltantes(ot, usuario, "se canceló la OT")
        _estado(ot, usuario, EO.CANCELADA, motivo, cancelada_en=timezone.now(), cancelada_por=usuario,
                motivo_cancelacion=motivo)  # fmt: skip
    return ot


def agregar_material(ot: OrdenTrabajo, usuario, *, cantidad, producto=None, descripcion="", equipo=None,
                     solicitado_almacen=False, componente=None) -> MaterialOT:  # fmt: skip
    if ot.bloqueada:
        raise ValidationError(f"La OT {ot.folio} ya no admite material.")
    if producto is None and not descripcion.strip():
        raise ValidationError("Elige el producto o describe el material.")
    cantidad = Decimal(cantidad)
    if cantidad <= 0:
        raise ValidationError({"cantidad": "La cantidad debe ser mayor que cero."})
    with transaction.atomic():
        material = MaterialOT.objects.create(
            orden_trabajo=ot, equipo=equipo, producto=producto, descripcion=descripcion or producto.nombre,
            cantidad=cantidad, creado_por=usuario, componente=componente,
            solicitado_almacen_en=timezone.now() if solicitado_almacen else None,
            solicitado_almacen_por=usuario if solicitado_almacen else None,
        )  # fmt: skip
        nota_ot(ot, usuario, f"Material: {material}")
    return material


def apartar_material(material: MaterialOT, usuario) -> MaterialOT:
    """Aparta el renglón completo; falla si no hay disponible (no aparta de más)."""
    from almacen import servicios as almacen
    from almacen.models import Origen

    with transaction.atomic():
        material = MaterialOT.objects.select_for_update(of=("self",)).select_related("orden_trabajo", "producto").get(pk=material.pk)
        ot = material.orden_trabajo
        if material.producto is None:
            raise ValidationError("El material libre no está en el almacén: pídelo a compras.")
        if material.estado not in (M.PENDIENTE, M.REQUIERE_COMPRA) or ot.bloqueada:
            raise ValidationError(f"El material ya está {material.get_estado_display().lower()}.")
        almacen.apartar(
            material.producto, material.cantidad, origen=Origen.ORDEN_TRABAJO, razon_social=ot.razon_social,
            usuario=usuario, cliente=ot.cliente, orden_trabajo=ot, material_ot=material,
        )  # fmt: skip
        material.estado = M.APARTADO
        material.save(update_fields=["estado"])
        nota_ot(ot, usuario, f"Material apartado: {material}")
    return material


def solicitar_compra_ot(ot: OrdenTrabajo, usuario, materiales=None, *, exigir: bool = True):
    """Una solicitud de compra con lo que falta de cada material (pendiente, sin solicitud): lo requerido menos lo
    disponible, o todo si es libre. Los materiales quedan «por comprar» y la OT esperando material. Sin faltante, error
    con `exigir` (el botón «Pedir») o None."""
    from abasto import servicios as abasto
    from abasto.models import OrigenSolicitud
    from almacen import servicios as almacen

    with transaction.atomic():
        ot = _bloquear(ot)
        if ot.bloqueada:
            raise ValidationError(f"La OT {ot.folio} ya no pide material.")
        candidatos = ot.materiales.filter(estado=M.PENDIENTE, partidas_solicitud__isnull=True)
        if materiales is not None:
            candidatos = candidatos.filter(pk__in=[m.pk for m in materiales])
        partidas = []
        # Dos materiales del mismo producto no pueden contar la misma existencia.
        cubierto: dict[int, Decimal] = {}
        for material in candidatos.select_related("producto"):
            falta = material.cantidad
            if material.producto is not None:
                ya = cubierto.get(material.producto_id, CERO)
                libre = max(almacen.disponible(material.producto, ot.razon_social) - ya, CERO)
                falta = material.cantidad - libre
                cubierto[material.producto_id] = ya + min(material.cantidad, libre)
            if falta > 0:
                partidas.append({"producto": material.producto, "descripcion": material.descripcion,
                                 "cantidad": falta, "material_ot": material})  # fmt: skip
        if not partidas:
            if exigir:
                raise ValidationError("No hay material faltante sin solicitud.")
            return None
        solicitud = abasto.crear_solicitud(
            usuario, razon_social=ot.razon_social, partidas=partidas, origen=OrigenSolicitud.ORDEN_TRABAJO,
            cliente=ot.cliente, orden_trabajo=ot, cotizacion=ot.cotizacion,
        )  # fmt: skip
        MaterialOT.objects.filter(pk__in=[p["material_ot"].pk for p in partidas]).update(estado=M.REQUIERE_COMPRA)
        if ot.estado != EO.ESPERANDO_MATERIAL and ot.puede_pasar_a(EO.ESPERANDO_MATERIAL):
            _estado(ot, usuario, EO.ESPERANDO_MATERIAL, f"Solicitud de compra {solicitud.folio}")
    return solicitud


def surtir_material(material: MaterialOT, usuario) -> MaterialOT:
    """Salida del almacén para la OT: consume su apartado o, sin él, saca de lo disponible."""
    from almacen import servicios as almacen
    from almacen.models import EstadoApartado

    with transaction.atomic():
        material = MaterialOT.objects.select_for_update(of=("self",)).select_related("orden_trabajo", "producto").get(pk=material.pk)
        ot = material.orden_trabajo
        if material.producto is None or material.estado in (M.SURTIDO, M.CANCELADO):
            raise ValidationError("Ese material no se surte del almacén.")
        apartado = material.apartados.filter(estado=EstadoApartado.ACTIVO).first()
        if apartado is not None:
            almacen.consumir(apartado, usuario, motivo=f"Surtido a {material.orden_trabajo.folio}")
        else:
            inventario.salida(material.producto, almacen.almacen_de(ot.razon_social), material.cantidad,
                              referencia=ot, usuario=usuario, motivo=f"Surtido a {ot.folio}")  # fmt: skip
        material.estado = M.SURTIDO
        material.save(update_fields=["estado"])
        nota_ot(material.orden_trabajo, usuario, f"Material surtido: {material}")
    return material


def cancelar_material(material: MaterialOT, usuario, motivo: str) -> MaterialOT:
    """Quita un renglón (no se borra): libera su apartado y lo saca de sus solicitudes de compra aún sin ordenar."""
    from abasto import servicios as abasto
    from almacen import servicios as almacen

    with transaction.atomic():
        material = MaterialOT.objects.select_for_update().get(pk=material.pk)
        if material.estado == M.SURTIDO:
            raise ValidationError("Un material surtido ya se entregó a la orden: no se cancela.")
        abasto.retirar_material_ot(material, usuario, motivo)
        almacen.liberar_de(usuario, motivo or "Material cancelado", material_ot=material)
        material.estado = M.CANCELADO
        material.save(update_fields=["estado"])
        nota_ot(material.orden_trabajo, usuario, f"Material cancelado: {material}. {motivo}".strip())
    return material


def terminar_ot(ot: OrdenTrabajo, usuario, series: dict[int, list[str]]) -> int:
    """Guarda los números de serie de cada equipo (uno por pieza), descarga el material apartado y deja la OT
    terminada. Exige equipos, sus series (las piezas de una OT por_pieza, sus datos: _faltan_al_terminar) y todo el
    material apartado o surtido. Devuelve cuántas salidas hizo."""
    from almacen import servicios as almacen
    from almacen.models import EstadoApartado

    with transaction.atomic():
        ot = _bloquear(ot)
        if not ot.puede_pasar_a(EO.TERMINADA):
            raise ValidationError(f"La OT {ot.folio} está {ot.get_estado_display().lower()}: no se termina.")
        equipos = list(ot.equipos.all())
        if not equipos:
            raise ValidationError("Esta orden no tiene piezas." if ot.por_pieza else "Esta orden no tiene equipos.")
        errores = []
        for equipo in equipos:
            limpias = [s.strip() for s in series.get(equipo.pk, []) if s and s.strip()]
            errores += _faltan_al_terminar(ot, equipo, limpias)
            equipo.numeros_serie = limpias
        faltan = ot.materiales.exclude(estado__in=[M.APARTADO, M.SURTIDO, M.CANCELADO])
        errores += [f"Falta material: {m}" for m in faltan]
        if errores:
            raise ValidationError(errores)
        EquipoOT.objects.bulk_update(equipos, ["numeros_serie"])
        salidas = 0
        for material in ot.materiales.filter(estado=M.APARTADO):
            for apartado in material.apartados.filter(estado=EstadoApartado.ACTIVO):
                almacen.consumir(apartado, usuario, motivo=f"Terminada {ot.folio}")
                salidas += 1
            material.estado = M.SURTIDO
            material.save(update_fields=["estado"])
        _estado(ot, usuario, EO.TERMINADA, f"{salidas} salida(s) de inventario", terminada_en=timezone.now())
        atender_faltantes(ot, usuario, "se terminó la OT")
        actas_al_terminar(ot, usuario)
    return salidas


def editar_ot(ot: OrdenTrabajo, usuario, datos: dict) -> OrdenTrabajo:
    """Corrige la cabecera de una OT no bloqueada. La razón social no cambia: el folio ya es de ella."""
    if set(datos) - set(CAMPOS_OT):
        raise ValueError(f"editar_ot no escribe {sorted(set(datos) - set(CAMPOS_OT))}.")
    if "cliente" in datos and datos["cliente"] is None:
        raise ValidationError({"cliente": "Elige el cliente: sin él no hay remisión ni acta."})
    if "descripcion" in datos and not (datos["descripcion"] or "").strip():
        raise ValidationError({"descripcion": "Captura el trabajo solicitado."})
    with transaction.atomic():
        ot = _bloquear(ot)
        if ot.bloqueada:
            raise ValidationError(f"La OT {ot.folio} está {ot.get_estado_display().lower()}: ya no se edita.")
        campos = list(datos)
        antes = foto(ot, campos)
        for campo in campos:
            setattr(ot, campo, datos[campo])
        ot.save()
        cambios = cambios_entre(antes, ot, campos)
        if cambios:
            registrar(ot, usuario, Evento.CAMPO, cambios)
    return ot


def _renumerar(ot) -> None:
    equipos = list(ot.equipos.order_by("orden", "pk"))
    for n, equipo in enumerate(equipos, start=1):
        equipo.orden = n
    EquipoOT.objects.bulk_update(equipos, ["orden"])


def _ot_editable(ot) -> OrdenTrabajo:
    ot = _bloquear(ot)
    if ot.bloqueada:
        raise ValidationError(f"La OT {ot.folio} ya no admite cambios en sus equipos.")
    return ot


def guardar_equipo(ot: OrdenTrabajo, usuario, datos: dict, equipo: EquipoOT | None = None) -> EquipoOT:
    """Alta (al final) o corrección de un equipo de una OT no bloqueada. Las series las pone terminar_ot."""
    datos = {k: v for k, v in datos.items() if k in CAMPOS_EQUIPO and k != "numeros_serie"}
    with transaction.atomic():
        ot = _ot_editable(ot)
        if ot.por_pieza and "pieza" in datos and not (datos["pieza"] or "").strip():
            raise ValidationError({"pieza": "Describe la pieza o el trabajo."})
        if equipo is None:
            ultimo = ot.equipos.order_by("-orden").values_list("orden", flat=True).first() or 0
            equipo = EquipoOT.objects.create(orden_trabajo=ot, orden=ultimo + 1, **datos)
            nota_ot(ot, usuario, f"{ot.nombre_renglon} {equipo.orden} agregado")
            return equipo
        equipo = EquipoOT.objects.get(pk=equipo.pk)
        if equipo.orden_trabajo_id != ot.pk:
            raise ValidationError("Ese equipo es de otra OT.")
        for campo, valor in datos.items():
            setattr(equipo, campo, valor)
        equipo.save()
        nota_ot(ot, usuario, f"{ot.nombre_renglon} {equipo.orden} corregido")
    return equipo


def duplicar_equipo(equipo: EquipoOT, usuario) -> EquipoOT:
    """Copia el equipo justo debajo, sin números de serie."""
    with transaction.atomic():
        ot = _ot_editable(equipo.orden_trabajo)
        original = EquipoOT.objects.get(pk=equipo.pk)
        ot.equipos.filter(orden__gt=original.orden).update(orden=models.F("orden") + 1)
        copia = EquipoOT.objects.get(pk=original.pk)
        copia.pk = None
        copia.orden = original.orden + 1
        copia.numeros_serie = []
        copia.save()
        _renumerar(ot)
        nota_ot(ot, usuario, f"{ot.nombre_renglon} {original.orden} duplicado como {copia.orden}")
    return copia


def quitar_equipo(equipo: EquipoOT, usuario) -> None:
    """Quita un equipo de una OT no bloqueada. Siempre queda uno; su material queda sin equipo."""
    with transaction.atomic():
        ot = _ot_editable(equipo.orden_trabajo)
        if ot.equipos.count() <= 1:
            raise ValidationError("La OT lleva al menos un equipo.")
        equipo = EquipoOT.objects.get(pk=equipo.pk)
        orden = equipo.orden
        equipo.delete()
        _renumerar(ot)
        nota_ot(ot, usuario, f"{ot.nombre_renglon} {orden} quitado")


# Actas de equipo


CAMPOS_ACTA_DESDE_OT = {"bomba": "modelo", "sello": "tipo_sello", "color_pintura": "color_pintura"}


def acta_desde_ot(ot: OrdenTrabajo, equipo_ot: EquipoOT, usuario) -> Equipo:
    """Un acta por equipo de la OT terminada (el original hacía una sola por OT), precargada con su configuración."""
    ot = OrdenTrabajo.objects.get(pk=ot.pk)
    if ot.estado not in (EO.TERMINADA, EO.ENTREGADA, EO.CERRADA):
        raise ValidationError("El acta se genera con la OT terminada.")
    if ot.por_pieza:
        raise ValidationError(f"Una OT de {ot.get_tipo_display().lower()} no lleva acta de equipo: el acta es de bombas.")
    equipo_ot = EquipoOT.objects.get(pk=equipo_ot.pk)
    if equipo_ot.orden_trabajo_id != ot.pk:
        raise ValidationError("Ese equipo es de otra OT.")
    existente = equipo_ot.actas.first()
    if existente is not None:
        raise ValidationError(f"El equipo {equipo_ot.orden} ya tiene su acta {existente.folio}.")
    with transaction.atomic():
        series = equipo_ot.numeros_serie or []
        acta = Equipo.objects.create(
            folio=folio(ot.razon_social, "equipo"), razon_social=ot.razon_social, cliente=ot.cliente,
            vendedor=ot.vendedor, orden_trabajo=ot, equipo_ot=equipo_ot, oc_cliente=ot.oc_cliente,
            cantidad_equipos=equipo_ot.cantidad, modelo=equipo_ot.bomba, tipo_sello=equipo_ot.sello,
            motor_hp_kw=equipo_ot.motor[:40], color_pintura=equipo_ot.color_pintura,
            tiene_base=bool(equipo_ot.base), base_tipo_material=equipo_ot.base[:120],
            tiene_cople=bool(equipo_ot.cople), cople_tipo=equipo_ot.cople[:120],
            tiene_guarda=bool(equipo_ot.guarda), guarda_material=equipo_ot.guarda[:120],
            recorte_impulsor_aplica=bool(equipo_ot.recorte), recorte_impulsor_detalle=equipo_ot.recorte[:120],
            creado_por=usuario,
        )  # fmt: skip
        # Una pieza por serie capturada al terminar (la serie de la bomba); si no hay, una pieza vacía por equipo.
        SerieEquipo.objects.bulk_create(
            [SerieEquipo(acta=acta, orden=n, bomba=s[:80]) for n, s in enumerate(series, start=1)]
        )
        registrar(acta, usuario, Evento.CREADO, nota=f"Desde {ot.folio}, equipo {equipo_ot.orden}")
    return acta


def actas_al_terminar(ot: OrdenTrabajo, usuario) -> list[Equipo]:
    """El acta de cada equipo de una OT de bombas recién terminada, con las series ya capturadas, en borrador: antes
    era un botón por equipo. Los que ya tienen acta no llevan otra. Una OT por pieza no lleva actas."""
    if ot.por_pieza:
        return []
    return [acta_desde_ot(ot, e, usuario) for e in ot.equipos.filter(actas__isnull=True)]


def cambiar_estado_acta(acta: Equipo, usuario, destino: str) -> Equipo:
    """Validar (desde borrador) y entregar (sin faltantes; irreversible)."""
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if destino not in {EstadoActa.VALIDADO, EstadoActa.ENTREGADO} or destino == acta.estado:
            raise ValidationError("Transición de acta no válida.")
        if acta.estado == EstadoActa.ENTREGADO:
            raise ValidationError("Un acta entregada no cambia: saca una revisión nueva.")
        extra = {}
        if destino == EstadoActa.VALIDADO:
            extra = {"validado_por": usuario, "validado_fecha": timezone.localdate()}
        else:
            faltan = acta.faltantes_para_entregar()
            if faltan:
                raise ValidationError(["Falta para entregar: " + ", ".join(faltan)])
            extra = {"entregado_en": timezone.now()}
        _estado(acta, usuario, destino, **extra)
    return acta


# Remisiones


CAMPOS_REMISION = ("cliente", "cotizacion", "orden_trabajo", "vendedor", "fecha", "tipo", "fecha_limite_devolucion",
                   "oc_cliente", "direccion_entrega", "entregar_en", "moneda", "tipo_cambio", "mostrar_precios",
                   "aplica_iva", "tasa_iva", "observaciones")  # fmt: skip


def montos_remision(remision: Remision, partidas) -> None:
    """Escribe importe por partida y subtotal, IVA y total de la remisión con nucleo.montos (una sola fuente)."""
    cuenta = montos([(p.cantidad, p.precio_unitario) for p in partidas], moneda=remision.moneda,
                    tasa_iva=remision.tasa_iva, aplica_iva=remision.aplica_iva)  # fmt: skip
    for p in partidas:
        p.importe = montos([(p.cantidad, p.precio_unitario)], moneda=remision.moneda, aplica_iva=False).subtotal
    remision.subtotal, remision.iva, remision.total = cuenta.subtotal, cuenta.iva, cuenta.total


def _revisar_remision(remision: Remision) -> None:
    errores = {}
    if remision.tipo in CON_DEVOLUCION:
        if remision.fecha_limite_devolucion is None:
            errores["fecha_limite_devolucion"] = "Préstamo y prueba necesitan fecha límite de devolución."
    else:
        remision.fecha_limite_devolucion = None
    if remision.moneda == "MXN":
        remision.tipo_cambio = Decimal("1")
    elif not remision.tipo_cambio or remision.tipo_cambio <= 0 or remision.tipo_cambio == 1:
        errores["tipo_cambio"] = f"Captura el tipo de cambio de {remision.moneda} a MXN."
    if remision.cotizacion_id and remision.cotizacion.estado != "aceptada":
        errores["cotizacion"] = "Solo se remisiona una cotización aceptada vigente."
    if errores:
        raise ValidationError(errores)


def guardar_remision(remision: Remision | None, usuario, *, datos: dict, partidas: list[dict],
                     razon_social=None) -> Remision:  # fmt: skip
    """Alta (remision None, con `razon_social`) o corrección mientras esté abierta y sin salida. `partidas`: dicts con
    producto o descripción, cantidad, precio_unitario y opcional partida_venta. Cada partida con producto
    inventariable aparta su cantidad: si no hay disponible no se guarda (el original remisionaba sin existencia)."""
    from almacen import servicios as almacen
    from almacen.models import EstadoApartado, Origen

    partidas = [p for p in partidas if p.get("producto") is not None or (p.get("descripcion") or "").strip()]
    if not partidas:
        raise ValidationError("La remisión lleva al menos una partida.")
    # Lo que la remisión ya le tomó a su cotización: al corregirla no vuelve a salir de lo que la cotización conserva.
    # shortcut: lo que una corrección baja queda libre y no regresa a la cotización; devolverlo si el almacén lo pide.
    tomado = {}
    with transaction.atomic():
        if remision is None:
            if razon_social is None:
                raise ValidationError({"razon_social": "Elige la razón social."})
            remision = Remision(razon_social=razon_social, creado_por=usuario, vendedor=usuario,
                                tasa_iva=Parametros.actuales().iva_tasa)  # fmt: skip
            nueva = True
        else:
            remision = Remision.objects.select_for_update().get(pk=remision.pk)
            if not remision.editable:
                raise ValidationError("Solo se corrige una remisión abierta y sin salida de almacén.")
            nueva = False
            for a in remision.apartados.filter(estado=EstadoApartado.ACTIVO, cotizacion__isnull=False):
                llave = (a.cotizacion_id, a.producto_id)
                tomado[llave] = tomado.get(llave, CERO) + a.pendiente
            almacen.liberar_de(usuario, f"Corrección de {remision.folio}", remision=remision)
        for campo, valor in datos.items():
            if campo not in CAMPOS_REMISION:
                raise ValueError(f"guardar_remision no escribe «{campo}».")
            setattr(remision, campo, valor)
        if not remision.cliente_id:
            raise ValidationError({"cliente": "Elige el cliente."})
        _revisar_remision(remision)
        if nueva:
            remision.folio = folio(remision.razon_social, "remision", remision.fecha)
        renglones = []
        for orden, p in enumerate(partidas, start=1):
            producto = p.get("producto")
            renglones.append(PartidaRemision(
                orden=orden, producto=producto, partida_venta=p.get("partida_venta"),
                codigo=p.get("codigo") or (producto.codigo if producto else ""),
                descripcion=p.get("descripcion") or producto.nombre, cantidad=Decimal(p["cantidad"]),
                precio_unitario=Decimal(p.get("precio_unitario") or 0),
                numeros_serie=[s for s in (p.get("numeros_serie") or []) if s],
            ))  # fmt: skip
        montos_remision(remision, renglones)
        remision.save()
        if not nueva:
            from almacen.models import Apartado

            Apartado.objects.filter(partida_remision__remision=remision).update(partida_remision=None)
            remision.partidas.all().delete()
        for r in renglones:
            r.remision = remision
            r.save()
            if r.producto is not None and r.producto.inventariable:
                if remision.cotizacion_id:
                    llave = (remision.cotizacion_id, r.producto_id)
                    ya = min(tomado.get(llave, CERO), r.cantidad)
                    tomado[llave] = tomado.get(llave, CERO) - ya
                    if r.cantidad > ya:
                        almacen.soltar_de_cotizacion(remision.cotizacion, r.producto, r.cantidad - ya, remision.razon_social,
                                                     usuario, f"Pasa a la remisión {remision.folio}")  # fmt: skip
                almacen.apartar(
                    r.producto, r.cantidad, origen=Origen.REMISION, razon_social=remision.razon_social,
                    usuario=usuario, cliente=remision.cliente, remision=remision, partida_remision=r,
                    cotizacion=remision.cotizacion, orden_trabajo=remision.orden_trabajo,
                    fecha_limite=remision.fecha_limite_devolucion,
                )  # fmt: skip
        ligar_series(remision, [s for r in renglones for s in r.numeros_serie])
        registrar(remision, usuario, Evento.CREADO if nueva else Evento.CAMPO,
                  nota=f"{len(renglones)} partida(s), total {remision.total} {remision.moneda}")  # fmt: skip
    return remision


def ligar_series(remision: Remision, series: list[str]) -> int:
    """Liga con la remisión las piezas de actas del mismo cliente cuyas series salen en sus partidas (la factura llega
    por la remisión). Al corregirla, las piezas que ya no salen en ella se sueltan, salvo las del acta que ya nombra esta
    remisión (Equipo.remision). Devuelve cuántas quedaron ligadas."""
    from django.db.models import Q

    from .models import COMPONENTES_SERIE, SerieEquipo

    SerieEquipo.objects.filter(remision=remision).exclude(acta__remision=remision).update(remision=None)
    filtro = Q()
    for numero in {s.strip() for s in series if s.strip()}:
        for c in COMPONENTES_SERIE:
            filtro |= Q(**{f"{c}__iexact": numero})
    if not filtro:
        return 0
    return SerieEquipo.objects.filter(filtro, acta__cliente=remision.cliente).update(remision=remision)


def _bloquear_remision(remision) -> Remision:
    return Remision.objects.select_for_update().get(pk=remision.pk)


def confirmar_salida(remision: Remision, usuario) -> Remision:
    """El almacén entrega: consume los apartados de la remisión (salida de inventario)."""
    from almacen import servicios as almacen
    from almacen.models import EstadoApartado

    with transaction.atomic():
        remision = _bloquear_remision(remision)
        if not remision.activa or remision.salida_confirmada_en:
            raise ValidationError("La salida ya se confirmó o la remisión ya no está activa.")
        vigentes = (EstadoApartado.ACTIVO, EstadoApartado.CONSUMIDO)
        for partida in remision.partidas.filter(producto__inventariable=True):
            if not partida.apartados.filter(estado__in=vigentes).exists():
                raise ValidationError(f"{partida.codigo} ya no tiene material apartado (se liberó o venció): corrige o "
                                      "cancela la remisión; la salida no descontaría nada.")  # fmt: skip
        for apartado in remision.apartados.filter(estado=EstadoApartado.ACTIVO):
            almacen.consumir(apartado, usuario, motivo=f"Remisión {remision.folio}")
        remision.salida_confirmada_en, remision.salida_confirmada_por = timezone.now(), usuario
        remision.save(update_fields=["salida_confirmada_en", "salida_confirmada_por"])
        registrar(remision, usuario, Evento.NOTA, nota="Salida de almacén confirmada")
    return remision


def facturar_remision(remision: Remision, usuario, factura: str) -> Remision:
    """Con el folio de la factura: si no había salido del almacén, sale ahora; la venta genera su costo una sola vez."""
    from finanzas import servicios as finanzas

    factura = (factura or "").strip()
    if not factura:
        raise ValidationError({"factura": "Escribe el folio de la factura."})
    with transaction.atomic():
        remision = _bloquear_remision(remision)
        if not remision.puede_pasar_a(R.FACTURADA):
            raise ValidationError(f"La remisión está {remision.get_estado_display().lower()}: no se factura.")
        if remision.salida_confirmada_en is None:
            confirmar_salida(remision, usuario)
            remision.refresh_from_db()
        remision.factura = factura
        _estado(remision, usuario, R.FACTURADA, f"Factura {factura}", facturada_en=timezone.now())
        finanzas.costo_por_remision(remision, usuario)
    return remision


def devolver_remision(remision: Remision, usuario, devoluciones: dict[int, Decimal]) -> Remision:
    """Préstamo o prueba ya entregados: lo devuelto vuelve al almacén al mismo costo con que salió. Con todo
    devuelto, la remisión queda «devuelta»."""
    from almacen.servicios import almacen_de, costo_conocido

    with transaction.atomic():
        remision = _bloquear_remision(remision)
        if remision.tipo not in CON_DEVOLUCION or not remision.activa:
            raise ValidationError("Solo se devuelve un préstamo o una prueba activos.")
        if remision.salida_confirmada_en is None:
            raise ValidationError("El material no ha salido del almacén: cancela la remisión en vez de devolverla.")
        devoluciones = {pk: Decimal(c) for pk, c in devoluciones.items() if c and Decimal(c) > 0}
        if not devoluciones:
            raise ValidationError("Indica al menos una cantidad devuelta.")
        partidas = {p.pk: p for p in remision.partidas.select_related("producto")}
        for pk, cantidad in devoluciones.items():
            partida = partidas.get(pk)
            if partida is None or cantidad > partida.pendiente_devolver:
                raise ValidationError(f"No se pueden devolver {cantidad} de esa partida.")
            if partida.producto is not None and partida.producto.inventariable:
                apartado = partida.apartados.order_by("-pk").first()
                salida = None
                if apartado is not None:
                    salida = Movimiento.objects.filter(
                        producto=partida.producto, tipo="salida", referencia_id=str(apartado.pk),
                        referencia_tipo=ContentType.objects.get_for_model(apartado),
                    ).order_by("-pk").first()  # fmt: skip
                costo = salida.costo_unitario if salida else costo_conocido(partida.producto)
                if costo is None:
                    raise ValidationError(f"{partida.producto.codigo} no tiene costo conocido: captúralo en el producto "
                                          "antes de registrar la devolución.")  # fmt: skip
                inventario.entrada(
                    partida.producto, apartado.almacen if apartado else almacen_de(remision.razon_social), cantidad, costo,
                    referencia=remision, usuario=usuario, motivo=f"Devolución de {remision.folio}",
                )  # fmt: skip
            partida.cantidad_devuelta += cantidad
            partida.save(update_fields=["cantidad_devuelta"])
        registrar(remision, usuario, Evento.NOTA, nota=f"Devolución de {len(devoluciones)} partida(s)")
        if all(p.pendiente_devolver == 0 for p in remision.partidas.all()):
            _estado(remision, usuario, R.DEVUELTA, devuelta_en=timezone.now())
    return remision


def cancelar_remision(remision: Remision, usuario, motivo: str) -> Remision:
    """Con motivo y sin salida de almacén (lo que salió se devuelve, no se cancela): libera los apartados."""
    from almacen import servicios as almacen

    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la cancelación."})
    with transaction.atomic():
        remision = _bloquear_remision(remision)
        if not remision.puede_pasar_a(R.CANCELADA):
            raise ValidationError(f"La remisión está {remision.get_estado_display().lower()}: no se cancela.")
        if remision.salida_confirmada_en:
            raise ValidationError("El material ya salió del almacén: regístralo como devolución.")
        almacen.liberar_de(usuario, f"Se canceló la remisión {remision.folio}", remision=remision)
        _estado(remision, usuario, R.CANCELADA, motivo, cancelada_en=timezone.now(), motivo_cancelacion=motivo)
    return remision


def marcar_vencidas(hoy=None, usuario=None) -> int:
    """Préstamos y pruebas abiertos con la fecha límite ya pasada pasan a «vencida». Tarea programada."""
    hoy = hoy or timezone.localdate()
    n = 0
    for remision in Remision.objects.filter(
        estado=R.ABIERTA, tipo__in=[TipoRemision.PRESTAMO, TipoRemision.PRUEBA], fecha_limite_devolucion__lt=hoy
    ):
        with transaction.atomic():
            _estado(_bloquear_remision(remision), usuario, R.VENCIDA, "Venció el préstamo")
        n += 1
    return n

