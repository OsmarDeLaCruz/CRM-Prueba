"""Acciones de producción: todo lo que hace el módulo, para que un agente lo maneje entero.

Eventos: lista_creada, lista_editada, lista_versionada, lista_publicada, lista_retirada, etapa_guardada, creada, editada,
liberada, reservada, reservas_soltadas, material_consumido, consumo_revertido, avance_registrado, avance_revertido,
terminada, cancelada y etapa_cambiada, todos con el prefijo `produccion.`. Un avance que cierra la orden publica
`produccion.avance_registrado` con `estado: terminada` en la salida.
"""

from datetime import date
from decimal import Decimal
from typing import Literal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.acciones.registro import Repetida
from djangom.catalogo.models import Producto
from djangom.contactos.forms import nombre_de_usuario
from djangom.inventario.models import Almacen
from djangom.ventas.models import Venta

from . import consultas, servicios
from .apps import MODULO
from .models import (
    AvanceProduccion,
    ConsumoMaterial,
    EstadoOrden,
    Etapa,
    ListaMateriales,
    MaterialOrden,
    OrdenProduccion,
)
from .servicios import DatosComponente, DatosConsumo

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
TonoIn = Literal["neutro", "activo", "aviso", "bien", "error"]
EstadoOrdenIn = Literal["borrador", "liberada", "en_proceso", "terminada", "cancelada"]
EstadoListaIn = Literal["borrador", "vigente", "retirada"]

SIN_ACCION = {
    "aviso_de_movimiento": "lo llama djangom.inventario para explicar por qué no revierte un movimiento de la orden",
}


class SinEntrada(Entrada):
    pass


class IdIn(Entrada):
    id: int


# Lo que comparten las salidas


def _texto(valor) -> str | None:
    return None if valor is None else f"{valor:f}"


def _momento(valor) -> str | None:
    return None if valor is None else valor.isoformat()


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": nombre_de_usuario(usuario)}


def _salida(o: OrdenProduccion) -> dict:
    return {"id": o.pk, "folio": o.folio, "texto": o.folio, "estado": o.estado, "etapa": o.etapa_id,
            "cantidad": _texto(o.cantidad), "producido": _texto(o.producido)}  # fmt: skip


def resumen(o: OrdenProduccion) -> dict:
    """Una orden como la pinta la fila de la lista."""
    return {
        **_salida(o),
        "producto": {"id": o.producto_id, "codigo": o.producto.codigo, "nombre": o.producto.nombre},
        "etapa_nombre": o.etapa.nombre if o.etapa_id else None,
        "responsable": _persona(o.responsable),
        "venta": None if o.venta_id is None else {"id": o.venta_id, "folio": str(o.venta)},
        "fecha": o.fecha.isoformat(),
        "fecha_compromiso": o.fecha_compromiso.isoformat() if o.fecha_compromiso else None,
    }


def _costos_json(o: OrdenProduccion) -> dict:
    r = consultas.costos_de(o)
    return {
        "estandar_total": _texto(r.estandar_total), "real": _texto(r.real), "absorbido": _texto(r.absorbido),
        "sin_absorber": _texto(r.sin_absorber), "producido": _texto(r.producido),
        "costo_unitario": _texto(r.costo_unitario), "estandar_producido": _texto(r.variacion.estandar),
        "diferencia": _texto(r.variacion.diferencia), "fraccion": _texto(r.variacion.fraccion),
    }  # fmt: skip


def _lista_json(lista: ListaMateriales) -> dict:
    return {"id": lista.pk, "texto": str(lista), "producto": lista.producto_id, "version": lista.version,
            "estado": lista.estado}  # fmt: skip


def _lista_detalle_json(lista: ListaMateriales) -> dict:
    return {
        **_lista_json(lista),
        "usada": lista.usada,
        "notas": lista.notas,
        "componentes": [
            {"producto": c.producto_id, "codigo": c.producto.codigo, "cantidad": _texto(c.cantidad),
             "merma": _texto(c.merma)}
            for c in lista.componentes.select_related("producto")
        ],
    }  # fmt: skip


def _faltante_json(f: consultas.Faltante) -> dict:
    return {
        "producto": f.producto.pk, "codigo": f.producto.codigo, "requerido": _texto(f.requerido),
        "salido": _texto(f.salido), "pendiente": _texto(f.pendiente), "reservado": _texto(f.reservado),
        "existencia": _texto(f.existencia), "disponible": _texto(f.disponible), "faltante": _texto(f.faltante),
    }  # fmt: skip


