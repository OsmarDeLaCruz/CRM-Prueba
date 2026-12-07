"""Escrituras de almacén: el almacén de cada razón social, apartados (con su reserva de djangom.inventario) y mínimos.

Cada empresa tiene su inventario: un almacén por razón social (`almacen_de`). Lo que descuenta un documento sale del
almacén de la razón social del documento, y entre empresas no hay traspasos: es una venta.

Un apartado y su reserva cambian juntos en la misma transacción: `apartar` reserva, `consumir` saca del almacén con la
reserva como referencia (djangoM la va consumiendo), `liberar` cierra la reserva. Sin existencias negativas: djangoM
rechaza apartar o sacar lo que no hay (`SinExistencia`, un ValidationError).

Lo que va a un cliente sale con remisión y firma (`operacion.servicios.confirmar_salida`); desde la bandeja solo se
entrega el material interno de una OT (`entregar_interno`).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen, Existencia

from nucleo.montos import tipo_cambio_de

from .models import (
    CLAVE_ANAQUEL,
    ETAPA_SIGUIENTE,
    Apartado,
    EstadoApartado,
    FichaProducto,
    Marca,
    Origen,
    Ubicacion,
    UbicacionProducto,
)

CERO = Decimal("0")
LLAVE_MINIMO = "inventario_minimo"


def _n(valor: Decimal) -> str:
    return f"{Decimal(valor).normalize():f}"


# Un almacén por razón social


def _libre(campo: str, base: str, largo: int) -> str:
    valor, n = base[:largo], 2
    while Almacen.objects.filter(**{campo: valor}).exists():
        sufijo = f"-{n}" if campo == "clave" else f" {n}"
        valor, n = f"{base[: largo - len(sufijo)]}{sufijo}", n + 1
    return valor


def almacen_de(razon_social) -> Almacen:
    """El almacén de la razón social. Una razón que aún no tiene (dada de alta después de la migración) recibe el
    almacén por defecto si ninguna otra lo tiene, o uno nuevo y vacío; el primero que se crea queda por defecto para
    que lo que djangoM hace sin almacén (importar existencias) no se quede sin destino."""
    if razon_social.almacen_id:
        return razon_social.almacen
    from nucleo.models import RazonSocial

    with transaction.atomic():
        razon = RazonSocial.objects.select_for_update().get(pk=razon_social.pk)
        if razon.almacen_id is None:
            defecto = Almacen.objects.filter(por_defecto=True, activo=True).first()
            if defecto is not None and not RazonSocial.objects.filter(almacen=defecto).exists():
                razon.almacen = defecto
            else:
                razon.almacen = Almacen.objects.create(
                    nombre=_libre("nombre", f"Almacén {razon.nombre_corto}", 120),
                    clave=_libre("clave", razon.prefijo_folios, 20), por_defecto=defecto is None,
                )  # fmt: skip
            razon.save(update_fields=["almacen"])
    razon_social.almacen = razon.almacen
    return razon.almacen


def razon_de(almacen):
    """La razón social dueña del almacén, o None si el almacén no es de ninguna."""
    return getattr(almacen, "razon_social", None)


def almacenes_por_empresa() -> list[tuple]:
    """(razón social, almacén) de cada razón social activa, en su orden: la lectura consolidada de «Todas»."""
    from nucleo.models import RazonSocial

    return [(razon, almacen_de(razon)) for razon in RazonSocial.objects.activas().select_related("almacen")]


def traspasar(producto, origen, destino, cantidad, *, usuario=None, motivo: str = ""):
    """Traspaso entre almacenes de la misma empresa. Entre empresas no se traspasa: se vende (con su documento)."""
    if getattr(razon_de(origen), "pk", None) != getattr(razon_de(destino), "pk", None):
        raise ValidationError("No se traspasa entre almacenes de distintas empresas: entre empresas es una venta.")
    return inventario.traspaso(producto, origen, destino, cantidad, usuario=usuario, motivo=motivo)


def _bloquear(apartado: Apartado) -> Apartado:
    return Apartado.objects.select_for_update(of=("self",)).select_related("producto", "almacen").get(pk=apartado.pk)


def _exigir_activo(apartado: Apartado) -> None:
    if apartado.estado != EstadoApartado.ACTIVO:
        raise ValidationError(f"El apartado ya está {apartado.get_estado_display().lower()}.")


def _exigir_su_almacen(apartado: Apartado) -> None:
    # Quedan apartados de antes de separar los almacenes: de IFB o CDM con la reserva en el almacén de COEBSA.
    if apartado.almacen_id != almacen_de(apartado.razon_social).pk:
        raise ValidationError(
            f"{apartado.producto.codigo} de {apartado.origen_folio} está apartado en {apartado.almacen}, que no es de "
            f"{apartado.razon_social}. Cada empresa usa solo su inventario: libéralo y apártalo de su almacén."
        )


def apartar(producto, cantidad, *, origen: str, razon_social, usuario=None, cliente=None, cotizacion=None,
            orden_trabajo=None, material_ot=None, remision=None, partida_remision=None,
            fecha_limite=None) -> Apartado:  # fmt: skip
    """Aparta `cantidad` de `producto` para un documento, en el almacén de su razón social. Falla con SinExistencia
    si no alcanza lo disponible ahí."""
    cantidad = Decimal(cantidad)
    if cantidad <= 0:
        raise ValidationError("La cantidad a apartar debe ser mayor que cero.")
    if not producto.inventariable:
        raise ValidationError(f"{producto.codigo} no lleva inventario: no se aparta.")
    with transaction.atomic():
        apartado = Apartado.objects.create(
            producto=producto, almacen=almacen_de(razon_social), cantidad=cantidad,
            razon_social=razon_social, cliente=cliente, origen=origen, cotizacion=cotizacion,
            orden_trabajo=orden_trabajo, material_ot=material_ot, remision=remision,
            partida_remision=partida_remision, fecha_limite=fecha_limite, creado_por=usuario,
        )  # fmt: skip
        inventario.reservar(producto, apartado.almacen, cantidad, referencia=apartado, usuario=usuario)
        registrar(apartado, usuario, Evento.CREADO, {"cantidad": [None, _n(cantidad)]}, f"Para {apartado.origen_folio}")
    return apartado


def liberar(apartado: Apartado, usuario, motivo: str) -> Apartado:
    """El material vuelve a estar disponible. Exige motivo."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se libera el apartado."})
    with transaction.atomic():
        apartado = _bloquear(apartado)
        _exigir_activo(apartado)
        inventario.liberar(apartado, usuario=usuario, motivo=motivo)
        apartado.estado, apartado.liberado_en, apartado.motivo_liberacion = (
            EstadoApartado.LIBERADO, timezone.now(), motivo
        )  # fmt: skip
        apartado.save(update_fields=["estado", "liberado_en", "motivo_liberacion"])
        registrar(apartado, usuario, Evento.ESTADO, {"estado": ["activo", "liberado"]}, motivo, estado="estado")
    return apartado


