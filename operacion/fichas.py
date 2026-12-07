"""Piezas de la ficha de registro (djangom.ui.registro) para OT, actas de equipo y remisiones, más los ayudantes que
comparten las fichas de compras, almacén y finanzas: tonos de djangoM (también para la línea de tiempo de
djangom.ui.registro.eventos_de_historial) y el nombre corto de un usuario.

`etapas_de_*` son funciones puras del estado (sin consultas): se prueban sin base de datos.
"""

from django.utils.html import format_html
from django.utils.safestring import mark_safe
from djangom.formato import dinero
from djangom.iconos.svg import iconos
from djangom.ui.registro import Cabecera, Clave, Etapa, Evento, Relacionado, eventos_de_historial
from djangom.ui.templatetags.djangom_formato import cuando

from .models import EstadoActa, EstadoOT, EstadoRemision, TipoRemision

# Los tonos de coebsa incluyen «activo» (en curso), que djangoM llama «info».
TONOS_DM = {"activo": "info", "bien": "bien", "aviso": "aviso", "error": "error", "neutro": "neutro", "info": "info"}


def tono_dm(tono: str | None) -> str:
    return TONOS_DM.get(tono or "neutro", "neutro")


def icono(nombre: str):
    """El <svg> de djangom.iconos para la cabecera y la línea de tiempo (aria-hidden lo pone la plantilla)."""
    return mark_safe(
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
        f'stroke-linejoin="round" focusable="false">{iconos()[nombre]}</svg>'
    )


def nombre(usuario) -> str:
    return (usuario.get_full_name() or usuario.get_username()) if usuario else ""


def fecha_con_urgencia(fecha):
    """«En 3 días» con su color de urgencia, para la nota de una clave. Vacío sin fecha."""
    return cuando(fecha) if fecha else ""


def monto(valor, moneda="MXN"):
    return format_html('<span class="dm-num">{}</span>', dinero(valor, moneda))


def tonos_dm(tonos: dict) -> dict:
    """`tonos=` para djangom.ui.registro.eventos_de_historial: los valores con el nombre de djangoM («activo» → «info»)."""
    return {clave: tono_dm(valor) for clave, valor in tonos.items()}


def siguiente_unica(permitidas: dict, orden) -> str:
    """La primera acción de `orden` que `permitidas` deja: la única que va como `dm-btn-primario`. "" si ninguna."""
    return next((clave for clave in orden if permitidas.get(clave)), "")


def etapas(nombres: list[str], indice: int, estado_actual: str = "actual") -> list[Etapa]:
    """Las anteriores a `indice` hechas, esa en `estado_actual` y las demás pendientes. `indice` fuera de rango (o
    igual al largo) deja todas hechas."""
    lista = []
    for i, n in enumerate(nombres):
        if i < indice:
            lista.append(Etapa(n, "hecho"))
        elif i == indice:
            lista.append(Etapa(n, estado_actual))
        else:
            lista.append(Etapa(n, "pendiente"))
    return lista


def con_perdida(nombres: list[str], alcanzadas: int, perdida: str) -> list[Etapa]:
    """Las `alcanzadas` primeras hechas y al final la etapa `perdida` (cancelada, rechazada)."""
    return [Etapa(n, "hecho") for n in nombres[:alcanzadas]] + [Etapa(perdida, "perdida")]


# Orden de trabajo

EO = EstadoOT
ETAPAS_OT = ["Abierta", "En proceso", "Terminada", "Entregada", "Cerrada"]
INDICE_OT = {EO.ABIERTA: 0, EO.EN_PROCESO: 1, EO.ESPERANDO_MATERIAL: 1, EO.TERMINADA: 2, EO.ENTREGADA: 3,
             EO.CERRADA: 5}  # fmt: skip


def etapas_de_ot(estado: str, *, en_proceso_antes: bool = False) -> list[Etapa]:
    """Abierta → En proceso → Terminada → Entregada → Cerrada. Esperando material es «En proceso» con alerta (el
    nombre lo dice); cancelada es perdida después de lo que alcanzó (`en_proceso_antes`: si llegó a trabajarse)."""
    if estado == EO.CANCELADA:
        return con_perdida(ETAPAS_OT, 2 if en_proceso_antes else 1, "Cancelada")
    if estado == EO.ESPERANDO_MATERIAL:
        lista = etapas(ETAPAS_OT, 1, "alerta")
        lista[1] = Etapa("Esperando material", "alerta")
        return lista
    return etapas(ETAPAS_OT, INDICE_OT[estado])


