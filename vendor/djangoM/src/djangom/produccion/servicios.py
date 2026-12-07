"""Toda escritura de producción, dentro de una transacción y con su bitácora.

Orden de candados, el de djangom.inventario: primero la orden, luego las existencias con `bloquear_existencias` (antes
del primer movimiento, que toma el consecutivo del folio) y los movimientos al final.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils import timezone

from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.documentos.servicios import folio as siguiente_folio
from djangom.documentos.servicios import llamar_inventario
from djangom.formato import decimal_de
from djangom.inventario import servicios as inventario
from djangom.inventario.servicios import MAXIMO, a_cantidad
from djangom.organizacion.activa import MEZCLA, para_alta
from djangom.ventas.models import Estado as EstadoVenta

from . import consultas, costos
from .models import (
    CERO,
    MERMA_MAXIMA,
    AvanceProduccion,
    ComponenteLista,
    ConsumoMaterial,
    EstadoLista,
    EstadoOrden,
    Etapa,
    ListaMateriales,
    MaterialOrden,
    OrdenProduccion,
)

CAMPOS_ETAPA = ["nombre", "orden", "tono", "activa"]
# Después de liberar solo cambia lo que no altera materiales ni costo.
CAMPOS_SIEMPRE = {"responsable", "fecha_compromiso", "notas", "extra"}
CAMPOS_BORRADOR = {"producto", "cantidad", "venta", "almacen_materiales", "almacen_destino", "fecha"}
CAMPOS_ORDEN = ["producto", "cantidad", "venta", "responsable", "almacen_materiales", "almacen_destino", "fecha",
                "fecha_compromiso", "notas"]  # fmt: skip


def _db() -> str:
    return router.db_for_write(OrdenProduccion)


def _usuario(usuario):
    return usuario if usuario is not None and getattr(usuario, "is_authenticated", False) else None


def aviso_de_movimiento(movimiento) -> str:
    """Para djangom.inventario (registrar_documento): un movimiento suelto dejaría la orden con costos que ya no son."""
    return f"es de la orden {movimiento.referencia_texto}: revierte desde producción."


# Listas de materiales


@dataclass(frozen=True)
class DatosComponente:
    producto: object
    cantidad: Decimal
    merma: Decimal = CERO


def _revisar_producto(producto) -> None:
    if not producto.inventariable:
        raise ValidationError(f"«{producto}» no lleva inventario: en el catálogo no es inventariable.")


def _preparar_componentes(producto, componentes: list[DatosComponente]) -> list[ComponenteLista]:
    if not componentes:
        raise ValidationError("Una lista de materiales lleva al menos un componente.")
    vistos, preparados = set(), []
    for c in componentes:
        _revisar_producto(c.producto)
        if c.producto.pk == producto.pk:
            raise ValidationError(f"«{producto}» no puede ser componente de sí mismo.")
        if c.producto.pk in vistos:
            raise ValidationError(f"«{c.producto}» viene dos veces: junta sus cantidades en un renglón.")
        vistos.add(c.producto.pk)
        merma = decimal_de(c.merma, 2, f"La merma de {c.producto.codigo}", maximo=MERMA_MAXIMA)
        if merma < 0:
            raise ValidationError(f"La merma de {c.producto.codigo} no puede ser negativa.")
        cantidad = a_cantidad(c.cantidad, f"La cantidad de {c.producto.codigo}")
        preparados.append(ComponenteLista(producto=c.producto, cantidad=cantidad, merma=merma))
    return preparados


def _guardar_componentes(lista: ListaMateriales, preparados: list[ComponenteLista]) -> None:
    for componente in preparados:
        componente.lista = lista
    ComponenteLista.objects.bulk_create(preparados)


def _siguiente_version(producto) -> int:
    ultima = ListaMateriales.objects.filter(producto=producto).order_by("-version").first()
    return ultima.version + 1 if ultima else 1


def crear_lista(usuario, producto, componentes: list[DatosComponente], *, notas: str = "", extra=None) -> ListaMateriales:
    """Nueva lista en borrador con la versión que sigue del producto. No cambia la vigente hasta publicarla."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        _revisar_producto(producto)
        preparados = _preparar_componentes(producto, componentes)
        lista = ListaMateriales.objects.create(
            producto=producto, version=_siguiente_version(producto), notas=(notas or "").strip(), extra=extra or {},
            creado_por=usuario,
        )  # fmt: skip
        _guardar_componentes(lista, preparados)
        registrar(lista, usuario, Evento.CREADO, nota=f"Versión {lista.version}, {len(preparados)} componentes.")
    return lista