def liberar_de(usuario, motivo: str, **filtro) -> int:
    """Libera todos los apartados activos que cumplan `filtro` (p. ej. orden_trabajo=ot). Devuelve cuántos."""
    apartados = list(Apartado.objects.filter(estado=EstadoApartado.ACTIVO, **filtro).order_by("pk"))
    for apartado in apartados:
        liberar(apartado, usuario, motivo)
    return len(apartados)


def consumir(apartado: Apartado, usuario, cantidad=None, motivo: str = ""):
    """Saca del almacén lo apartado (todo lo pendiente o `cantidad`) y devuelve el movimiento de djangoM."""
    with transaction.atomic():
        apartado = _bloquear(apartado)
        _exigir_activo(apartado)
        _exigir_su_almacen(apartado)
        cantidad = apartado.pendiente if cantidad is None else Decimal(cantidad)
        if cantidad <= 0 or cantidad > apartado.pendiente:
            raise ValidationError(f"Del apartado quedan {_n(apartado.pendiente)}; no se pueden sacar {_n(cantidad)}.")
        movimiento = inventario.salida(
            apartado.producto, apartado.almacen, cantidad, referencia=apartado, usuario=usuario,
            motivo=motivo or f"Salida para {apartado.origen_folio}",
        )  # fmt: skip
        apartado.consumido += cantidad
        campos = ["consumido"]
        if apartado.pendiente == 0:
            apartado.estado, apartado.entregado_en = EstadoApartado.CONSUMIDO, timezone.now()
            campos += ["estado", "entregado_en"]
        apartado.save(update_fields=campos)
        registrar(
            apartado, usuario, Evento.ESTADO if apartado.estado == EstadoApartado.CONSUMIDO else Evento.CAMPO,
            {"consumido": [_n(apartado.consumido - cantidad), _n(apartado.consumido)],
             **({"estado": ["activo", "consumido"]} if apartado.estado == EstadoApartado.CONSUMIDO else {})},
            movimiento.folio, estado="estado",
        )  # fmt: skip
    return movimiento


