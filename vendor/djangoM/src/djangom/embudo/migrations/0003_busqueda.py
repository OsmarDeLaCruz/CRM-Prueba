# Texto de búsqueda ya normalizado (djangom.texto.CampoBusqueda) con su índice trigrama en Postgres.

import django.db.models.functions.text
from django.db import migrations, models

import djangom.texto.busqueda
from djangom.texto import IndiceTrigrama


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_embudo", "0002_sembrar"),
    ]

    operations = [
        migrations.AddField(
            model_name="oportunidad",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "titulo", models.Value(" "), "notas", output_field=models.CharField()
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        IndiceTrigrama("oportunidad", "busqueda"),
    ]
