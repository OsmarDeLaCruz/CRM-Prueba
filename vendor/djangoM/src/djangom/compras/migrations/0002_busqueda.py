# Texto de búsqueda ya normalizado (djangom.texto.CampoBusqueda) con su índice trigrama en Postgres.

import django.db.models.functions.text
from django.db import migrations, models

import djangom.texto.busqueda
from djangom.texto import IndiceTrigrama


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_compras", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="facturaproveedor",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "serie", models.Value(" "), "folio", models.Value(" "), "uuid", output_field=models.CharField()
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        migrations.AddField(
            model_name="ordencompra",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True, expression=djangom.texto.busqueda.SinAcentos("folio"), output_field=models.TextField()
            ),
        ),
        IndiceTrigrama("facturaproveedor", "busqueda"),
        IndiceTrigrama("ordencompra", "busqueda"),
    ]
