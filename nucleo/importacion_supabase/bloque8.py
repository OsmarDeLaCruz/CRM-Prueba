"""Bloque 8: archivos de los buckets de Supabase (`Supa_respaldo/storage/`): fotos de productos y de partidas, firmas de
actas y remisiones y documentos adjuntos.

- Solo se copia lo que algún registro usa, y una sola vez por contenido (sha256) dentro de cada carpeta de destino: las
  seis copias repetidas del respaldo no se duplican. Una carpeta distinta guarda su propia copia porque `nucleo.media`
  decide quién lee cada archivo por la carpeta (productos/ es del portal; partidas/ y firmas/ no).
- El nombre en el destino es `<carpeta>/<16 hex del sha256><extensión>`; no lleva el id del dueño ni el nombre original.
- Se escribe con el almacenamiento configurado (`default_storage`: MEDIA_ROOT o S3). Para producción, correr el bloque
  con `MEDIA_ROOT` apuntando a una carpeta de paso y copiarla al almacenamiento del servidor.
- Los archivos que ningún registro usa (logos subidos al bucket de productos) no se importan: se listan al final.
"""

import hashlib
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.embudo.models import Oportunidad
from djangom.ventas.models import PartidaVenta

from almacen.models import FichaProducto
from comercial.models import Levantamiento, PaqueteComponentes, PartidaCotizacion
from nucleo.models import RazonSocial
from operacion.models import Equipo, Remision

from .base import Contexto, fecha_hora, texto


def importar(ctx: Contexto) -> None:
    fotos(ctx)
    firmas(ctx)
    documentos(ctx)
    sin_dueno(ctx)


def guardar(ctx: Contexto, bucket: str, ruta: str, carpeta: str) -> str | None:
    """Copia el archivo al almacenamiento con su nombre por contenido y devuelve ese nombre (None si no está)."""
    origen = ctx.origen.archivo(bucket, ruta)
    if origen is None:
        ctx.informe.error(f"Archivo {bucket}/{ruta}: no está en el respaldo.")
        return None
    ctx.usados.add((bucket, ruta))
    datos = origen.read_bytes()
    nombre = f"{carpeta}/{hashlib.sha256(datos).hexdigest()[:16]}{Path(ruta).suffix.lower()}"
    if not default_storage.exists(nombre):
        default_storage.save(nombre, ContentFile(datos))
        ctx.informe.creados["archivos copiados"] += 1
    else:
        ctx.informe.existentes["archivos ya copiados"] += 1
    return nombre


def _poner(ctx: Contexto, modelo, filtro: dict, campo: str, bucket: str, ruta: str, carpeta: str) -> None:
    """Pone el archivo en `campo` del registro si todavía no tiene uno (repetir el bloque no cambia nada)."""
    registro = modelo.objects.filter(**filtro).first()
    if registro is None or getattr(registro, campo):
        ctx.usados.add((bucket, ruta))
        return
    nombre = guardar(ctx, bucket, ruta, carpeta)
    if nombre:
        modelo.objects.filter(**filtro).update(**{campo: nombre})
        ctx.informe.creados["archivos ligados"] += 1