# Acta de equipo

ETAPAS_ACTA = ["Borrador", "Validada", "Entregada"]
INDICE_ACTA = {EstadoActa.BORRADOR: 0, EstadoActa.VALIDADO: 1, EstadoActa.ENTREGADO: 3}


def etapas_de_acta(estado: str) -> list[Etapa]:
    return etapas(ETAPAS_ACTA, INDICE_ACTA[estado])


# Remisión

R = EstadoRemision


def etapas_de_remision(estado: str, tipo: str, *, salida: bool) -> list[Etapa]:
    """Abierta → Salida de almacén → Facturada (o Devuelta en préstamo y prueba). Vencida es el préstamo fuera de plazo:
    alerta en la etapa en curso. Cancelada, perdida (solo se cancela sin salida)."""
    con_devolucion = tipo in (TipoRemision.PRESTAMO, TipoRemision.PRUEBA)
    final = "Devuelta" if con_devolucion and estado != R.FACTURADA else "Facturada"
    nombres = ["Abierta", "Salida de almacén", final]
    if estado == R.CANCELADA:
        return con_perdida(nombres, 1, "Cancelada")
    if estado in (R.FACTURADA, R.DEVUELTA):
        return etapas(nombres, 3)
    indice = 2 if salida else 1
    return etapas(nombres, indice, "alerta" if estado == R.VENCIDA else "actual")


def _fila(doc, url, tono, texto, detalle=None):
    return (doc.folio, url, tono_dm(tono), texto, detalle)