def _bloquear_lista(lista) -> ListaMateriales:
    return ListaMateriales.objects.select_for_update().get(pk=lista.pk)


def editar_lista(lista, usuario, *, componentes: list[DatosComponente] | None = None, notas: str | None = None,
                 extra=None) -> ListaMateriales:  # fmt: skip
    """Cambia una lista que ninguna orden ha usado. `componentes` reemplaza todos los renglones."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        lista = _bloquear_lista(lista)
        if lista.usada:
            raise ValidationError(f"{lista} ya la usó una orden: no se edita, saca una versión nueva.")
        if lista.estado == EstadoLista.RETIRADA:
            raise ValidationError(f"{lista} está retirada: saca una versión nueva.")
        if componentes is not None:
            preparados = _preparar_componentes(lista.producto, componentes)
            lista.componentes.all().delete()
            _guardar_componentes(lista, preparados)
        if notas is not None:
            lista.notas = notas.strip()
        if extra is not None:
            lista.extra = extra
        lista.save()
        registrar(lista, usuario, Evento.CAMPO, nota="Lista editada.")
    return lista


def nueva_version(lista, usuario) -> ListaMateriales:
    """Copia la lista en un borrador con la versión que sigue. Un borrador por producto: dos se pisarían al publicar."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        lista = _bloquear_lista(lista)
        borrador = ListaMateriales.objects.filter(producto=lista.producto, estado=EstadoLista.BORRADOR).first()
        if borrador is not None:
            raise ValidationError(f"{borrador} ya está en borrador: edítala o publícala.")
        nueva = ListaMateriales.objects.create(
            producto=lista.producto, version=_siguiente_version(lista.producto), notas=lista.notas, extra=lista.extra,
            creado_por=usuario,
        )  # fmt: skip
        ComponenteLista.objects.bulk_create(
            ComponenteLista(lista=nueva, producto_id=c.producto_id, cantidad=c.cantidad, merma=c.merma)
            for c in lista.componentes.all()
        )
        registrar(nueva, usuario, Evento.CREADO, nota=f"Sale de la versión {lista.version}.")
    return nueva


def publicar_lista(lista, usuario) -> ListaMateriales:
    """El borrador pasa a vigente y la que lo era queda retirada, en la misma transacción."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        lista = _bloquear_lista(lista)
        if lista.estado != EstadoLista.BORRADOR:
            raise ValidationError(f"{lista} ya está {lista.get_estado_display().lower()}: solo se publica un borrador.")
        vigente = (
            ListaMateriales.objects.select_for_update()
            .filter(producto=lista.producto, estado=EstadoLista.VIGENTE)
            .order_by("pk")
            .first()
        )
        if vigente is not None:
            _cambiar_estado_lista(vigente, EstadoLista.RETIRADA, usuario, f"La reemplaza la versión {lista.version}.")
        lista.publicada_en = timezone.now()
        _cambiar_estado_lista(lista, EstadoLista.VIGENTE, usuario, "Publicada.")
    return lista


def retirar_lista(lista, usuario, motivo: str = "") -> ListaMateriales:
    """Deja al producto sin lista vigente: sus órdenes ya no se liberan hasta publicar otra."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        lista = _bloquear_lista(lista)
        if lista.estado != EstadoLista.VIGENTE:
            raise ValidationError(f"{lista} no está vigente.")
        _cambiar_estado_lista(lista, EstadoLista.RETIRADA, usuario, (motivo or "").strip())
    return lista


def _cambiar_estado_lista(lista, estado, usuario, nota: str) -> None:
    antes = lista.estado
    lista.estado = estado
    lista.save()
    registrar(lista, usuario, Evento.ESTADO, {"estado": [antes, estado]}, nota, estado="estado")


# Etapas