def entregar_interno(apartado: Apartado, usuario) -> None:
    """La salida de la bandeja: solo material interno de una OT, que no lleva firma de cliente. Pasa por el surtido de
    la OT para que su renglón no quede «apartado» y vuelva a salir al surtirlo."""
    if apartado.origen != Origen.ORDEN_TRABAJO:
        raise ValidationError("Esto va a un cliente: sale con su remisión, para que quede la firma de quien recibe.")
    if apartado.material_ot_id is None:
        consumir(apartado, usuario)
        return
    from operacion.servicios import surtir_material

    surtir_material(apartado.material_ot, usuario)


def apartados_de_cotizacion(cotizacion, producto, razon_social):
    """Lo que sigue apartado por la cotización en el almacén de `razon_social`: lo que su remisión puede tomar."""
    return Apartado.objects.filter(
        cotizacion=cotizacion, origen=Origen.COTIZACION, producto=producto, estado=EstadoApartado.ACTIVO,
        almacen=almacen_de(razon_social),
    ).order_by("pk")  # fmt: skip


def soltar_de_cotizacion(cotizacion, producto, cantidad, razon_social, usuario, motivo: str) -> None:
    """Libera hasta `cantidad` de lo apartado por la cotización para que su remisión lo aparte; lo que sobra de un
    apartado sigue apartado para la cotización, con su etapa y su antigüedad."""
    falta = Decimal(cantidad)
    with transaction.atomic():
        for apartado in apartados_de_cotizacion(cotizacion, producto, razon_social).select_for_update(of=("self",)):
            if falta <= 0:
                break
            sobra = apartado.pendiente - falta
            falta -= apartado.pendiente
            liberar(apartado, usuario, motivo)
            if sobra > 0:
                nuevo = apartar(producto, sobra, origen=Origen.COTIZACION, razon_social=razon_social, usuario=usuario,
                                cliente=apartado.cliente, cotizacion=cotizacion, fecha_limite=apartado.fecha_limite)  # fmt: skip
                Apartado.objects.filter(pk=nuevo.pk).update(etapa=apartado.etapa, creado=apartado.creado)


def avanzar_etapa(apartado: Apartado, usuario) -> Apartado:
    """pendiente -> en preparación -> listo para envío."""
    with transaction.atomic():
        apartado = _bloquear(apartado)
        _exigir_activo(apartado)
        siguiente = ETAPA_SIGUIENTE.get(apartado.etapa)
        if siguiente is None:
            raise ValidationError("El apartado ya está listo para envío.")
        registrar(apartado, usuario, Evento.CAMPO, {"etapa": [apartado.etapa, siguiente]})
        apartado.etapa = siguiente
        apartado.save(update_fields=["etapa"])
    return apartado


def marcar_vencidos(hoy=None, usuario=None) -> int:
    """Apartados activos cuya fecha límite ya pasó: se liberan y quedan «vencido». Tarea programada, no de pantalla."""
    hoy = hoy or timezone.localdate()
    vencidos = list(Apartado.objects.filter(estado=EstadoApartado.ACTIVO, fecha_limite__lt=hoy))
    for apartado in vencidos:
        with transaction.atomic():
            apartado = _bloquear(apartado)
            if apartado.estado != EstadoApartado.ACTIVO:
                continue
            inventario.liberar(apartado, usuario=usuario, motivo="Venció la fecha límite")
            apartado.estado, apartado.liberado_en = EstadoApartado.VENCIDO, timezone.now()
            apartado.save(update_fields=["estado", "liberado_en"])
            registrar(apartado, usuario, Evento.ESTADO, {"estado": ["activo", "vencido"]}, estado="estado")
    return len(vencidos)


