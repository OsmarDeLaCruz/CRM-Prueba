"""Carga masiva de fotos de productos: cada archivo se llama como la clave del producto («00-1030-55.jpg») y su imagen
pasa a ser la foto del producto. Es la forma de asociar fotos en lote ahora que no hay imágenes genéricas.

Una clave con diagonal («A/10») se escribe con guion bajo en el nombre del archivo («A_10.jpg»). Lo que no se puede
asociar (clave que no existe, archivo que no es imagen o que pesa demasiado) se reporta archivo por archivo y no frena
al resto.
"""

from dataclasses import dataclass
from pathlib import Path

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto

from almacen.models import FichaProducto
from nucleo.fotos import ACEPTA_HEIF, HEIF, a_jpeg

FOTO_MAX_MB = 5
FORMATOS = {"JPEG", "PNG", "WEBP", *HEIF}
ACEPTA = f"image/jpeg,image/png,image/webp,{ACEPTA_HEIF}"
MAXIMO_POR_CARGA = 100


@dataclass(frozen=True)
class Resultado:
    archivo: str
    estado: str  # asociada | sin_producto | no_es_imagen | muy_pesada
    producto: Producto | None = None

    @property
    def asociada(self) -> bool:
        return self.estado == "asociada"

    @property
    def motivo(self) -> str:
        return {
            "asociada": "Foto asociada",
            "sin_producto": "No hay un producto con esa clave",
            "no_es_imagen": "No es una imagen JPG, PNG, WEBP o HEIC",
            "muy_pesada": f"Pesa más de {FOTO_MAX_MB} MB",
        }[self.estado]


def clave_de(nombre: str) -> str:
    """La clave que dice el nombre del archivo: sin carpeta ni extensión."""
    return Path(nombre.replace("\\", "/")).stem.strip()


def producto_de(clave: str) -> Producto | None:
    """El producto activo con esa clave (sin distinguir mayúsculas; con «_» por «/» o «-»)."""
    if not clave:
        return None
    for candidata in dict.fromkeys([clave, clave.replace("_", "/"), clave.replace("_", "-")]):
        producto = Producto.objects.filter(codigo__iexact=candidata, activo=True).first()
        if producto is not None:
            return producto
    return None


def _imagen(archivo):
    """El archivo validado como imagen (con `.image`) o None."""
    try:
        validada = forms.ImageField().clean(archivo)
    except ValidationError:
        return None
    return validada if getattr(getattr(validada, "image", None), "format", None) in FORMATOS else None


def asociar(archivos, usuario) -> list[Resultado]:
    """Asocia cada archivo a su producto. Una foto nueva reemplaza a la que tuviera."""
    resultados = []
    for archivo in list(archivos)[:MAXIMO_POR_CARGA]:
        nombre = archivo.name
        if archivo.size > FOTO_MAX_MB * 1024 * 1024:
            resultados.append(Resultado(nombre, "muy_pesada"))
            continue
        producto = producto_de(clave_de(nombre))
        if producto is None:
            resultados.append(Resultado(nombre, "sin_producto"))
            continue
        imagen = _imagen(archivo)
        if imagen is None:
            resultados.append(Resultado(nombre, "no_es_imagen"))
            continue
        with transaction.atomic():
            ficha, _ = FichaProducto.objects.get_or_create(producto=producto)
            antes = ficha.imagen.name
            ficha.imagen.save(producto.codigo.replace("/", "_") + ".jpg" if imagen.image.format in HEIF else nombre,
                              a_jpeg(imagen), save=True)  # fmt: skip
            registrar(producto, usuario, Evento.CAMPO, {"imagen": [antes, ficha.imagen.name]}, "Foto cargada en lote.")
        resultados.append(Resultado(nombre, "asociada", producto))
    return resultados