def guardar_etapa(usuario, campos: dict, etapa: Etapa | None = None) -> Etapa:
    """Da de alta o cambia una etapa. No se desactiva con órdenes en piso: quedarían fuera del tablero."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        nueva = etapa is None
        etapa = Etapa() if nueva else Etapa.objects.select_for_update().get(pk=etapa.pk)
        antes = dict.fromkeys(CAMPOS_ETAPA) if nueva else foto(etapa, CAMPOS_ETAPA)
        for campo, valor in campos.items():
            if campo not in CAMPOS_ETAPA:
                raise ValueError(f"Etapa: no se escribe «{campo}» desde aquí.")
            setattr(etapa, campo, valor)
        etapa.nombre = " ".join((etapa.nombre or "").split())
        if not nueva and not etapa.activa and etapa.ordenes.filter(estado__in=EstadoOrden.vivas()).exists():
            raise ValidationError({"activa": "Tiene órdenes en piso: muévelas a otra etapa antes de desactivarla."})
        etapa.full_clean()
        etapa.save()
        registrar(etapa, usuario, Evento.CREADO if nueva else Evento.CAMPO, cambios_entre(antes, etapa, CAMPOS_ETAPA))
    return etapa


def mover_etapa(orden, etapa: Etapa, usuario) -> OrdenProduccion:
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir_viva(orden)
        if not etapa.activa:
            raise ValidationError({"etapa": "Esa etapa ya no está activa."})
        antes = orden.etapa_id
        orden.etapa = etapa
        orden.save(update_fields=["etapa", "actualizado"])
        registrar(orden, usuario, Evento.CAMPO, {"etapa": [antes, etapa.pk]}, f"Pasó a {etapa.nombre}.")
    return orden


# Órdenes


def _bloquear(orden) -> OrdenProduccion:
    return OrdenProduccion.objects.select_for_update().get(pk=orden.pk)


def _exigir_viva(orden) -> None:
    if not orden.viva:
        raise ValidationError(f"La orden {orden.folio} está {orden.get_estado_display().lower()}.")


def _revisar_venta(venta, organizacion) -> None:
    if venta is None:
        return
    if venta.estado == EstadoVenta.CANCELADA:
        raise ValidationError({"venta": f"La venta {venta} está cancelada."})
    if venta.organizacion_id and organizacion is not None and venta.organizacion_id != organizacion.pk:
        raise ValidationError({"venta": MEZCLA})


def crear_orden(usuario, producto, cantidad, *, almacen_materiales=None, almacen_destino=None, venta=None,
                responsable=None, fecha=None, fecha_compromiso=None, notas: str = "", extra=None,
                organizacion=None) -> OrdenProduccion:  # fmt: skip
    """Orden en borrador con su folio. Sin almacén, el por defecto. Con venta, va en la organización de la venta; sin
    ella, la activa."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        _revisar_producto(producto)
        cantidad = a_cantidad(cantidad)
        if organizacion is None:
            de_la_venta = venta is not None and venta.organizacion_id is not None
            organizacion = para_alta(usuario, exigir=not de_la_venta) or (venta.organizacion if de_la_venta else None)
        _revisar_venta(venta, organizacion)
        fecha = fecha or timezone.localdate()
        orden = OrdenProduccion(
            organizacion=organizacion, producto=producto, cantidad=cantidad, venta=venta, responsable=responsable,
            almacen_materiales=almacen_materiales or inventario.almacen_por_defecto(),
            almacen_destino=almacen_destino or inventario.almacen_por_defecto(),
            fecha=fecha, fecha_compromiso=fecha_compromiso, notas=(notas or "").strip(), extra=extra or {},
            creado_por=usuario,
        )  # fmt: skip
        orden.folio = siguiente_folio("PRODUCCION_SERIE", "produccion", "PRODUCCION_PREFIJO", "OP-", fecha, organizacion)
        orden.save()
        registrar(orden, usuario, Evento.CREADO, nota=f"Orden {orden.folio}.", datos={"producto": producto.pk})
    return orden