def disponible(producto, razon_social=None) -> Decimal:
    """Lo disponible en el almacén de `razon_social`; sin ella, la suma de todas las empresas (solo para leer)."""
    if not producto.inventariable:
        return CERO
    return inventario.disponible(producto, almacen_de(razon_social) if razon_social is not None else None)


# Costo de lo que entra sin compra


def costo_conocido(producto) -> Decimal | None:
    """El costo de referencia en pesos o, sin él, el último de la ficha convertido a pesos. None si no se conoce ninguno
    (también un último costo en otra moneda sin tipo de cambio): un cero aquí diluiría el costo promedio."""
    if producto.costo:
        return producto.costo
    ficha = FichaProducto.objects.filter(producto=producto).first()
    if ficha is None or not ficha.costo_ultimo:
        return None
    pesos = ficha.costo_ultimo * tipo_cambio_de(ficha.moneda_costo)
    return pesos.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) or None


def costo_por_defecto(producto, almacen) -> Decimal | None:
    """Con qué costo entra una pieza si nadie lo captura: el conocido o, sin él, el promedio de lo que ya hay ahí."""
    conocido = costo_conocido(producto)
    if conocido is not None:
        return conocido
    existencia = Existencia.objects.filter(producto=producto, almacen=almacen).first()
    return existencia.costo_promedio if existencia and existencia.costo_promedio > 0 else None


def ajustar(producto, almacen, cantidad, *, costo=None, usuario=None, motivo: str = ""):
    """Ajuste manual con signo. Lo que resta sale al promedio, como en djangoM. Lo que suma entra a `costo` o, sin él, al
    costo por defecto; si no se conoce ninguno se pide (`costo`, ValidationError) en vez de entrar a cero."""
    if cantidad <= 0:
        return inventario.ajuste(producto, almacen, cantidad, usuario=usuario, motivo=motivo)
    if costo is None:
        costo = costo_por_defecto(producto, almacen)
        if costo is None:
            raise ValidationError({"costo": f"{producto.codigo} no tiene costo conocido: pide que lo capturen en su ficha "
                                              "antes de subir su existencia."})  # fmt: skip
    elif costo <= 0:
        raise ValidationError({"costo": "El costo unitario de una entrada tiene que ser mayor que cero."})
    return inventario.ajuste(producto, almacen, cantidad, costo=costo, usuario=usuario, motivo=motivo)


def _entraria_a_cero(partida, existencia) -> bool:
    """Si djangoM metería el sobrante a costo cero (`_costo_de_salida`): su promedio o, sin nada ahí, Producto.costo."""
    if existencia is not None and (existencia.cantidad > 0 or existencia.costo_promedio > 0):
        return not existencia.costo_promedio
    return not partida.producto.costo


def aplicar_conteo(conteo, usuario=None) -> list:
    """Cierra el conteo con djangoM, que no acepta costo y mete el sobrante a su promedio o a Producto.costo aunque sean
    cero. Lo que entraría a cero se ajusta aquí, al costo conocido y con la misma referencia y motivo, y djangoM lo salta
    por ir con `sistema` igual a `contado`; el `sistema` real se regresa para que la diferencia siga en el conteo. Si de
    alguna pieza no se conoce el costo, no se aplica nada.
    shortcut: toca `sistema` por debajo de djangoM, cuando aplicar_conteo acepte costos, pasárselos."""
    with transaction.atomic():
        sobrantes = [p for p in conteo.partidas.select_related("producto").exclude(contado=None) if p.contado > p.sistema]
        existencias = {e.producto_id: e for e in Existencia.objects.filter(
            almacen=conteo.almacen, producto__in=[p.producto_id for p in sobrantes])}  # fmt: skip
        a_cero = [p for p in sobrantes if _entraria_a_cero(p, existencias.get(p.producto_id))]
        costos = {p.pk: costo_conocido(p.producto) for p in a_cero}
        faltan = [p.producto.codigo for p in a_cero if costos[p.pk] is None]
        if faltan:
            raise ValidationError(
                f"Sin costo conocido: {', '.join(faltan)}. Captura su costo en el producto o quita su conteo: lo que "
                "sobra no entra a costo cero."
            )
        movimientos = [
            inventario.ajuste(p.producto, conteo.almacen, p.contado - p.sistema, costo=costos[p.pk], referencia=conteo,
                              usuario=usuario, motivo=f"Conteo físico {conteo.folio}")
            for p in a_cero
        ]  # fmt: skip
        reales = {p.pk: p.sistema for p in a_cero}
        for p in a_cero:
            conteo.partidas.filter(pk=p.pk).update(sistema=p.contado)
        movimientos += inventario.aplicar_conteo(conteo, usuario)
        for pk, sistema in reales.items():
            conteo.partidas.filter(pk=pk).update(sistema=sistema)
    return movimientos


