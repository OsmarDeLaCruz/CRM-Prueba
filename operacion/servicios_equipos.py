"""Escrituras de las pantallas de actas de equipo y remisiones que no estaban en servicios.py: alta y edición del
acta, revisión nueva, firmas, servicios del equipo, tipos de archivo, firma de quien recibe una remisión y las
partidas que precargan una remisión desde una cotización aceptada o desde una OT.

Archivo propio (no servicios.py) porque otras pantallas de operación trabajan en paralelo sobre servicios.py.
"""

from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, registrar

from nucleo.folios import folio

from .models import (
    BANDERAS_VALIDACION,
    COMPONENTES_SERIE,
    Equipo,
    EquipoInstalado,
    EstadoActa,
    EstadoRemision,
    OrdenTrabajo,
    PartidaRemision,
    Remision,
    SerieEquipo,
    ServicioEquipo,
)

CERO = Decimal("0")
_SISTEMA = {"id", "folio", "rev", "razon_social", "orden_trabajo", "equipo_ot", "estado", "vendedor", "validado_por",
            "validado_fecha", "entregado_en", "creado_por", "creado", "actualizado", "firma_proveedor",
            "firma_proveedor_nombre", "firma_proveedor_cargo", "firma_proveedor_fecha", "firma_cliente",
            "firma_cliente_nombre", "firma_cliente_cargo", "firma_cliente_fecha"}  # fmt: skip
CAMPOS_ACTA = tuple(f.name for f in Equipo._meta.concrete_fields if f.name not in _SISTEMA)
CARACTERISTICAS = [("sanitario", "Sanitario"), ("abrasivo", "Abrasivo"), ("corrosivo", "Corrosivo"),
                   ("inflamable", "Inflamable"), ("toxico", "Tóxico")]  # fmt: skip
ALCANCES = [("bomba", "Bomba"), ("motor", "Motor"), ("base", "Base"), ("acoplamiento", "Acoplamiento"),
            ("guarda_seguridad", "Guarda de seguridad"), ("sello_mecanico", "Sello mecánico"),
            ("variador", "Variador"), ("manual_tecnico", "Manual técnico"), ("otro", "Otro")]  # fmt: skip
TIPOS_ARCHIVO = ("Foto del equipo terminado", "Placa de la bomba", "Placa del motor", "Placa del reductor",
                 "Placa del variador", "Foto del conjunto", "Manual o ficha técnica", "Croquis o plano",
                 "Otro documento del equipo")  # fmt: skip
LADOS = ("proveedor", "cliente")
MAX_FIRMA = 512 * 1024


# Actas


def crear_acta(usuario, *, razon_social, datos: dict, series: list[dict] | None = None) -> Equipo:
    """Acta capturada a mano (sin OT). El folio es de la razón social del acta. `series`: una fila por pieza
    (guardar_series)."""
    if razon_social is None:
        raise ValidationError("Selecciona una razón social en el encabezado.")
    with transaction.atomic():
        acta = Equipo(razon_social=razon_social, vendedor=usuario, creado_por=usuario)
        _asignar(acta, datos)
        acta.folio = folio(razon_social, "equipo", acta.fecha)
        acta.save()
        registrar(acta, usuario, Evento.CREADO, nota="Acta capturada a mano")
        SerieEquipo.objects.bulk_create([SerieEquipo(acta=acta, orden=n, **datos_serie)
                                         for n, datos_serie in enumerate(_limpiar_series(series), start=1)])  # fmt: skip
    return acta


def _limpiar_series(filas) -> list[dict]:
    """Las filas con algo capturado, solo con los componentes y sin espacios sobrantes."""
    limpias = []
    for fila in filas or []:
        datos = {c: (fila.get(c) or "").strip()[:80] for c in COMPONENTES_SERIE}
        if any(datos.values()):
            limpias.append(datos)
    return limpias


