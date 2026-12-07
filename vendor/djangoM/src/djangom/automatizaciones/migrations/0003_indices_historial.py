from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_automatizaciones", "0002_fase_b"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="ejecucionderegla",
            index=models.Index(fields=["-creada", "-id"], name="dm_autom_historial"),
        ),
        migrations.AddIndex(
            model_name="ejecucionderegla",
            index=models.Index(fields=["estado", "-creada", "-id"], name="dm_autom_estado_creada"),
        ),
    ]
