"""Fotos del iPhone (HEIC/HEIF): Pillow las abre con pillow-heif y se guardan como JPEG.

Se convierten porque WeasyPrint (PDF con fotos) y los navegadores fuera de Safari no pintan HEIC. El opener se registra
una vez, en `NucleoConfig.ready()`, antes de que cualquier `ImageField` valide un archivo.
"""

from io import BytesIO
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageOps

HEIF = {"HEIF", "HEIC"}  # el `format` con que Pillow reporta una foto abierta con pillow-heif
ACEPTA_HEIF = "image/heic,image/heif"
CALIDAD_JPEG = 85


def registrar() -> None:
    from pillow_heif import register_heif_opener

    register_heif_opener()


def es_heif(archivo) -> bool:
    return getattr(getattr(archivo, "image", None), "format", None) in HEIF


def a_jpeg(archivo):
    """`archivo` (ya validado por un ImageField) como JPEG si es HEIC/HEIF, con la orientación EXIF aplicada; si no,
    tal cual."""
    if not es_heif(archivo):
        return archivo
    archivo.seek(0)
    with Image.open(archivo) as original:
        imagen = ImageOps.exif_transpose(original).convert("RGB")
    salida = BytesIO()
    imagen.save(salida, "JPEG", quality=CALIDAD_JPEG, optimize=True)
    nombre = f"{Path(archivo.name or 'foto').stem}.jpg"
    jpeg = SimpleUploadedFile(nombre, salida.getvalue(), content_type="image/jpeg")
    jpeg.image = imagen
    imagen.format = "JPEG"
    return jpeg


def ligera(archivo, lado: int = 1200):
    """`archivo` (ya validado por un ImageField) listo para guardar como logo: con la orientación aplicada, en RGB (los
    JPEG en CMYK de imprenta no se ven bien en el navegador ni en el PDF) y con el lado más largo de `lado` px a lo más.
    Con transparencia o si venía en PNG sale PNG; si no, JPEG."""
    archivo.seek(0)
    with Image.open(archivo) as original:
        era_png = original.format == "PNG"
        imagen = ImageOps.exif_transpose(original)
        imagen.load()
    con_alfa = imagen.mode in ("RGBA", "LA") or (imagen.mode == "P" and "transparency" in imagen.info)
    imagen = imagen.convert("RGBA" if con_alfa else "RGB")
    imagen.thumbnail((lado, lado), Image.Resampling.LANCZOS)
    salida = BytesIO()
    if con_alfa or era_png:  # los PNG de un logo (bordes netos, colores planos) no se pasan a JPEG
        imagen.save(salida, "PNG", optimize=True)
        extension, tipo = "png", "image/png"
    else:
        imagen.save(salida, "JPEG", quality=90, optimize=True)
        extension, tipo = "jpg", "image/jpeg"
    nombre = f"{Path(archivo.name or 'logo').stem}.{extension}"
    ligera_ = SimpleUploadedFile(nombre, salida.getvalue(), content_type=tipo)
    ligera_.image = imagen
    imagen.format = extension.upper() if extension == "png" else "JPEG"
    return ligera_