def series_repetidas(series: list[str], acta: Equipo | None = None) -> list[str]:
    """Avisos (no errores) de las series que ya están en otra acta o en la base instalada de algún cliente: una serie
    debería ser única; si se repite, quizá se capturó dos veces o el equipo volvió."""
    avisos = []
    for numero in dict.fromkeys(s for s in series if s):
        filtro = Q()
        for c in COMPONENTES_SERIE:
            filtro |= Q(**{f"{c}__iexact": numero})
        otras = SerieEquipo.objects.filter(filtro).select_related("acta__cliente")
        if acta is not None:
            otras = otras.exclude(acta=acta)
        for otra in otras[:3]:
            cliente = f" ({otra.acta.cliente.nombre})" if otra.acta.cliente_id else ""
            avisos.append(f"La serie {numero} ya está en el acta {otra.acta.folio}{cliente}.")
        for instalado in EquipoInstalado.objects.filter(numero_serie__iexact=numero).select_related("cliente")[:3]:
            avisos.append(f"La serie {numero} ya está en la base instalada de {instalado.cliente.nombre}.")
    return avisos


def guardar_series(acta: Equipo, usuario, filas: list[dict]) -> list[str]:
    """Las series del acta, una fila por pieza (SerieEquipo). La pieza n conserva su remisión si la tenía. Devuelve los
    avisos de series repetidas (series_repetidas): se guardan de todos modos."""
    limpias = _limpiar_series(filas)
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if acta.estado == EstadoActa.ENTREGADO:
            raise ValidationError("Un acta entregada no se edita: saca una revisión nueva.")
        anteriores = list(acta.series.order_by("orden", "pk"))
        antes = [str(s) for s in anteriores]
        remisiones = {s.orden: s.remision_id for s in anteriores}
        acta.series.all().delete()
        nuevas = [SerieEquipo(acta=acta, orden=n, remision_id=remisiones.get(n) or acta.remision_id, **datos)
                  for n, datos in enumerate(limpias, start=1)]  # fmt: skip
        SerieEquipo.objects.bulk_create(nuevas)
        despues = [str(s) for s in nuevas]
        if antes != despues:
            registrar(acta, usuario, Evento.CAMPO,
                      nota=f"Series: {'; '.join(antes) or 'ninguna'} → {'; '.join(despues) or 'ninguna'}"[:500])  # fmt: skip
    return series_repetidas([d[c] for d in limpias for c in COMPONENTES_SERIE], acta)


def _asignar(acta: Equipo, datos: dict) -> None:
    for campo, valor in datos.items():
        if campo not in CAMPOS_ACTA:
            raise ValueError(f"guardar_acta no escribe «{campo}».")
        setattr(acta, campo, valor)


def guardar_acta(acta: Equipo, usuario, datos: dict) -> Equipo:
    """Edición mientras no esté entregada (una entregada se corrige con una revisión nueva)."""
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if acta.estado == EstadoActa.ENTREGADO:
            raise ValidationError("Un acta entregada no se edita: saca una revisión nueva.")
        campos = [c for c in datos if c in CAMPOS_ACTA]
        antes = foto(acta, campos)
        _asignar(acta, datos)
        acta.save()
        cambios = cambios_entre(antes, acta, campos)
        if cambios:
            registrar(acta, usuario, Evento.CAMPO, cambios)
    return acta


