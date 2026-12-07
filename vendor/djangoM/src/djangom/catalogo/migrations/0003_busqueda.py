# Texto de búsqueda ya normalizado (djangom.texto.CampoBusqueda) con su índice trigrama en Postgres.

import django.db.models.functions.text
from django.db import migrations, models

import djangom.texto.busqueda
from djangom.texto import IndiceTrigrama


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_catalogo", "0002_producto_codigo_orden"),
    ]

    operations = [
        migrations.AddField(
            model_name="producto",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "codigo", models.Value(" "), "nombre", output_field=models.CharField()
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        IndiceTrigrama("producto", "busqueda"),
    ]