def fotos(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("productos"):
        producto = ctx.objeto("productos", fila["id"], Producto)
        if fila.get("imagen_url") and producto is not None:
            _poner(ctx, FichaProducto, {"producto": producto}, "imagen", "productos", fila["imagen_url"], "productos")
    for fila in ctx.origen.filas("cotizacion_partidas"):
        partida = ctx.objeto("cotizacion_partidas", fila["id"], PartidaVenta)
        if fila.get("imagen_url") and partida is not None:
            _poner(ctx, PartidaCotizacion, {"partida": partida}, "imagen", "productos", fila["imagen_url"], "partidas")
    for fila in ctx.origen.filas("componente_sets"):
        paquete = ctx.objeto("componente_sets", fila["id"], PaqueteComponentes)
        if fila.get("imagen_url") and paquete is not None:
            _poner(ctx, PaqueteComponentes, {"pk": paquete.pk}, "imagen", "productos", fila["imagen_url"], "paquetes")
    for fila in ctx.origen.filas("razones_sociales"):
        razon = ctx.objeto("razones_sociales", fila["id"], RazonSocial)
        if fila.get("logo_url") and razon is not None:
            _poner(ctx, RazonSocial, {"pk": razon.pk}, "logo", "logos", fila["logo_url"], "razones")


def firmas(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("equipos"):
        acta = ctx.objeto("equipos", fila["id"], Equipo)
        if acta is None:
            continue
        for viejo, nuevo in (("firma_proveedor_url", "firma_proveedor"), ("firma_cliente_url", "firma_cliente")):
            if fila.get(viejo):
                _poner(ctx, Equipo, {"pk": acta.pk}, nuevo, "firmas", fila[viejo], "firmas/equipos")
    for fila in ctx.origen.filas("remisiones"):
        remision = ctx.objeto("remisiones", fila["id"], Remision)
        if remision is None:
            continue
        ruta = fila.get("firma_url")
        if not ruta:  # la firma se subió pero la remisión no guardó su ruta: el nombre de la carpeta es el id de la remisión
            ruta = next((a["ruta"] for a in ctx.origen.inventario("firmas") if a["ruta"].startswith(f"remisiones/{fila['id']}/")), None)
        if ruta:
            _poner(ctx, Remision, {"pk": remision.pk}, "firma", "firmas", ruta, "firmas/remisiones")


DOCUMENTOS = (("cliente_documentos", "cliente_id", "clientes", Contacto, "ruta", "documentos"),
              ("proveedor_documentos", "proveedor_id", "proveedores", Contacto, "ruta", "documentos"),
              ("oportunidad_documentos", "oportunidad_id", "oportunidades", Oportunidad, "ruta", "documentos"),
              ("equipo_archivos", "equipo_id", "equipos", Equipo, "url", "equipos"),
              ("levantamiento_archivos", "levantamiento_id", "levantamientos", Levantamiento, "url", "documentos"))  # fmt: skip


def documentos(ctx: Contexto) -> None:
    """Los documentos sobre un registro pasan por djangom.adjuntos (revisa el tipo de archivo y guarda su sha256)."""
    for tabla, columna, padre, modelo, campo_ruta, bucket in DOCUMENTOS:
        for fila in ctx.origen.filas(tabla):
            if fila.get(campo_ruta):
                ctx.usados.add((bucket, fila[campo_ruta]))
            if ctx.objeto_id(tabla, fila["id"]):
                ctx.informe.existentes[tabla] += 1
                continue
            objeto = ctx.objeto(padre, fila[columna], modelo)
            origen = ctx.origen.archivo(bucket, fila[campo_ruta]) if fila.get(campo_ruta) else None
            if objeto is None or origen is None:
                ctx.informe.error(f"{tabla} {fila['id']}: falta su registro o su archivo.")
                continue
            ctx.usados.add((bucket, fila[campo_ruta]))
            datos = origen.read_bytes()
            sha = hashlib.sha256(datos).hexdigest()
            existente = Adjunto.objects.filter(sha256=sha, object_id=str(objeto.pk)).first()
            try:
                adjunto = existente or adjuntos.subir(
                    objeto, SimpleUploadedFile(texto(fila.get("nombre")) or origen.name, datos, content_type=fila.get("tipo_mime") or ""),
                    ctx.usuario_de(fila.get("created_by")),
                )  # fmt: skip
            except ValidationError as e:
                ctx.informe.error(f"{tabla} {fila['id']}: {'; '.join(e.messages)}")
                continue
            Adjunto.objects.filter(pk=adjunto.pk).update(subido_en=fecha_hora(fila["created_at"]))
            ctx.ligar(tabla, fila["id"], adjunto)
            ctx.informe.creados[tabla] += 1


def sin_dueno(ctx: Contexto) -> None:
    """Lo del respaldo cuyo contenido ningún registro usa: no se importa, se avisa (basura de pruebas o de otra versión)."""
    buckets = ("productos", "firmas", "documentos", "equipos", "logos")
    usados = {a["sha256"] for b in buckets for a in ctx.origen.inventario(b) if (b, a["ruta"]) in ctx.usados}
    for bucket in buckets:
        for archivo in ctx.origen.inventario(bucket):
            if archivo["sha256"] in usados or archivo.get("duplicado_de"):
                continue
            ctx.informe.aviso(f"Archivo sin registro, no se importa: {bucket}/{archivo['ruta']} ({archivo['bytes']} bytes).")