def editar_orden(orden, usuario, campos: dict) -> OrdenProduccion:
    """Después de liberar solo cambian responsable, compromiso, notas y `extra`: lo demás ya está congelado."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado in (EstadoOrden.TERMINADA, EstadoOrden.CANCELADA):
            raise ValidationError(f"La orden {orden.folio} ya está {orden.get_estado_display().lower()}.")
        permitidos = CAMPOS_SIEMPRE | (CAMPOS_BORRADOR if orden.estado == EstadoOrden.BORRADOR else set())
        for campo in set(campos) - permitidos:
            if campo not in CAMPOS_SIEMPRE | CAMPOS_BORRADOR:
                raise ValueError(f"Orden: no se escribe «{campo}» desde aquí.")
            raise ValidationError({campo: "Ya no cambia: la orden está liberada."})
        antes = foto(orden, CAMPOS_ORDEN)
        for campo, valor in campos.items():
            setattr(orden, campo, valor)
        if "cantidad" in campos:
            orden.cantidad = a_cantidad(orden.cantidad)
        if "producto" in campos:
            _revisar_producto(orden.producto)
        if "venta" in campos:
            _revisar_venta(orden.venta, orden.organizacion)
        orden.notas = (orden.notas or "").strip()
        orden.save()
        registrar(orden, usuario, Evento.CAMPO, cambios_entre(antes, orden, CAMPOS_ORDEN))
    return orden


def liberar(orden, usuario) -> OrdenProduccion:
    """Congela la lista vigente del producto en los materiales de la orden, con el costo de referencia de hoy, y la pone
    en la primera etapa activa. Desde aquí la lista cuenta como usada."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado != EstadoOrden.BORRADOR:
            raise ValidationError(f"La orden {orden.folio} ya está {orden.get_estado_display().lower()}.")
        for almacen in (orden.almacen_materiales, orden.almacen_destino):
            if not almacen.activo:
                raise ValidationError(f"El almacén «{almacen}» está inactivo.")
        lista = consultas.lista_vigente(orden.producto)
        if lista is None:
            raise ValidationError(f"«{orden.producto}» no tiene lista de materiales vigente.")
        materiales = []
        for componente in lista.componentes.select_related("producto"):
            requerido = costos.requerido(componente.cantidad, componente.merma, orden.cantidad)
            if requerido > MAXIMO:
                raise ValidationError(f"Lo requerido de {componente.producto.codigo} no cabe en el inventario.")
            materiales.append(MaterialOrden(
                orden=orden, producto=componente.producto, por_unidad=componente.cantidad, merma=componente.merma,
                requerido=requerido, costo_estandar=costos.redondear(componente.producto.costo or CERO),
            ))  # fmt: skip
        MaterialOrden.objects.bulk_create(materiales)
        orden.lista = lista
        orden.etapa = Etapa.objects.filter(activa=True).order_by("orden", "pk").first()
        orden.estado = EstadoOrden.LIBERADA
        orden.liberada_en = timezone.now()
        orden.save()
        registrar(orden, usuario, Evento.ESTADO, {"estado": [EstadoOrden.BORRADOR, orden.estado]},
                  f"Con la lista {lista}.", estado="estado", datos={"lista": lista.pk})  # fmt: skip
    return orden


def _materiales(orden) -> list[MaterialOrden]:
    """En orden de producto, el de los candados de djangom.inventario."""
    return list(orden.materiales.select_related("producto").prefetch_related("consumos").order_by("producto_id"))


def reservar_materiales(orden, usuario, *, parcial: bool = False) -> dict:
    """Aparta en el almacén de materiales lo que le falta apartar a cada material. Todo o nada, salvo con `parcial`, que
    aparta lo que haya. Repetirla no duplica. Devuelve {"reservado": {código: cantidad}, "faltante": {código: cantidad}}."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir_viva(orden)
        materiales = _materiales(orden)
        almacen = orden.almacen_materiales
        existencias = inventario.bloquear_existencias([(m.producto, almacen) for m in materiales])
        propios = consultas.reservado_de(orden)
        hecho, faltante = {}, {}
        for material in materiales:
            quiere = max(material.pendiente - propios.get(material.producto_id, CERO), CERO)
            if quiere <= 0:
                continue
            libre = max(existencias[(material.producto_id, almacen.pk)].disponible, CERO)
            toma = min(quiere, libre) if parcial else quiere
            if toma > 0:
                llamar_inventario(inventario.reservar, material.producto, almacen, toma, referencia=orden, usuario=usuario)
                hecho[material.producto.codigo] = toma
            if quiere > toma:
                faltante[material.producto.codigo] = quiere - toma
        if hecho:
            registrar(orden, usuario, Evento.NOTA, nota=f"Reservó {len(hecho)} material(es).")
    return {"reservado": hecho, "faltante": faltante}


def soltar_reservas(orden, usuario) -> Decimal:
    """Libera lo que la orden tiene apartado, sin tocar existencias."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        total = inventario.liberar(orden, usuario=usuario, motivo=f"Liberada por {orden.folio}"[:200])
        if total:
            registrar(orden, usuario, Evento.NOTA, nota="Soltó sus reservas.")
    return total


@dataclass(frozen=True)
class DatosConsumo:
    material: MaterialOrden
    cantidad: Decimal
    es_merma: bool = False
    nota: str = ""