def ficha_ot(usuario, ot, *, registros, fotos, url_cliente: str, url_cotizacion: str, url_foto,
             ve_cliente: bool = True) -> dict:  # fmt: skip
    """Cabecera, eventos y relacionados de la OT. `ot` ya viene decorada (vistas_ot.decorar); `url_foto(adjunto)` da la
    liga de cada foto. Los relacionados salen solo de los módulos que el usuario puede ver."""
    from django.urls import reverse

    from nucleo.roles import puede_accion

    from .vistas_equipos import TONO_ESTADO as TONO_ACTA
    from .vistas_remisiones import TONO_ESTADO as TONO_REMISION

    cliente = format_html('<a href="{}">{}</a>', url_cliente, ot.cliente.nombre) if url_cliente else ot.cliente.nombre
    if not ve_cliente:
        cliente = ot.referencia or ot.folio  # Taller y Almacén no ven al cliente final
    compromiso = None
    if ot.fecha_compromiso:
        from djangom.formato import fecha_corta

        compromiso = fecha_corta(ot.fecha_compromiso)
    abierta = ot.estado in (EO.ABIERTA, EO.EN_PROCESO, EO.ESPERANDO_MATERIAL)
    sub = [ot.get_tipo_display(), ot.razon_social.nombre_corto]
    if ot.prioridad == "urgente":
        sub.insert(0, "Urgente")
    if ot.oc_cliente and ve_cliente:
        sub.append(f"OC {ot.oc_cliente}")
    claves = [
        Clave("Cliente" if ve_cliente else "Referencia", cliente),
        *([Clave("Vendedor", nombre(ot.vendedor))] if not ve_cliente and ot.vendedor_id else []),
        Clave("Compromiso", compromiso or "Sin fecha",
              nota=fecha_con_urgencia(ot.fecha_compromiso) if abierta and ot.fecha_compromiso else None),
        Clave("Asignada a", nombre(ot.asignado_a) or "Sin asignar"),
        Clave("Material", ot.sem_texto, tono=tono_dm(ot.sem_tono) if ot.sem_clave != "sin_material" else None),
        Clave("Equipos", f"{ot.cantidad} {'pieza' if ot.cantidad == 1 else 'piezas'}"),
    ]
    registros = list(registros)
    trabajada = any(r.evento == "estado" and any(ln.despues == "En proceso" for ln in r.lineas) for r in registros)
    from .vistas_ot import TONO_ESTADO

    cab = Cabecera(
        titulo=ot.folio, subtitulo=" · ".join(sub), estado=ot.get_estado_display(), estado_tono=tono_dm(ot.tono),
        icono=icono("tareas"), claves=claves, etapas=etapas_de_ot(ot.estado, en_proceso_antes=trabajada), nivel=1,
    )  # fmt: skip
    tonos = {EO(e).label: t for e, t in TONO_ESTADO.items()}
    eventos = eventos_de_historial(registros, tonos_dm(tonos))
    for f in fotos:
        eventos.append(Evento(f.subido_en, f"Foto: {f.descripcion or f.nombre}", None, icono("image"), None,
                              nombre(getattr(f, "subido_por", None)) or None, url_foto(f)))  # fmt: skip
    rel = []
    if ot.cotizacion_id and puede_accion(usuario, "cotizaciones", "ver"):
        c = ot.cotizacion
        rel.append(Relacionado("Cotización", [(c.folio, url_cotizacion or None, None, None, None)], icono("documento")))
    if puede_accion(usuario, "remisiones", "ver"):
        from nucleo.alcance import remisiones_visibles

        remisiones = list(remisiones_visibles(usuario, ot.remisiones.all()).order_by("-fecha", "-pk"))
        rel.append(Relacionado("Remisiones", [
            _fila(r, reverse("operacion:remision_detalle", args=[r.pk]), TONO_REMISION[r.estado], r.get_estado_display(),
                  f"{r.get_tipo_display()} · {dinero(r.total, r.moneda)}") for r in remisiones],
            icono("file"), vacio="Sin remisiones."))  # fmt: skip
    if puede_accion(usuario, "equipos", "ver"):
        actas = list(ot.actas.order_by("pk"))
        rel.append(Relacionado("Actas de equipo", [
            _fila(a, reverse("operacion:equipo_detalle", args=[a.pk]), TONO_ACTA[a.estado], a.get_estado_display(),
                  " ".join(filter(None, [a.marca, a.modelo])) or None) for a in actas],
            icono("award"), vacio="Sin actas todavía."))  # fmt: skip
    if puede_accion(usuario, "ordenes_compra", "ver"):
        from abasto.vistas_solicitudes import tono as tono_solicitud

        solicitudes = list(ot.solicitudes_compra.order_by("-fecha", "-pk"))
        rel.append(Relacionado("Solicitudes de compra", [
            _fila(s, reverse("compras:solicitud_detalle", args=[s.pk]), tono_solicitud(s.estado), s.get_estado_display())
            for s in solicitudes], icono("tareas"), vacio="Sin solicitudes de compra."))  # fmt: skip
        from djangom.compras.models import OrdenCompra

        from abasto.vistas_ordenes import NOMBRE_ESTADO, TONOS, estado_de
        from nucleo.alcance import ordenes_visibles

        ordenes = ordenes_visibles(usuario, OrdenCompra.objects.filter(coebsa__orden_trabajo=ot))
        filas = []
        for o in ordenes.select_related("proveedor", "coebsa").order_by("-fecha"):
            e = estado_de(o)
            filas.append(_fila(o, reverse("compras:orden_detalle", args=[o.pk]), TONOS[e], NOMBRE_ESTADO[e],
                               o.proveedor.nombre))  # fmt: skip
        rel.append(Relacionado("Órdenes de compra", filas, icono("building"), vacio="Sin órdenes de compra."))
    return {"cab": cab, "eventos": eventos, "relacionados": rel}