# Mínimos


def fijar_minimo(producto: Producto, minimo, usuario=None) -> Producto:
    """Guarda el mínimo donde lo lee djangom.inventario. Cero o vacío lo quita: un mínimo 0 no es alarma."""
    minimo = Decimal(minimo or 0)
    if minimo < 0:
        raise ValidationError("El mínimo no puede ser negativo.")
    with transaction.atomic():
        producto = Producto.objects.select_for_update().get(pk=producto.pk)
        antes = producto.extra.get(LLAVE_MINIMO)
        if minimo > 0:
            producto.extra[LLAVE_MINIMO] = _n(minimo)
        else:
            producto.extra.pop(LLAVE_MINIMO, None)
        producto.save(update_fields=["extra", "actualizado"])
        registrar(producto, usuario, Evento.CAMPO, {"Mínimo": [antes, producto.extra.get(LLAVE_MINIMO)]})
    return producto


def bajo_minimo(almacen=None):
    """Productos inventariables activos con mínimo > 0 y existencia por debajo (en `almacen` o en todos), con
    `existencia` y `minimo` anotados. Misma regla que djangom.inventario (existencia < mínimo); un mínimo 0 nunca
    cuenta (el original marcaba 87 %)."""
    decimal = DecimalField(max_digits=14, decimal_places=4)
    en = {"filter": Q(existencias__almacen=almacen)} if almacen is not None else {}
    productos = Producto.objects.filter(inventariable=True, activo=True)
    if almacen is not None and not almacen.por_defecto:
        # El mínimo es global por producto y nació con el almacén de COEBSA (el por defecto), donde cuenta todo. En el de
        # otra empresa solo cuenta lo que esa empresa maneja (tiene renglón de existencia, aunque esté en 0): sin esto, un
        # almacén recién creado veía todo el catálogo bajo mínimo.
        productos = productos.filter(pk__in=Existencia.objects.filter(almacen=almacen).values("producto_id"))
    return (
        productos
        .annotate(
            minimo=Cast(KT(f"extra__{LLAVE_MINIMO}"), decimal),
            existencia=Coalesce(Sum("existencias__cantidad", **en), Value(CERO), output_field=decimal),
        )
        .filter(Q(minimo__gt=0), existencia__lt=F("minimo"))
    )


# Catálogos internos: marcas y ubicaciones


def guardar_marca(datos: dict, usuario=None, marca: Marca | None = None) -> Marca:
    """Alta (`marca=None`) o cambio de una marca: nombre sin espacios de más y sin repetir (sin importar mayúsculas)."""
    nombre = " ".join((datos.get("nombre") or "").split())
    if not nombre:
        raise ValidationError({"nombre": "Escribe el nombre de la marca."})
    with transaction.atomic():
        nueva = marca is None
        marca = Marca() if nueva else Marca.objects.select_for_update().get(pk=marca.pk)
        if Marca.objects.filter(nombre__iexact=nombre).exclude(pk=marca.pk).exists():
            raise ValidationError({"nombre": f"Ya existe la marca «{nombre}»."})
        antes = None if nueva else {"nombre": marca.nombre, "activa": marca.activa}
        marca.nombre, marca.activa = nombre, bool(datos.get("activa", True))
        marca.save()
        cambios = {k: [None if antes is None else antes[k], getattr(marca, k)] for k in ("nombre", "activa")
                   if antes is None or antes[k] != getattr(marca, k)}  # fmt: skip
        registrar(marca, usuario, Evento.CREADO if nueva else Evento.CAMPO, cambios)
    return marca