def consumir(orden, usuario, partidas: list[DatosConsumo]) -> list[ConsumoMaterial]:
    """Una salida de inventario por renglón, al promedio del almacén. Todo o nada: si un material no alcanza, nada sale.
    Lo normal llega hasta lo pendiente; lo de más se registra con `es_merma`, para que la diferencia quede explicada."""
    usuario = _usuario(usuario)
    if not partidas:
        raise ValidationError("Di qué material se consume.")
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir_viva(orden)
        por_pk = {m.pk: m for m in _materiales(orden)}
        if any(p.material.pk not in por_pk for p in partidas):
            raise ValidationError("Ese material no es de esta orden.")
        ordenadas = sorted(partidas, key=lambda p: (por_pk[p.material.pk].producto_id, p.material.pk))
        almacen = orden.almacen_materiales
        inventario.bloquear_existencias([(por_pk[p.material.pk].producto, almacen) for p in ordenadas])
        hechos = []
        pedido: dict[int, Decimal] = {}
        for partida in ordenadas:
            material = por_pk[partida.material.pk]
            cantidad = a_cantidad(partida.cantidad, f"La cantidad de {material.producto.codigo}")
            if not partida.es_merma:
                pedido[material.pk] = pedido.get(material.pk, CERO) + cantidad
                if pedido[material.pk] > material.pendiente:
                    raise ValidationError(
                        f"De {material.producto.codigo} solo faltan {inventario.n(material.pendiente)}: lo demás va "
                        "como merma."
                    )
            motivo = f"{'Merma' if partida.es_merma else 'Consumo'} de {orden.folio}"
            movimiento = llamar_inventario(
                inventario.salida, material.producto, almacen, cantidad, referencia=orden, usuario=usuario,
                motivo=motivo,
            )  # fmt: skip
            hechos.append(ConsumoMaterial.objects.create(
                material=material, cantidad=cantidad, es_merma=partida.es_merma, costo_unitario=movimiento.costo_unitario,
                importe=costos.importe(cantidad, movimiento.costo_unitario), movimiento=movimiento,
                nota=(partida.nota or "").strip()[:200], usuario=usuario,
            ))  # fmt: skip
        if orden.estado == EstadoOrden.LIBERADA:
            orden.estado, orden.iniciada_en = EstadoOrden.EN_PROCESO, timezone.now()
            orden.save(update_fields=["estado", "iniciada_en", "actualizado"])
            registrar(orden, usuario, Evento.ESTADO, {"estado": [EstadoOrden.LIBERADA, orden.estado]}, estado="estado")
        registrar(orden, usuario, Evento.NOTA, nota=f"{len(hechos)} salida(s) de material.")
    return hechos


def _revertir(movimiento, usuario, motivo: str):
    return llamar_inventario(inventario.revertir, movimiento, usuario, motivo, desde_documento=True)


def revertir_consumo(consumo, usuario, motivo: str) -> ConsumoMaterial:
    """Devuelve al almacén una salida mal capturada. No si su costo ya entró dentro del producto: primero el avance."""
    usuario = _usuario(usuario)
    motivo = (motivo or "").strip()
    with transaction.atomic(using=_db()):
        orden = _bloquear(consumo.material.orden)
        _exigir_viva(orden)
        consumo = ConsumoMaterial.objects.select_for_update().get(pk=consumo.pk)
        if consumo.reverso_id is not None:
            raise ValidationError("Ese consumo ya se revirtió.")
        bolsa = next(b for b in consultas.bolsas_de(orden) if b.clave == str(consumo.material_id))
        if consumo.importe > bolsa.pendiente:
            raise ValidationError("Su costo ya entró al inventario con un avance: revierte el avance primero.")
        inventario.bloquear_existencias([(consumo.material.producto, orden.almacen_materiales)])
        consumo.reverso = _revertir(consumo.movimiento, usuario, motivo)
        consumo.save(update_fields=["reverso"])
        registrar(orden, usuario, Evento.NOTA, nota=f"Revirtió el consumo {consumo.movimiento.folio}: {motivo}")
    return consumo