def ficha_remision(usuario, r, *, registros, devolucion: tuple, url_ot: str, url_cotizacion: str) -> dict:
    """Cabecera, eventos y relacionados de la remisión; `devolucion` es (texto, tono) de vistas_remisiones.devolucion."""
    from django.urls import reverse
    from djangom.formato import fecha_corta

    from nucleo.roles import puede_accion

    from .vistas_equipos import TONO_ESTADO as TONO_ACTA
    from .vistas_remisiones import TONO_ESTADO

    url_cliente = url_segura("catalogos:cliente_detalle", r.cliente_id)
    cliente = format_html('<a href="{}">{}</a>', url_cliente, r.cliente.nombre) if url_cliente else r.cliente.nombre
    claves = [Clave("Cliente", cliente)]
    if r.mostrar_precios:
        claves.append(Clave("Total", monto(r.total, r.moneda), nota=r.moneda if r.moneda != "MXN" else None))
    claves.append(Clave("Fecha", fecha_corta(r.fecha)))
    if r.salida_confirmada_en:
        claves.append(Clave("Salida de almacén", fecha_corta(r.salida_confirmada_en),
                            nota=nombre(r.salida_confirmada_por) or None))  # fmt: skip
    else:
        claves.append(Clave("Salida de almacén", "Pendiente", nota="Material apartado" if r.activa else None,
                            tono="aviso" if r.activa else None))  # fmt: skip
    if r.fecha_limite_devolucion:
        nota = fecha_con_urgencia(r.fecha_limite_devolucion) if r.activa else devolucion[0] or None
        claves.append(Clave("Devolver a más tardar", fecha_corta(r.fecha_limite_devolucion), nota=nota))
    else:
        claves.append(Clave("Factura", r.factura or "Sin facturar"))
    sub = [r.get_tipo_display(), r.razon_social.nombre_corto]
    if r.oc_cliente:
        sub.append(f"OC {r.oc_cliente}")
    cab = Cabecera(
        titulo=r.folio, subtitulo=" · ".join(sub), estado=r.get_estado_display(), estado_tono=tono_dm(TONO_ESTADO[r.estado]),
        icono=icono("file"), claves=claves, nivel=1,
        etapas=etapas_de_remision(r.estado, r.tipo, salida=r.salida_confirmada_en is not None),
    )  # fmt: skip
    eventos = eventos_de_historial(registros, tonos_dm({R(e).label: t for e, t in TONO_ESTADO.items()}))
    if r.firma_fecha:
        eventos.append(Evento(r.firma_fecha, f"Recibió {r.recibido_por}" if r.recibido_por else "Firma de recibido",
                              None, icono("check"), "bien"))  # fmt: skip
    rel = []
    if r.orden_trabajo_id and puede_accion(usuario, "ordenes_trabajo", "ver"):
        from .vistas_ot import TONO_ESTADO as TONO_OT

        ot = r.orden_trabajo
        rel.append(Relacionado("Orden de trabajo", [_fila(ot, url_ot or None, TONO_OT.get(ot.estado), ot.get_estado_display(),
                                                          ot.descripcion[:80])], icono("tareas")))  # fmt: skip
    if r.cotizacion_id and puede_accion(usuario, "cotizaciones", "ver"):
        rel.append(Relacionado("Cotización", [(r.cotizacion.folio, url_cotizacion or None, None, None, None)],
                               icono("documento")))  # fmt: skip
    if puede_accion(usuario, "equipos", "ver"):
        actas = list(r.actas.order_by("pk"))
        if actas or r.orden_trabajo_id:
            rel.append(Relacionado("Actas de equipo", [
                _fila(a, reverse("operacion:equipo_detalle", args=[a.pk]), TONO_ACTA[a.estado], a.get_estado_display(),
                      " ".join(filter(None, [a.marca, a.modelo])) or None) for a in actas],
                icono("award"), vacio="Sin actas ligadas."))  # fmt: skip
    if puede_accion(usuario, "costos", "ver"):
        costo = getattr(r, "costo_venta", None)  # sin costo, el acceso inverso lanza un AttributeError
        if costo is not None and costo.cancelada_en is None:
            texto = costo.get_estado_revision_display()
            rel.append(Relacionado("Costo de la venta", [(costo.documento_folio, url_segura("finanzas:costo_detalle", costo.pk) or None,
                                   "bien" if costo.estado_revision == "confirmado" else "aviso", texto, None)],
                                   icono("reportes")))  # fmt: skip
    return {"cab": cab, "eventos": eventos, "relacionados": rel}


def url_segura(nombre_url: str, *args) -> str:
    from django.urls import NoReverseMatch, reverse

    try:
        return reverse(nombre_url, args=args)
    except NoReverseMatch:
        return ""


