from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def llenar(apps, schema_editor):
    """El mismo cálculo que `salida.refrescar_saliente`, en un solo UPDATE para todas las conversaciones."""
    Conversacion = apps.get_model("djangom_bandeja", "Conversacion")
    Mensaje = apps.get_model("djangom_bandeja", "Mensaje")
    ultimo = (
        Mensaje.objects.filter(conversacion_id=OuterRef("pk"), direccion="saliente")
        .exclude(estado="fallido").order_by("-momento", "-pk").values("momento")[:1]
    )  # fmt: skip
    Conversacion.objects.using(schema_editor.connection.alias).update(ultimo_saliente_en=Subquery(ultimo))


class Migration(migrations.Migration):
    dependencies = [("djangom_bandeja", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="conversacion", name="ultimo_saliente_en", field=models.DateTimeField(blank=True, null=True)
        ),
        migrations.RunPython(llenar, migrations.RunPython.noop),
    ]
