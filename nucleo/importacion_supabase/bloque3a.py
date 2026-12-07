"""Bloque 3a: catálogos comerciales (resultados y próximas acciones de seguimiento, motivos de pérdida, términos y
condiciones, parámetros, folios), paquetes de componentes y levantamientos.

- Las etapas del embudo de ahora (Nueva, Calificada, Propuesta enviada, Negociación, Ganada, Perdida) mandan: las
  oportunidades de la base anterior se acomodan en ellas (bloque 3c) y su etapa de entonces queda en `extra`.
- Los parámetros de la base anterior (IVA, tipos de cambio, umbral de forecast, vigencia) sustituyen a los de ahora.
- La numeración de cotizaciones continúa después del último folio de la base anterior.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.embudo.models import MotivoPerdida

from comercial.models import (
    ComponentePaquete,
    Levantamiento,
    PaqueteComponentes,
    ProximaAccion,
    ResultadoSeguimiento,
)
from nucleo.folios import continuar_cotizaciones
from nucleo.models import Parametros, RazonSocial, TerminosCondiciones

from .base import Contexto, continuar_serie, datos_del_modelo, decimal, fecha_hora, numero_de_folio, texto

PARAMETROS = {
    "iva_porcentaje": "iva_tasa", "umbral_forecast_general": "umbral_forecast",
    "vigencia_default_cotizacion_dias": "vigencia_cotizacion_dias", "tipo_cambio_usd": "tc_usd",
    "tipo_cambio_eur": "tc_eur",
}  # fmt: skip
SIN_DESTINO = {
    "umbral_forecast_marca": "el umbral por marca ahora se captura por marca (UmbralMarca)",
    "marca_forecast_excepcion": "el umbral por marca ahora se captura por marca (UmbralMarca)",
    "dias_maximos_prestamo": "no existe un parámetro de días de préstamo",
}


def importar(ctx: Contexto) -> None:
    resultados(ctx)
    acciones(ctx)
    terminos(ctx)
    parametros(ctx)
    paquetes(ctx)
    levantamientos(ctx)


def _catalogo(ctx: Contexto, tabla: str, modelo, campo_activo: str) -> None:
    for fila in ctx.origen.filas(tabla):
        if ctx.objeto_id(tabla, fila["id"]):
            ctx.informe.existentes[tabla] += 1
            continue
        nombre = texto(fila["nombre"], 120 if modelo is ProximaAccion else 80)
        objeto = modelo.objects.filter(nombre__iexact=nombre).first()
        if objeto is None:
            objeto = modelo.objects.create(nombre=nombre, orden=int(fila.get("orden") or 0),
                                           **{campo_activo: bool(fila.get("activo", True))})  # fmt: skip
            ctx.informe.creados[tabla] += 1
        else:
            ctx.informe.existentes[tabla] += 1
        ctx.ligar(tabla, fila["id"], objeto)


def resultados(ctx: Contexto) -> None:
    _catalogo(ctx, "resultados_seguimiento", ResultadoSeguimiento, "activo")


def acciones(ctx: Contexto) -> None:
    _catalogo(ctx, "acciones_seguimiento", ProximaAccion, "activo")


def motivo_perdida(ctx: Contexto, nombre: str) -> MotivoPerdida:
    """El motivo del catálogo de ahora con ese nombre (se crea si el de entonces no existe)."""
    nombre = texto(nombre, 80)
    motivo = MotivoPerdida.objects.filter(nombre__iexact=nombre).first()
    if motivo is None:
        motivo = MotivoPerdida.objects.create(nombre=nombre, orden=100)
        ctx.informe.aviso(f"Motivo de pérdida «{nombre}» no estaba en el catálogo: se creó.")
    return motivo


def terminos(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("terminos_condiciones"):
        if ctx.objeto_id("terminos_condiciones", fila["id"]):
            ctx.informe.existentes["terminos_condiciones"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila.get("razon_social_id"), RazonSocial)
        nombre = texto(fila["nombre"], 120)
        try:
            with transaction.atomic():
                machote = TerminosCondiciones.objects.create(
                    nombre=nombre, texto=(fila.get("contenido") or "").strip(), razon_social=razon,
                    por_defecto=bool(fila.get("es_default")), activo=bool(fila.get("activo", True)),
                )  # fmt: skip
        except IntegrityError:
            machote = TerminosCondiciones.objects.create(nombre=nombre, texto=(fila.get("contenido") or "").strip(),
                                                         razon_social=razon, activo=bool(fila.get("activo", True)))  # fmt: skip
            ctx.informe.aviso(f"Términos «{nombre}»: ya había uno por defecto en su ámbito; este queda sin marcar.")
        extras = [texto(fila.get(c)) for c in ("tiempo_entrega_texto", "condiciones_pago_texto", "lugar_entrega",
                                              "notas_observaciones")]  # fmt: skip
        if any(extras):
            ctx.informe.aviso(f"Términos «{nombre}»: el machote de ahora solo lleva el texto; sus datos de entrega y pago "
                              "(tiempo, condiciones, lugar) siguen en cada cotización.")  # fmt: skip
        ctx.ligar("terminos_condiciones", fila["id"], machote)
        ctx.informe.creados["terminos_condiciones"] += 1


def parametros(ctx: Contexto) -> None:
    actuales = Parametros.actuales()
    cambios = False
    for fila in ctx.origen.filas("configuracion"):
        if ctx.objeto_id("configuracion", fila["id"]):
            ctx.informe.existentes["configuracion"] += 1
            continue
        clave = fila["clave"]
        if clave in PARAMETROS:
            valor = decimal(fila["valor"])
            if valor is None:
                ctx.informe.aviso(f"Parámetro {clave}: valor «{fila['valor']}» no es un número, no se importa.")
                continue
            campo = PARAMETROS[clave]
            setattr(actuales, campo, int(valor) if campo == "vigencia_cotizacion_dias" else valor)
            cambios = True
        elif clave in SIN_DESTINO:
            ctx.informe.aviso(f"Parámetro {clave} ({fila['valor']}): {SIN_DESTINO[clave]}.")
        ctx.ligar("configuracion", fila["id"], actuales)
        ctx.informe.creados["configuracion"] += 1
    if cambios:
        actuales.save()
    _folios(ctx)


def _folios(ctx: Contexto) -> None:
    """Que la numeración de cotizaciones siga después de la última de la base anterior (folio de cotización o contador)."""
    ultimos = [int(f["ultimo_numero"]) for f in ctx.origen.filas("folios") if f["documento"] == "cotizacion"]
    ultimos += [int(c["folio"]) for c in ctx.origen.filas("cotizaciones") if str(c["folio"]).isdigit()]
    if ultimos:
        continuar_cotizaciones(max(ultimos))


def paquetes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("componente_sets"):
        if ctx.objeto_id("componente_sets", fila["id"]):
            ctx.informe.existentes["componente_sets"] += 1
            continue
        nombre = texto(fila["nombre"], 120)
        base, n = nombre, 2
        while PaqueteComponentes.objects.filter(nombre=nombre).exists():
            nombre, n = f"{base} ({n})", n + 1
        paquete = PaqueteComponentes.objects.create(nombre=nombre, descripcion=(fila.get("descripcion") or "").strip(),
                                                    creado_por=ctx.usuario_de(fila.get("created_by")))  # fmt: skip
        PaqueteComponentes.objects.filter(pk=paquete.pk).update(creado=fecha_hora(fila["created_at"]))
        ctx.ligar("componente_sets", fila["id"], paquete)
        ctx.informe.creados["componente_sets"] += 1
    for fila in ctx.origen.filas("componente_set_items"):
        if ctx.objeto_id("componente_set_items", fila["id"]):
            ctx.informe.existentes["componente_set_items"] += 1
            continue
        paquete = ctx.objeto("componente_sets", fila["set_id"], PaqueteComponentes)
        if paquete is None:
            ctx.informe.error(f"Componente de paquete {fila['id']}: su paquete no se importó.")
            continue
        componente = ComponentePaquete.objects.create(
            paquete=paquete, orden=int(fila.get("orden") or 0), producto=ctx.objeto("productos", fila.get("producto_id"), Producto),
            descripcion=texto(fila.get("descripcion"), 300) or "Componente", cantidad=decimal(fila.get("cantidad"), Decimal("1")),
            costo_unitario=max(decimal(fila.get("costo_unitario"), Decimal("0")), Decimal("0")),
            moneda=fila.get("moneda") or "MXN", requiere_compra=bool(fila.get("requiere_compra")),
            notas=(fila.get("notas") or "").strip(),
        )  # fmt: skip
        ctx.ligar("componente_set_items", fila["id"], componente)
        ctx.informe.creados["componente_set_items"] += 1


# Levantamientos

RENOMBRADOS = {"planta_ubicacion": "planta", "token_publico": "token"}


def levantamientos(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("levantamientos"):
        if ctx.objeto_id("levantamientos", fila["id"]):
            ctx.informe.existentes["levantamientos"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        if razon is None:
            ctx.informe.error(f"Levantamiento {fila['folio']}: su razón social no se importó.")
            continue
        datos = datos_del_modelo(Levantamiento, fila, ctx, f"Levantamiento {fila['folio']}", renombres=RENOMBRADOS)
        persona = ctx.objeto("cliente_contactos", fila.get("contacto_id"), PersonaDeContacto)
        try:
            with transaction.atomic():
                levantamiento = Levantamiento(
                    razon_social=razon, cliente=ctx.objeto("clientes", fila.get("cliente_id"), Contacto),
                    persona=persona, vendedor=ctx.usuario_de(fila.get("vendedor_id")),
                    creado_por=ctx.usuario_de(fila.get("created_by")),
                    seleccionado_por=ctx.usuario_de(fila.get("seleccionado_por")), **datos,
                )  # fmt: skip
                levantamiento.save()
                Levantamiento.objects.filter(pk=levantamiento.pk).update(
                    creado=fecha_hora(fila["created_at"]), actualizado=fecha_hora(fila["updated_at"]))
                ctx.ligar("levantamientos", fila["id"], levantamiento)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Levantamiento {fila['folio']}: {e}")
            continue
        ctx.informe.creados["levantamientos"] += 1
    _continuar_folios(ctx)


def _continuar_folios(ctx: Contexto) -> None:
    """El siguiente levantamiento de cada empresa sigue después del último que llegó."""
    mayor: dict[str, tuple[int, int]] = {}
    for fila in ctx.origen.filas("levantamientos"):
        hallado = numero_de_folio(fila["folio"])
        if hallado and hallado > mayor.get(fila["razon_social_id"], (0, 0)):
            mayor[fila["razon_social_id"]] = hallado
    for uuid, (anio, numero) in mayor.items():
        razon = ctx.objeto("razones_sociales", uuid, RazonSocial)
        if razon is not None:
            continuar_serie(razon, "levantamiento", numero, anio)
