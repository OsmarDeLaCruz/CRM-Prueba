"""Tipos de archivo del levantamiento (fotos y croquis) en djangom.adjuntos, como en el original."""

from django.db import migrations

TIPOS = [
    ("Equipo actual", "levantamiento_equipo_actual"),
    ("Placa de datos", "levantamiento_placa_datos"),
    ("Tubería o instalación", "levantamiento_tuberia_instalacion"),
    ("Área disponible", "levantamiento_area_disponible"),
    ("Croquis", "levantamiento_croquis"),
    ("Otro del levantamiento", "levantamiento_otro"),
]
EXTENSIONES = "jpg, jpeg, png, webp, heic, pdf"


def crear(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    TipoDocumento = apps.get_model("djangom_adjuntos", "TipoDocumento")
    ct, _ = ContentType.objects.get_or_create(app_label="comercial", model="levantamiento")
    for orden, (nombre, clave) in enumerate(TIPOS, start=1):
        tipo, _ = TipoDocumento.objects.get_or_create(
            nombre=nombre, defaults={"extensiones": EXTENSIONES, "orden": orden, "extra": {"clave": clave}}
        )
        tipo.modelos.add(ct)


def quitar(apps, schema_editor):
    TipoDocumento = apps.get_model("djangom_adjuntos", "TipoDocumento")
    TipoDocumento.objects.filter(nombre__in=[n for n, _ in TIPOS]).update(activo=False)


class Migration(migrations.Migration):
    dependencies = [
        ("comercial", "0001_initial"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("djangom_adjuntos", "0001_initial"),
    ]
    operations = [migrations.RunPython(crear, quitar)]