def guardar_ubicacion(datos: dict, usuario=None, ubicacion: Ubicacion | None = None) -> Ubicacion:
    """Alta o cambio de una ubicación de un almacén. La clave va en mayúsculas y sin espacios, única por almacén."""
    clave = "".join((datos.get("clave") or "").split()).upper()
    almacen = datos.get("almacen") or (ubicacion.almacen if ubicacion else None)
    if not clave:
        raise ValidationError({"clave": "Escribe la clave de la ubicación (p. ej. A-03)."})
    if almacen is None:
        raise ValidationError({"almacen": "Elige el almacén."})
    with transaction.atomic():
        nueva = ubicacion is None
        ubicacion = Ubicacion() if nueva else Ubicacion.objects.select_for_update().get(pk=ubicacion.pk)
        if Ubicacion.objects.filter(almacen=almacen, clave=clave).exclude(pk=ubicacion.pk).exists():
            raise ValidationError({"clave": f"En {almacen} ya existe la ubicación {clave}."})
        campos = ("clave", "descripcion", "activa")
        antes = None if nueva else {k: getattr(ubicacion, k) for k in campos}
        ubicacion.almacen, ubicacion.clave = almacen, clave
        ubicacion.descripcion = " ".join((datos.get("descripcion") or "").split())
        ubicacion.activa = bool(datos.get("activa", True))
        ubicacion.save()
        cambios = {k: [None if antes is None else antes[k], getattr(ubicacion, k)] for k in campos
                   if antes is None or antes[k] != getattr(ubicacion, k)}  # fmt: skip
        registrar(ubicacion, usuario, Evento.CREADO if nueva else Evento.CAMPO, cambios)
    return ubicacion


def ubicacion_anaquel(almacen) -> Ubicacion:
    """El «Anaquel» del almacén, la ubicación por defecto de un producto; se crea la primera vez que se usa."""
    ubicacion, _ = Ubicacion.objects.get_or_create(almacen=almacen, clave=CLAVE_ANAQUEL,
                                                   defaults={"descripcion": "Anaquel"})  # fmt: skip
    return ubicacion


def fijar_ubicaciones(ficha, filas, usuario=None) -> None:
    """Deja en la ficha exactamente esas ubicaciones ([(ubicación, nivel)], la primera es la principal), con su
    cambio en el historial del producto. Repetidas (misma ubicación y nivel) cuentan una vez."""
    limpias, vistas = [], set()
    for ubicacion, nivel in filas:
        nivel = " ".join((nivel or "").split())  # texto libre: se respeta como se escribió
        if (ubicacion.pk, nivel.upper()) not in vistas:
            vistas.add((ubicacion.pk, nivel.upper()))
            limpias.append((ubicacion, nivel))
    with transaction.atomic():
        actuales = list(ficha.ubicaciones.select_related("ubicacion__almacen"))
        antes = ", ".join(str(u) for u in actuales)
        if [(u.ubicacion_id, u.nivel) for u in actuales] == [(u.pk, n) for u, n in limpias]:
            return
        ficha.ubicaciones.all().delete()
        nuevas = UbicacionProducto.objects.bulk_create(
            [UbicacionProducto(ficha=ficha, ubicacion=u, nivel=n, orden=i) for i, (u, n) in enumerate(limpias)]
        )
        registrar(ficha.producto, usuario, Evento.CAMPO, {"Ubicaciones": [antes, ", ".join(str(u) for u in nuevas)]})


# Valor del inventario


@dataclass(frozen=True)
class Valuacion:
    existencia: Decimal
    costo_unitario: Decimal | None
    costo_total: Decimal


def _saldos_vivos(productos, almacen) -> dict:
    from djangom.inventario import costo as reglas
    from djangom.inventario.models import Existencia

    filas = Existencia.objects.all()
    if productos is not None:
        filas = filas.filter(producto__in=productos)
    if almacen is not None:
        filas = filas.filter(almacen=almacen)
    saldos: dict[int, dict] = {}
    for e in filas.only("producto_id", "almacen_id", "cantidad", "costo_promedio").iterator():
        saldos.setdefault(e.producto_id, {})[e.almacen_id] = reglas.Saldo(e.cantidad, e.costo_promedio)
    return saldos


