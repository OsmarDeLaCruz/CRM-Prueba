# Texto de búsqueda ya normalizado (djangom.texto.CampoBusqueda) con su índice trigrama en Postgres.

import django.db.models.functions.text
from django.db import migrations, models

import djangom.texto.busqueda
from djangom.texto import IndiceTrigrama


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_contactos", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="contacto",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "nombre",
                        models.Value(" "),
                        "nombre_comercial",
                        models.Value(" "),
                        "razon_social",
                        models.Value(" "),
                        "rfc",
                        models.Value(" "),
                        "correo",
                        output_field=models.CharField(),
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        migrations.AddField(
            model_name="personadecontacto",
            name="busqueda",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "nombre", models.Value(" "), "correo", output_field=models.CharField()
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        IndiceTrigrama("contacto", "busqueda"),
        IndiceTrigrama("personadecontacto", "busqueda"),
    ]