# Resolver ids: lo mismo que un formulario limitaría con sus opciones


def _producto(pk: int) -> Producto:
    producto = Producto.objects.filter(pk=pk, activo=True).first()
    if producto is None:
        raise ValidationError({"producto": "Ese producto no existe o está archivado."})
    return producto


def _almacen(pk: int | None, campo: str) -> Almacen | None:
    if pk is None:
        return None
    almacen = Almacen.objects.filter(pk=pk, activo=True).first()
    if almacen is None:
        raise ValidationError({campo: "Ese almacén no existe o está inactivo."})
    return almacen


def _responsable(pk: int | None):
    if pk is None:
        return None
    persona = get_user_model().objects.filter(pk=pk, is_active=True).first()
    if persona is None:
        raise ValidationError({"responsable": "Esa persona no existe."})
    return persona


def _venta(usuario, pk: int | None):
    return None if pk is None else permisos.obtener(usuario, Venta, pk=pk)


def _etapa(pk: int) -> Etapa:
    etapa = Etapa.objects.filter(pk=pk).first()
    if etapa is None:
        raise ValidationError({"etapa": "Esa etapa no existe."})
    return etapa


# Listas de materiales


class ComponenteIn(Entrada):
    producto: int
    cantidad: Decimal = Field(description="Por unidad del producto.")
    merma: Decimal = Field(Decimal("0"), description="Merma esperada en %, de 0 a 100.")


def _componentes(entrada: list[ComponenteIn]) -> list[DatosComponente]:
    return [DatosComponente(_producto(c.producto), c.cantidad, c.merma) for c in entrada]


class CrearListaIn(Entrada):
    producto: int
    componentes: list[ComponenteIn]
    notas: str = ""
    extra: dict = Field(default_factory=dict)


@accion("produccion.crear_lista", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearListaIn,
        evento="produccion.lista_creada", servicio=servicios.crear_lista)  # fmt: skip
def crear_lista(usuario, datos: CrearListaIn):
    """Nueva lista en borrador, con la versión que sigue del producto."""
    lista = servicios.crear_lista(
        usuario, _producto(datos.producto), _componentes(datos.componentes), notas=datos.notas, extra=datos.extra
    )
    return _lista_json(lista)


class EditarListaIn(Entrada):
    """Solo cambia lo que viene; `componentes` reemplaza todos los renglones."""

    id: int
    componentes: list[ComponenteIn] | None = None
    notas: str | None = None
    extra: dict | None = None


@accion("produccion.editar_lista", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarListaIn, modelo=ListaMateriales,
        evento="produccion.lista_editada", servicio=servicios.editar_lista)  # fmt: skip
def editar_lista(usuario, lista: ListaMateriales, datos: EditarListaIn):
    """Cambia una lista que ninguna orden ha usado. La usada se rechaza: saca una versión con nueva_version."""
    componentes = None if datos.componentes is None else _componentes(datos.componentes)
    return _lista_json(
        servicios.editar_lista(lista, usuario, componentes=componentes, notas=datos.notas, extra=datos.extra)
    )


@accion("produccion.nueva_version", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=ListaMateriales,
        evento="produccion.lista_versionada", servicio=servicios.nueva_version)  # fmt: skip
def nueva_version(usuario, lista: ListaMateriales, datos: IdIn):
    """Copia la lista en un borrador con la versión que sigue. Un borrador por producto."""
    return _lista_json(servicios.nueva_version(lista, usuario))


@accion("produccion.publicar_lista", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=ListaMateriales,
        evento="produccion.lista_publicada", servicio=servicios.publicar_lista)  # fmt: skip
def publicar_lista(usuario, lista: ListaMateriales, datos: IdIn):
    """El borrador pasa a vigente y la vigente anterior queda retirada."""
    return _lista_json(servicios.publicar_lista(lista, usuario))


class RetirarListaIn(Entrada):
    id: int
    motivo: str = Field("", max_length=500)


@accion("produccion.retirar_lista", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=RetirarListaIn,
        modelo=ListaMateriales, evento="produccion.lista_retirada", servicio=servicios.retirar_lista)  # fmt: skip