def _saldos_al_corte(corte, productos, almacen) -> dict:
    """Rehace cada saldo con el libro hasta `corte` (incluido), con la aritmética de djangom.inventario.costo."""
    from datetime import datetime, time, timedelta

    from djangom.inventario import costo as reglas
    from djangom.inventario.models import Movimiento

    limite = timezone.make_aware(datetime.combine(corte + timedelta(days=1), time.min))
    movimientos = Movimiento.objects.filter(fecha__lt=limite).order_by("producto_id", "pk")
    if productos is not None:
        movimientos = movimientos.filter(producto__in=productos)
    if almacen is not None:
        movimientos = movimientos.filter(Q(origen=almacen) | Q(destino=almacen))
    saldos: dict[int, dict[int, reglas.Saldo]] = {}
    for m in movimientos.only("producto_id", "origen_id", "destino_id", "cantidad", "costo_unitario").iterator():
        del_producto = saldos.setdefault(m.producto_id, {})
        if m.origen_id and (almacen is None or m.origen_id == almacen.pk):
            saldo = del_producto.get(m.origen_id, reglas.Saldo())
            del_producto[m.origen_id] = reglas.salir(saldo, m.cantidad, m.costo_unitario)
        if m.destino_id and (almacen is None or m.destino_id == almacen.pk):
            saldo = del_producto.get(m.destino_id, reglas.Saldo())
            del_producto[m.destino_id] = reglas.entrar(saldo, m.cantidad, m.costo_unitario)
    return saldos


def valuar(corte=None, productos=None, almacen=None) -> dict[int, Valuacion]:
    """{pk de producto: existencia, costo unitario y costo total}: el único lugar que decide cuánto vale el inventario.
    Lo usan la pantalla de Inventario, los dos reportes de existencias y sus exportaciones; cambiar de método es
    cambiar esta función.

    Método provisional hasta que contabilidad lo confirme: costo promedio ponderado móvil, almacén por almacén. El total
    es la suma de cada almacén (existencia × su promedio) y el unitario, esa suma sin redondear entre la existencia.

    Sin `corte`, o con hoy o después, lee el saldo vivo; con una fecha pasada calcula el promedio a esa fecha desde el
    libro, no el de hoy. Con `almacen`, solo el suyo (el de una empresa). Solo lectura."""
    if corte is None or corte >= timezone.localdate():
        saldos = _saldos_vivos(productos, almacen)
    else:
        saldos = _saldos_al_corte(corte, productos, almacen)
    valuaciones = {}
    for pk, por_almacen in saldos.items():
        existencia = sum((s.cantidad for s in por_almacen.values()), CERO)
        valor = sum((s.valor for s in por_almacen.values()), CERO)
        unitario = (valor / existencia).quantize(Decimal("0.0001")) if existencia else None
        valuaciones[pk] = Valuacion(existencia, unitario, valor.quantize(Decimal("0.01")))
    return valuaciones


def existencias_a_fecha(corte, productos=None, almacen=None) -> list[dict]:
    """La valuación al corte como filas de reporte, por clave."""
    valuaciones = valuar(corte, productos, almacen)
    catalogo = Producto.objects.in_bulk(list(valuaciones))
    filas = [{"producto": catalogo[pk], "existencia": v.existencia, "costo_unitario": v.costo_unitario or CERO,
              "costo_total": v.costo_total} for pk, v in valuaciones.items()]  # fmt: skip
    filas.sort(key=lambda f: f["producto"].codigo)
    return filas


__all__ = ["Origen", "ajustar", "almacen_de", "almacenes_por_empresa", "aplicar_conteo", "apartados_de_cotizacion",
           "apartar", "avanzar_etapa", "bajo_minimo", "consumir", "costo_conocido", "costo_por_defecto", "disponible", "entregar_interno", "existencias_a_fecha", "fijar_minimo",
           "guardar_marca", "guardar_ubicacion", "liberar", "liberar_de", "marcar_vencidos", "fijar_ubicaciones",
           "razon_de", "soltar_de_cotizacion", "traspasar", "valuar"]  # fmt: skip
