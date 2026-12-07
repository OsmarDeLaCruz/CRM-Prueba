"""Tarea 21 del 30 de noviembre: la familia «Servicio» (sembrada) y «Servicios» (venida de la plataforma anterior) eran la
misma. Los productos y las partidas de «Servicios» pasan a «Servicio» y la repetida se borra. Si solo existe una, no hace
nada; si «Servicio» no existe pero «Servicios» sí, queda como la única (se conserva su clave)."""

from django.db import migrations


def unir(apps, schema_editor):
    Familia = apps.get_model("nucleo", "Familia")
    Ficha = apps.get_model("almacen", "FichaProducto")
    Partida = apps.get_model("comercial", "PartidaCotizacion")
    plural = Familia.objects.filter(nombre__iexact="servicios").first()
    singular = Familia.objects.filter(nombre__iexact="servicio").exclude(pk=plural.pk if plural else None).first()
    if plural is None or singular is None:
        return
    Ficha.objects.filter(familia=plural.clave).update(familia=singular.clave)
    Partida.objects.filter(familia=plural.clave).update(familia=singular.clave)
    plural.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("catalogos", "0003_solicitud_producto"),
        ("nucleo", "0013_equivalencia_supabase"),
        ("almacen", "0011_material_no_inventariado"),
        ("comercial", "0017_margen_partida"),
    ]

    operations = [migrations.RunPython(unir, migrations.RunPython.noop)]