def retirar_lista(usuario, lista: ListaMateriales, datos: RetirarListaIn):
    """Deja al producto sin lista vigente: sus órdenes en borrador no se liberan hasta publicar otra."""
    return _lista_json(servicios.retirar_lista(lista, usuario, datos.motivo))


class ListasIn(PaginaIn):
    producto: int | None = None
    estado: EstadoListaIn | None = None


@accion("produccion.listas", permiso=VER, efecto=Efecto.LEE, entrada=ListasIn)
def listas(usuario, datos: ListasIn):
    """Las listas de materiales, por producto y estado."""
    qs = ListaMateriales.objects.select_related("producto")
    if datos.producto is not None:
        qs = qs.filter(producto=datos.producto)
    if datos.estado is not None:
        qs = qs.filter(estado=datos.estado)
    filas, pagina = paginar(qs, datos)
    return {"listas": [_lista_json(lista) for lista in filas], **pagina}


@accion("produccion.lista_detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=ListaMateriales)
def lista_detalle(usuario, lista: ListaMateriales, datos: IdIn):
    """Una lista con sus componentes y si ya la usó una orden."""
    return _lista_detalle_json(lista)


# Etapas


class GuardarEtapaIn(Entrada):
    """Sin `id` da de alta; con `id` solo cambian los campos que vienen."""

    id: int | None = None
    nombre: str = Field("", max_length=60)
    orden: int = Field(0, ge=0)
    tono: TonoIn = "neutro"
    activa: bool = True


def _etapa_json(e: Etapa) -> dict:
    return {"id": e.pk, "nombre": e.nombre, "orden": e.orden, "tono": e.tono, "activa": e.activa}


@accion("produccion.guardar_etapa", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=GuardarEtapaIn,
        evento="produccion.etapa_guardada", servicio=servicios.guardar_etapa)  # fmt: skip
def guardar_etapa(usuario, datos: GuardarEtapaIn):
    """Da de alta o cambia una etapa del tablero. No se desactiva con órdenes en piso."""
    etapa = _etapa(datos.id) if datos.id is not None else None
    campos = {n: getattr(datos, n) for n in datos.model_fields_set - {"id"}}
    if etapa is None:
        campos = {"orden": datos.orden, "tono": datos.tono, "activa": datos.activa, **campos}
    return _etapa_json(servicios.guardar_etapa(usuario, campos, etapa))


@accion("produccion.etapas", permiso=VER, efecto=Efecto.LEE, entrada=SinEntrada)
def etapas(usuario, datos: SinEntrada):
    """Las etapas del tablero, en su orden."""
    return {"etapas": [_etapa_json(e) for e in Etapa.objects.all()]}


# Órdenes


class CrearIn(Entrada):
    producto: int
    cantidad: Decimal
    almacen_materiales: int | None = Field(None, description="Sin él, el almacén por defecto.")
    almacen_destino: int | None = Field(None, description="Sin él, el almacén por defecto.")
    venta: int | None = Field(None, description="Venta de origen, opcional.")
    responsable: int | None = None
    fecha: date | None = None
    fecha_compromiso: date | None = None
    notas: str = ""
    extra: dict = Field(default_factory=dict)


@accion("produccion.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="produccion.creada",
        servicio=servicios.crear_orden)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Abre una orden en borrador con su folio. Con venta de origen, en la organización de la venta."""
    orden = servicios.crear_orden(
        usuario, _producto(datos.producto), datos.cantidad,
        almacen_materiales=_almacen(datos.almacen_materiales, "almacen_materiales"),
        almacen_destino=_almacen(datos.almacen_destino, "almacen_destino"), venta=_venta(usuario, datos.venta),
        responsable=_responsable(datos.responsable), fecha=datos.fecha, fecha_compromiso=datos.fecha_compromiso,
        notas=datos.notas, extra=datos.extra,
    )  # fmt: skip
    return _salida(orden)


class EditarIn(Entrada):
    """Solo cambian los campos que vienen; `null` quita los opcionales. Después de liberar solo cambian responsable,
    compromiso, notas y `extra`."""

    id: int
    producto: int | None = None
    cantidad: Decimal | None = None
    almacen_materiales: int | None = None
    almacen_destino: int | None = None
    venta: int | None = None
    responsable: int | None = None
    fecha: date | None = None
    fecha_compromiso: date | None = None
    notas: str | None = None
    extra: dict | None = None


@accion("produccion.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=OrdenProduccion,
        evento="produccion.editada", servicio=servicios.editar_orden)  # fmt: skip
def editar(usuario, o: OrdenProduccion, datos: EditarIn):
    """Cambia los datos de una orden abierta."""
    campos = {n: getattr(datos, n) for n in datos.model_fields_set - {"id"}}
    for requerido in ("producto", "cantidad", "almacen_materiales", "almacen_destino", "fecha"):
        if requerido in campos and campos[requerido] is None:
            raise ValidationError({requerido: "Este dato no se puede quitar."})
    if campos.get("producto") is not None:
        campos["producto"] = _producto(campos["producto"])
    for almacen in ("almacen_materiales", "almacen_destino"):
        if almacen in campos:
            campos[almacen] = _almacen(campos[almacen], almacen)
    if "venta" in campos:
        campos["venta"] = _venta(usuario, campos["venta"])
    if "responsable" in campos:
        campos["responsable"] = _responsable(campos["responsable"])
    return _salida(servicios.editar_orden(o, usuario, campos))


@accion("produccion.liberar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=OrdenProduccion,
        evento="produccion.liberada", servicio=servicios.liberar)  # fmt: skip
def liberar(usuario, o: OrdenProduccion, datos: IdIn):
    """Congela la lista vigente en los materiales de la orden y la pone en la primera etapa."""
    if o.estado == EstadoOrden.LIBERADA:
        return Repetida(_salida(o), "Ya estaba liberada.")
    return _salida(servicios.liberar(o, usuario))


class ReservarIn(Entrada):
    id: int
    parcial: bool = Field(False, description="Aparta lo que haya; sin él, todo o nada.")


@accion("produccion.reservar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReservarIn, modelo=OrdenProduccion,
        evento="produccion.reservada", servicio=servicios.reservar_materiales)  # fmt: skip
def reservar(usuario, o: OrdenProduccion, datos: ReservarIn):
    """Aparta en el almacén de materiales lo que le falta apartar. Repetirla no duplica."""
    hecho = servicios.reservar_materiales(o, usuario, parcial=datos.parcial)
    return {
        **_salida(o),
        "reservado": {k: _texto(v) for k, v in hecho["reservado"].items()},
        "faltante": {k: _texto(v) for k, v in hecho["faltante"].items()},
    }


@accion("produccion.soltar_reservas", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=OrdenProduccion,
        evento="produccion.reservas_soltadas", servicio=servicios.soltar_reservas)  # fmt: skip
def soltar_reservas(usuario, o: OrdenProduccion, datos: IdIn):
    """Libera lo que la orden tiene apartado, sin tocar existencias."""
    return {**_salida(o), "liberado": _texto(servicios.soltar_reservas(o, usuario))}


class PartidaConsumoIn(Entrada):
    material: int = Field(description="Id del material de la orden (produccion.detalle).")
    cantidad: Decimal
    es_merma: bool = Field(False, description="Se echó a perder: cuesta, pero no cubre unidades.")
    nota: str = Field("", max_length=200)


class ConsumirIn(Entrada):
    id: int
    partidas: list[PartidaConsumoIn] = Field(min_length=1)


@accion("produccion.consumir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ConsumirIn, modelo=OrdenProduccion,
        evento="produccion.material_consumido", servicio=servicios.consumir)  # fmt: skip
def consumir(usuario, o: OrdenProduccion, datos: ConsumirIn):
    """Saca materiales del almacén. Todo o nada; lo que pase de lo requerido va con es_merma."""
    materiales = MaterialOrden.objects.filter(orden=o).in_bulk([p.material for p in datos.partidas])
    if len(materiales) != len({p.material for p in datos.partidas}):
        raise ValidationError({"material": "Ese material no es de esta orden."})
    partidas = [DatosConsumo(materiales[p.material], p.cantidad, p.es_merma, p.nota) for p in datos.partidas]
    hechos = servicios.consumir(o, usuario, partidas)
    o.refresh_from_db()
    return {**_salida(o), "consumos": [
        {"id": c.pk, "material": c.material_id, "cantidad": _texto(c.cantidad), "es_merma": c.es_merma,
         "costo_unitario": _texto(c.costo_unitario), "movimiento": c.movimiento.folio}
        for c in hechos
    ]}  # fmt: skip


class RevertirConsumoIn(Entrada):
    id: int
    consumo: int
    motivo: str = Field(min_length=1, max_length=200)


@accion("produccion.revertir_consumo", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=RevertirConsumoIn,
        modelo=OrdenProduccion, evento="produccion.consumo_revertido", servicio=servicios.revertir_consumo)  # fmt: skip
def revertir_consumo(usuario, o: OrdenProduccion, datos: RevertirConsumoIn):
    """Devuelve al almacén una salida mal capturada. Si su costo ya entró con un avance, primero revierte el avance."""
    consumo = ConsumoMaterial.objects.filter(pk=datos.consumo, material__orden=o).first()
    if consumo is None:
        raise ValidationError({"consumo": "Ese consumo no es de esta orden."})
    c = servicios.revertir_consumo(consumo, usuario, datos.motivo)
    return {**_salida(o), "consumo": c.pk, "reverso": c.reverso.folio}


class AvanceIn(Entrada):
    id: int
    cantidad: Decimal
    terminar: bool = Field(False, description="Es el último aunque no llegue a la cantidad: absorbe todo y cierra.")
    nota: str = Field("", max_length=200)


@accion("produccion.registrar_avance", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AvanceIn, modelo=OrdenProduccion,
        evento="produccion.avance_registrado", servicio=servicios.registrar_avance)  # fmt: skip
def registrar_avance(usuario, o: OrdenProduccion, datos: AvanceIn):
    """Da de alta producto al costo que le toca. Al llegar a la cantidad de la orden, la termina."""
    a = servicios.registrar_avance(o, usuario, datos.cantidad, terminar=datos.terminar, nota=datos.nota)
    o.refresh_from_db()
    return {**_salida(o), "avance": a.pk, "costo_unitario": _texto(a.costo_unitario), "importe": _texto(a.importe),
            "movimiento": a.movimiento.folio}  # fmt: skip


class RevertirAvanceIn(Entrada):
    id: int
    avance: int
    motivo: str = Field(min_length=1, max_length=200)


@accion("produccion.revertir_avance", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=RevertirAvanceIn,
        modelo=OrdenProduccion, evento="produccion.avance_revertido", servicio=servicios.revertir_avance)  # fmt: skip
def revertir_avance(usuario, o: OrdenProduccion, datos: RevertirAvanceIn):
    """Saca del almacén un avance mal capturado; su costo vuelve a la orden. Una terminada se cancela."""
    avance = AvanceProduccion.objects.filter(pk=datos.avance, orden=o).first()
    if avance is None:
        raise ValidationError({"avance": "Ese avance no es de esta orden."})
    a = servicios.revertir_avance(avance, usuario, datos.motivo)
    return {**_salida(o), "avance": a.pk, "reverso": a.reverso.folio}


@accion("produccion.terminar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=OrdenProduccion,
        evento="produccion.terminada", servicio=servicios.terminar)  # fmt: skip
def terminar(usuario, o: OrdenProduccion, datos: IdIn):
    """Cierra en corto una orden que ya produjo algo. Lo consumido sin absorber queda como variación."""
    if o.estado == EstadoOrden.TERMINADA:
        return Repetida(_salida(o), "Ya estaba terminada.")
    return _salida(servicios.terminar(o, usuario))


class CancelarIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=1000)


@accion("produccion.cancelar", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=CancelarIn, modelo=OrdenProduccion,
        evento="produccion.cancelada", servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, o: OrdenProduccion, datos: CancelarIn):
    """Revierte avances y consumos en el libro y libera reservas; todo o nada. Si el producto ya salió, se rechaza."""
    if o.estado == EstadoOrden.CANCELADA:
        return Repetida(_salida(o), "Ya estaba cancelada.")
    return _salida(servicios.cancelar(o, usuario, datos.motivo))


class MoverIn(Entrada):
    id: int
    etapa: int = Field(description="Id de produccion.etapas.")


@accion("produccion.mover_etapa", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=MoverIn, modelo=OrdenProduccion,
        evento="produccion.etapa_cambiada", servicio=servicios.mover_etapa)  # fmt: skip
def mover_etapa(usuario, o: OrdenProduccion, datos: MoverIn):
    """Pasa una orden en piso a otra columna del tablero. No toca inventario."""
    if o.etapa_id == datos.etapa:
        return Repetida(_salida(o), "Ya estaba en esa etapa.")
    return _salida(servicios.mover_etapa(o, _etapa(datos.etapa), usuario))


# Lecturas de órdenes


class ListadoIn(PeriodoIn, PaginaIn):
    q: str = ""
    estado: EstadoOrdenIn | None = None
    producto: int | None = None
    responsable: int | None = None
    etapa: int | None = None
    venta: int | None = None


@accion("produccion.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Las órdenes con los filtros de la lista. El periodo es por fecha de la orden."""
    params = {
        **datos.parametros(), "q": datos.q, "estado": datos.estado or "", "producto": datos.producto or "",
        "responsable": datos.responsable or "", "etapa": datos.etapa or "", "venta": datos.venta or "",
    }  # fmt: skip
    qs, filtros, _ = consultas.filtrar(usuario, params)
    filas, pagina = paginar(qs, datos)
    return {"ordenes": [resumen(o) for o in filas], "aviso": filtros["aviso"], **pagina}


@accion("produccion.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=OrdenProduccion)
def detalle(usuario, o: OrdenProduccion, datos: IdIn):
    """Una orden con sus materiales, consumos, avances y costos."""
    materiales = o.materiales.select_related("producto").prefetch_related("consumos__movimiento")
    return {
        **resumen(o),
        "almacen_materiales": o.almacen_materiales_id,
        "almacen_destino": o.almacen_destino_id,
        "notas": o.notas,
        "lista": None if o.lista_id is None else str(o.lista),
        "materiales": [
            {
                "id": m.pk, "producto": m.producto_id, "codigo": m.producto.codigo, "requerido": _texto(m.requerido),
                "consumido": _texto(m.consumido), "merma_real": _texto(m.merma_real),
                "pendiente": _texto(m.pendiente), "importe": _texto(m.importe),
                "consumos": [
                    {"id": c.pk, "cantidad": _texto(c.cantidad), "es_merma": c.es_merma,
                     "costo_unitario": _texto(c.costo_unitario), "revertido": c.reverso_id is not None,
                     "movimiento": c.movimiento.folio}
                    for c in m.consumos.all()
                ],
            }
            for m in materiales
        ],
        "avances": [
            {"id": a.pk, "cantidad": _texto(a.cantidad), "costo_unitario": _texto(a.costo_unitario),
             "importe": _texto(a.importe), "revertido": a.reverso_id is not None, "movimiento": a.movimiento.folio}
            for a in o.avances.select_related("movimiento")
        ],
        "costos": _costos_json(o),
    }  # fmt: skip


@accion("produccion.faltantes", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=OrdenProduccion)
def faltantes(usuario, o: OrdenProduccion, datos: IdIn):
    """Cada material contra existencias y reservas del almacén. Antes de liberar, contra la lista vigente."""
    filas = consultas.faltantes(o)
    return {"folio": o.folio, "materiales": [_faltante_json(f) for f in filas], "alcanza": not any(f.faltante for f in filas)}


class PeriodoPaginaIn(PeriodoIn, PaginaIn):
    pass


@accion("produccion.retrasos", permiso=VER, efecto=Efecto.LEE, entrada=PeriodoPaginaIn)
def retrasos(usuario, datos: PeriodoPaginaIn):
    """Las abiertas vencidas y las terminadas tarde, por fecha compromiso; sin periodo, todas."""
    ordenes, aviso, _ = consultas.retrasos(usuario, datos.parametros())
    filas, pagina = paginar(ordenes, datos)
    return {"ordenes": [{**resumen(o), "dias_retraso": o.dias_retraso} for o in filas], "aviso": aviso, **pagina}


@accion("produccion.variacion", permiso=VER, efecto=Efecto.LEE, entrada=PeriodoPaginaIn)
def variacion(usuario, datos: PeriodoPaginaIn):
    """Estándar contra real de lo terminado en el periodo; sin periodo, el mes en curso."""
    todas, totales, periodo, aviso = consultas.variacion_de_costo(usuario, datos.parametros())
    filas, pagina = paginar(todas, datos)
    return {
        "periodo": periodo.etiqueta,
        "aviso": aviso,
        "totales": {k: _texto(v) for k, v in totales.items()},
        "ordenes": [
            {
                **resumen(f.orden), "estandar": _texto(f.variacion.estandar), "real": _texto(f.variacion.real),
                "diferencia": _texto(f.variacion.diferencia), "fraccion": _texto(f.variacion.fraccion),
                "sin_absorber": _texto(f.sin_absorber),
            }
            for f in filas
        ],
        **pagina,
    }  # fmt: skip