def siguiente_acta(*, puede_editar: bool, estado: str, faltantes: list) -> str:
    """Entregar si ya no falta nada; si falta, capturar (guardar) es lo que sigue. Entregada: nada."""
    if not puede_editar or estado == EstadoActa.ENTREGADO:
        return ""
    return "guardar" if faltantes else "entregar"


def ficha_acta(usuario, acta, *, registros, archivos, servicios, faltantes, url_ot: str, url_remision: str) -> dict:
    from djangom.formato import fecha_corta

    from nucleo.roles import puede_accion

    from .vistas_equipos import TONO_ESTADO

    url_cliente = url_segura("catalogos:cliente_detalle", acta.cliente_id) if acta.cliente_id else ""
    cliente = acta.cliente.nombre if acta.cliente_id else "Sin cliente"
    if url_cliente:
        cliente = format_html('<a href="{}">{}</a>', url_cliente, cliente)
    entrega = acta.fecha_entrega or (acta.entregado_en and acta.entregado_en.date())
    claves = [
        Clave("Cliente", cliente),
        Clave("Equipo", " ".join(filter(None, [acta.marca, acta.modelo])) or "—",
              nota=f"{acta.cantidad_equipos} {'equipo' if acta.cantidad_equipos == 1 else 'equipos'}"),
        Clave("Serie de la bomba", acta.series_bomba or "—"),
        Clave("Entrega", fecha_corta(entrega) if entrega else "Sin fecha"),
    ]  # fmt: skip
    if acta.estado != EstadoActa.ENTREGADO:
        n = len(faltantes)
        claves.append(Clave("Pendientes para entregar", str(n) if n else "Ninguno",
                            nota="Lista en el aviso" if n else "Lista para entregar", tono="aviso" if n else "bien"))
    cab = Cabecera(
        titulo=acta.folio, subtitulo=f"Rev. {acta.rev} · {acta.razon_social.nombre_corto} · {fecha_corta(acta.fecha)}",
        estado=acta.get_estado_display(), estado_tono=tono_dm(TONO_ESTADO[acta.estado]), icono=icono("award"),
        claves=claves, etapas=etapas_de_acta(acta.estado), nivel=1,
    )  # fmt: skip
    eventos = eventos_de_historial(registros, tonos_dm({EstadoActa(e).label: t for e, t in TONO_ESTADO.items()}))
    for s in servicios:
        eventos.append(Evento(s.fecha, f"Servicio: {s.get_tipo_display()}", s.descripcion[:200], icono("tareas"), None,
                              s.tecnico or nombre(s.creado_por) or None))  # fmt: skip
    for a in archivos:
        eventos.append(Evento(a.subido_en, f"Archivo: {a.nombre}", a.tipo.nombre if a.tipo_id else None, icono("file"),
                              None, nombre(a.subido_por) or None,
                              url_segura("operacion:equipo_archivo_ver", acta.pk, a.pk) or None))  # fmt: skip
    for lado, quien in (("proveedor", acta.razon_social.nombre_corto), ("cliente", "el cliente")):
        fecha = getattr(acta, f"firma_{lado}_fecha")
        if fecha and getattr(acta, f"firma_{lado}"):
            eventos.append(Evento(fecha, f"Firmó por {quien}", getattr(acta, f"firma_{lado}_nombre") or None,
                                  icono("check"), "bien"))  # fmt: skip
    rel = []
    if acta.orden_trabajo_id and puede_accion(usuario, "ordenes_trabajo", "ver"):
        from .vistas_ot import TONO_ESTADO as TONO_OT

        ot = acta.orden_trabajo
        rel.append(Relacionado("Orden de trabajo", [_fila(ot, url_ot or None, TONO_OT.get(ot.estado), ot.get_estado_display(),
                                                          ot.descripcion[:80])], icono("tareas")))  # fmt: skip
    if acta.remision_id and puede_accion(usuario, "remisiones", "ver"):
        from .vistas_remisiones import TONO_ESTADO as TONO_REM

        r = acta.remision
        rel.append(Relacionado("Remisión", [_fila(r, url_remision or None, TONO_REM[r.estado], r.get_estado_display(),
                                                  r.get_tipo_display())], icono("file")))  # fmt: skip
    return {"cab": cab, "eventos": eventos, "relacionados": rel}