def nueva_revision(acta: Equipo, usuario, motivo: str) -> Equipo:
    """Reabre un acta entregada como revisión n+1 en borrador. Las firmas eran de la revisión anterior: se quitan
    (quedan en la bitácora) y la entrega vuelve a exigir todo."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe qué se corrige en la revisión."})
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if acta.estado != EstadoActa.ENTREGADO:
            raise ValidationError("Solo un acta entregada lleva revisión nueva; esta todavía se edita.")
        antes = foto(acta, ["estado", "rev"])
        acta.rev += 1
        acta.estado = EstadoActa.BORRADOR
        acta.entregado_en = acta.validado_fecha = acta.validado_por = None
        for lado in LADOS:
            _limpiar_firma(acta, lado)
        acta.save()
        registrar(acta, usuario, Evento.ESTADO, cambios_entre(antes, acta, ["estado", "rev"]),
                  f"Revisión {acta.rev}: {motivo}", estado="estado")  # fmt: skip
    return acta


def _limpiar_firma(acta, lado):
    if getattr(acta, f"firma_{lado}"):
        getattr(acta, f"firma_{lado}").delete(save=False)
    setattr(acta, f"firma_{lado}", "")
    setattr(acta, f"firma_{lado}_fecha", None)


def png_de(contenido: bytes) -> bytes:
    """La imagen de una firma: un PNG chico (lo que da el lienzo de la pantalla)."""
    if not contenido:
        raise ValidationError({"firma": "Firma en el recuadro antes de guardar."})
    if len(contenido) > MAX_FIRMA or not contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValidationError({"firma": "La firma no es una imagen válida."})
    return contenido


def firmar_acta(acta: Equipo, usuario, lado: str, *, nombre: str, cargo: str = "", png: bytes) -> Equipo:
    if lado not in LADOS:
        raise ValueError(lado)
    nombre = (nombre or "").strip()
    if not nombre:
        raise ValidationError({"nombre": "Escribe el nombre de quien firma."})
    png = png_de(png)
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if acta.estado == EstadoActa.ENTREGADO:
            raise ValidationError("Un acta entregada no cambia: saca una revisión nueva.")
        _limpiar_firma(acta, lado)
        getattr(acta, f"firma_{lado}").save(f"acta-{acta.pk}-{lado}.png", ContentFile(png), save=False)
        setattr(acta, f"firma_{lado}_nombre", nombre[:160])
        setattr(acta, f"firma_{lado}_cargo", (cargo or "").strip()[:120])
        setattr(acta, f"firma_{lado}_fecha", timezone.now())
        acta.save()
        quien = "de la razón social" if lado == "proveedor" else "del cliente"
        registrar(acta, usuario, Evento.NOTA, nota=f"Firma {quien}: {nombre}")
    return acta


def borrar_firma_acta(acta: Equipo, usuario, lado: str) -> Equipo:
    if lado not in LADOS:
        raise ValueError(lado)
    with transaction.atomic():
        acta = Equipo.objects.select_for_update().get(pk=acta.pk)
        if acta.estado == EstadoActa.ENTREGADO:
            raise ValidationError("Un acta entregada no cambia: saca una revisión nueva.")
        _limpiar_firma(acta, lado)
        acta.save()
        registrar(acta, usuario, Evento.NOTA, nota="Se quitó la firma " + ("de la razón social" if lado == "proveedor"
                                                                           else "del cliente"))  # fmt: skip
    return acta


def registrar_servicio(acta: Equipo, usuario, datos: dict) -> ServicioEquipo:
    """Una entrada del historial de servicios (también sobre un acta entregada: es historia del equipo)."""
    if not (datos.get("descripcion") or "").strip():
        raise ValidationError({"descripcion": "Captura qué se le hizo al equipo."})
    campos = {k: datos[k] for k in ("fecha", "tipo", "descripcion", "tecnico", "notas", "orden_trabajo") if k in datos}
    with transaction.atomic():
        servicio = ServicioEquipo.objects.create(equipo=acta, creado_por=usuario, **campos)
        registrar(acta, usuario, Evento.NOTA, nota=f"Servicio: {servicio.get_tipo_display()} del {servicio.fecha:%d/%m/%Y}")
    return servicio


def quitar_servicio(servicio: ServicioEquipo, usuario) -> None:
    with transaction.atomic():
        acta = servicio.equipo
        registrar(acta, usuario, Evento.NOTA,
                  nota=f"Se quitó el servicio {servicio.get_tipo_display()} del {servicio.fecha:%d/%m/%Y}: "
                       f"{servicio.descripcion[:120]}")  # fmt: skip
        servicio.delete()


def tipos_archivo_equipo():
    """Los tipos de archivo de un acta (djangom.adjuntos.TipoDocumento), creados la primera vez que se piden."""
    from djangom.adjuntos.models import TipoDocumento

    ct = ContentType.objects.get_for_model(Equipo)
    tipos = []
    for orden, nombre in enumerate(TIPOS_ARCHIVO, start=1):
        tipo, nuevo = TipoDocumento.objects.get_or_create(nombre=nombre, defaults={"orden": orden})
        if nuevo:
            tipo.modelos.add(ct)
        tipos.append(tipo)
    return TipoDocumento.objects.filter(pk__in=[t.pk for t in tipos], activo=True).order_by("orden")


def refaccion_identica(acta: Equipo) -> list[str]:
    """Las piezas que se pueden pedir idénticas según el acta (lo que el original precargaba en la cotización)."""
    piezas = []
    if acta.tipo_sello or acta.material_sello:
        piezas.append(" ".join(filter(None, ["Sello", acta.tipo_sello, acta.material_sello])))
    if acta.elastomeros:
        piezas.append(f"Elastómeros {acta.elastomeros}")
    if acta.tiene_cople and acta.cople_tipo:
        piezas.append(f"Cople {acta.cople_tipo}")
    if acta.tiene_guarda and acta.guarda_material:
        piezas.append(f"Guarda {acta.guarda_material}")
    if acta.tiene_base and acta.base_tipo_material:
        piezas.append(f"Base {acta.base_tipo_material}")
    if acta.recorte_impulsor_aplica:
        piezas.append(" ".join(filter(None, ["Impulsor con recorte", acta.recorte_impulsor_detalle])))
    return piezas


def banderas(acta: Equipo) -> list[tuple[str, str, bool]]:
    return [(campo, etiqueta, getattr(acta, campo)) for campo, etiqueta in BANDERAS_VALIDACION]


# Remisiones


def firmar_remision(remision: Remision, usuario, *, nombre: str, png: bytes | None = None) -> Remision:
    """Nombre de quien recibe y, si se dio, su firma. Se recibe lo que ya salió: exige la salida confirmada."""
    nombre = (nombre or "").strip()
    if not nombre:
        raise ValidationError({"recibido_por": "Escribe el nombre completo de quien recibe."})
    png = png_de(png) if png else None
    with transaction.atomic():
        remision = Remision.objects.select_for_update().get(pk=remision.pk)
        if remision.estado == EstadoRemision.CANCELADA:
            raise ValidationError("La remisión está cancelada.")
        if remision.salida_confirmada_en is None:
            raise ValidationError("La firma de recibido va después de «Confirmar salida».")
        antes = foto(remision, ["recibido_por"])
        remision.recibido_por = nombre[:160]
        if png:
            if remision.firma:
                remision.firma.delete(save=False)
            remision.firma.save(f"remision-{remision.pk}.png", ContentFile(png), save=False)
            remision.firma_fecha = timezone.now()
        remision.save()
        registrar(remision, usuario, Evento.CAMPO, cambios_entre(antes, remision, ["recibido_por"]),
                  "Firma de recibido" if png else "")  # fmt: skip
    return remision


def borrar_firma_remision(remision: Remision, usuario) -> Remision:
    with transaction.atomic():
        remision = Remision.objects.select_for_update().get(pk=remision.pk)
        if remision.firma:
            remision.firma.delete(save=False)
        remision.firma, remision.firma_fecha = "", None
        remision.save(update_fields=["firma", "firma_fecha"])
        registrar(remision, usuario, Evento.NOTA, nota="Se quitó la firma de recibido")
    return remision


def remisionado_de(partida_venta) -> Decimal:
    """Lo ya remisionado de una partida de cotización (sin canceladas y descontando lo devuelto)."""
    fila = PartidaRemision.objects.filter(partida_venta=partida_venta).exclude(
        remision__estado=EstadoRemision.CANCELADA
    ).aggregate(c=Sum("cantidad"), d=Sum("cantidad_devuelta"))  # fmt: skip
    return (fila["c"] or CERO) - (fila["d"] or CERO)


def partidas_de_cotizacion(cotizacion) -> list[dict]:
    """Lo pendiente de remisionar de una cotización aceptada, al precio neto de descuento de cada partida."""
    if cotizacion.estado != "aceptada":
        raise ValidationError("Solo se remisiona una cotización aceptada vigente.")
    partidas = []
    for pv in cotizacion.venta.partidas.select_related("producto").order_by("orden", "pk"):
        pendiente = pv.cantidad - remisionado_de(pv)
        if pendiente <= 0:
            continue
        desc = pv.descuento_porcentaje or CERO
        precio = (pv.precio_unitario * (100 - desc) / 100).quantize(Decimal("0.0001"))
        partidas.append({"producto": pv.producto, "partida_venta": pv, "codigo": pv.codigo,
                         "descripcion": pv.descripcion, "cantidad": pendiente, "precio_unitario": precio})  # fmt: skip
    return partidas


def descripcion_equipo(equipo_ot) -> str:
    lineas = [f"{etiqueta} {valor}" for etiqueta, valor in (
        ("Bomba", equipo_ot.bomba), ("Motor", equipo_ot.motor), ("Sello", equipo_ot.sello),
        ("Base", equipo_ot.base), ("Cople", equipo_ot.cople), ("Guarda", equipo_ot.guarda),
    ) if valor]  # fmt: skip
    if equipo_ot.numeros_serie:
        lineas.append("Serie(s): " + ", ".join(equipo_ot.numeros_serie))
    return "\n".join(lineas) or f"Equipo {equipo_ot.orden} de la OT {equipo_ot.orden_trabajo.folio}"


def partidas_de_ot(ot: OrdenTrabajo) -> list[dict]:
    """Una partida libre por equipo de la OT, con su configuración en varias líneas, sus series y precio 0."""
    return [{"producto": None, "codigo": "", "descripcion": descripcion_equipo(e), "cantidad": Decimal(e.cantidad),
             "precio_unitario": CERO, "numeros_serie": list(e.numeros_serie or [])} for e in ot.equipos.all()]  # fmt: skip


CAMPOS_INSTALADO = ("marca", "modelo", "numero_serie", "area", "notas")


def guardar_equipo_instalado(usuario, form, *, cliente=None, levantamiento=None):
    """Alta (con `cliente`, y `levantamiento` si viene de una visita) o edición de un equipo de la base instalada,
    desde su EquipoInstaladoForm ya válido. Queda en la auditoría del equipo (las fotos, como nota)."""
    nuevo = form.instance.pk is None
    antes = None if nuevo else foto(type(form.instance).objects.get(pk=form.instance.pk), CAMPOS_INSTALADO)
    equipo = form.save(commit=False)
    if nuevo:
        equipo.cliente, equipo.levantamiento, equipo.creado_por = cliente, levantamiento, usuario
    fotos = [form.fields[c].label for c in ("foto_placa", "foto_equipo") if c in form.changed_data]
    with transaction.atomic():
        equipo.save()
        if nuevo:
            registrar(equipo, usuario, Evento.CREADO,
                      nota=f"Desde el levantamiento {levantamiento.folio}" if levantamiento else "")  # fmt: skip
        else:
            cambios = cambios_entre(antes, equipo, CAMPOS_INSTALADO)
            if cambios or fotos:
                registrar(equipo, usuario, Evento.CAMPO, cambios, nota=("Cambió: " + ", ".join(fotos)) if fotos else "")
    return equipo
