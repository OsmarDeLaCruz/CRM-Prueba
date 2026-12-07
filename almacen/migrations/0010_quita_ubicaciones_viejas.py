from django.db import migrations

CLAVE_ANAQUEL = "ANAQUEL"


def quitar(apps, schema_editor):
    """Las ubicaciones de antes (CEN-A1…A6, etc.) ya no se usan: lo que estaba en ellas queda en «Anaquel» del mismo
    almacén, con su nivel, y se borran. Un producto que ya tenía ese Anaquel y nivel no se duplica."""
    Ubicacion = apps.get_model("almacen", "Ubicacion")
    UbicacionProducto = apps.get_model("almacen", "UbicacionProducto")
    for vieja in Ubicacion.objects.exclude(clave=CLAVE_ANAQUEL):
        anaquel, _ = Ubicacion.objects.get_or_create(
            almacen_id=vieja.almacen_id, clave=CLAVE_ANAQUEL, defaults={"descripcion": "Anaquel"}
        )
        for fila in UbicacionProducto.objects.filter(ubicacion=vieja):
            if UbicacionProducto.objects.filter(ficha_id=fila.ficha_id, ubicacion=anaquel, nivel=fila.nivel).exists():
                fila.delete()
            else:
                fila.ubicacion = anaquel
                fila.save(update_fields=["ubicacion"])
        vieja.delete()


class Migration(migrations.Migration):

    dependencies = [
        ("almacen", "0009_sin_niveles_de_ubicacion"),
    ]

    operations = [
        migrations.RunPython(quitar, migrations.RunPython.noop),
    ]