def registrar_avance(orden, usuario, cantidad, *, terminar: bool = False, nota: str = "") -> AvanceProduccion:
    """Entra producto al almacén de destino al costo que absorbe (`costos.absorber`). Al llegar a la cantidad de la orden
    o con `terminar`, es el avance final: absorbe todo lo que quede y cierra la orden."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir_viva(orden)
        cantidad = a_cantidad(cantidad)
        bolsas = consultas.bolsas_de(orden)
        if not any(b.importe > 0 or b.consumido > 0 for b in bolsas):
            raise ValidationError("Aún no se consume material: el producto entraría sin costo.")
        producido = orden.producido
        final = terminar or producido + cantidad >= orden.cantidad
        desglose = costos.absorber(bolsas, orden.cantidad, producido, cantidad, final)
        importe = sum(desglose.values(), CERO)
        unitario = costos.costo_unitario(importe, cantidad)
        destino = orden.almacen_destino
        inventario.bloquear_existencias([(orden.producto, destino)])
        movimiento = llamar_inventario(
            inventario.entrada, orden.producto, destino, cantidad, unitario, referencia=orden, usuario=usuario,
            motivo=f"Producción de {orden.folio}",
        )  # fmt: skip
        avance = AvanceProduccion.objects.create(
            orden=orden, cantidad=cantidad, costo_unitario=unitario, importe=importe,
            desglose={k: str(v) for k, v in desglose.items()}, movimiento=movimiento,
            nota=(nota or "").strip()[:200], usuario=usuario,
        )  # fmt: skip
        registrar(orden, usuario, Evento.NOTA, nota=f"Avance de {inventario.n(cantidad)} a {unitario} c/u.")
        if final:
            _cerrar(orden, usuario)
    return avance


def _cerrar(orden, usuario) -> None:
    inventario.liberar(orden, usuario=usuario, motivo=f"Terminó {orden.folio}"[:200])
    antes = orden.estado
    orden.estado, orden.terminada_en = EstadoOrden.TERMINADA, timezone.now()
    orden.save(update_fields=["estado", "terminada_en", "actualizado"])
    registrar(orden, usuario, Evento.ESTADO, {"estado": [antes, orden.estado]}, estado="estado")


def terminar(orden, usuario) -> OrdenProduccion:
    """Cierra en corto una orden que ya produjo algo. Lo consumido sin absorber no entra a nada y queda como variación:
    los avances ya entraron al libro a su costo y un movimiento no se edita."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir_viva(orden)
        if orden.producido <= 0:
            raise ValidationError("No ha producido nada: registra un avance o cancela la orden.")
        _cerrar(orden, usuario)
    return orden


def revertir_avance(avance, usuario, motivo: str) -> AvanceProduccion:
    """Saca del almacén un avance mal capturado y su costo vuelve a la bolsa. Una orden terminada ya no: se cancela."""
    usuario = _usuario(usuario)
    motivo = (motivo or "").strip()
    with transaction.atomic(using=_db()):
        orden = _bloquear(avance.orden)
        _exigir_viva(orden)
        avance = AvanceProduccion.objects.select_for_update().get(pk=avance.pk)
        if avance.reverso_id is not None:
            raise ValidationError("Ese avance ya se revirtió.")
        inventario.bloquear_existencias([(orden.producto, orden.almacen_destino)])
        avance.reverso = _revertir(avance.movimiento, usuario, motivo)
        avance.save(update_fields=["reverso"])
        registrar(orden, usuario, Evento.NOTA, nota=f"Revirtió el avance {avance.movimiento.folio}: {motivo}")
    return avance


def cancelar(orden, usuario, motivo: str) -> OrdenProduccion:
    """Devuelve materiales, saca el producto y libera reservas con renglones nuevos del libro; todo o nada. Si el
    producto ya se vendió, la reversa no alcanza y la orden no se cancela. También aplica a una orden terminada."""
    usuario = _usuario(usuario)
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se cancela la orden."})
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado == EstadoOrden.CANCELADA:
            raise ValidationError(f"La orden {orden.folio} ya está cancelada.")
        avances = list(orden.avances.filter(reverso__isnull=True).select_related("movimiento").order_by("-pk"))
        consumos = list(
            ConsumoMaterial.objects.filter(material__orden=orden, reverso__isnull=True)
            .select_related("movimiento", "material__producto")
            .order_by("material__producto_id", "-pk")
        )
        pares = [(c.material.producto, orden.almacen_materiales) for c in consumos]
        if avances:
            pares.append((orden.producto, orden.almacen_destino))
        inventario.bloquear_existencias(pares)
        texto = f"Cancelación de {orden.folio}: {motivo}"
        for fila in [*avances, *consumos]:
            fila.reverso = _revertir(fila.movimiento, usuario, texto)
            fila.save(update_fields=["reverso"])
        inventario.liberar(orden, usuario=usuario, motivo=f"Cancelación de {orden.folio}"[:200])
        antes = orden.estado
        orden.estado, orden.cancelada_en, orden.cancelada_por = EstadoOrden.CANCELADA, timezone.now(), usuario
        orden.motivo_cancelacion = motivo
        orden.save()
        registrar(orden, usuario, Evento.ESTADO, {"estado": [antes, orden.estado]}, motivo, estado="estado")
    return orden
