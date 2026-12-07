"""Las familias que eran una lista fija en el código (catalogos.forms.FAMILIAS), con sus mismas claves: los productos
ya guardados las siguen encontrando. COEBSA agrega o desactiva en Configuración › Familias de productos."""

from django.db import migrations

FAMILIAS = [("sello", "Sello"), ("o_ring", "O-ring"), ("empaque", "Empaque"), ("impulsor", "Impulsor"),
            ("motor", "Motor"), ("bomba", "Bomba"), ("refaccion", "Refacción"), ("intercambiador", "Intercambiador"),
            ("servicio", "Servicio"), ("otro", "Otro")]  # fmt: skip


def sembrar(apps, schema_editor):
    Familia = apps.get_model("nucleo", "Familia")
    for clave, nombre in FAMILIAS:
        Familia.objects.get_or_create(clave=clave, defaults={"nombre": nombre})


class Migration(migrations.Migration):
    dependencies = [("nucleo", "0006_familias_e_imagenes_genericas")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
