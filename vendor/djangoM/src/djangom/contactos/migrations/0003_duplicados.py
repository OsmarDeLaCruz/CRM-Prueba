# Duplicados sin recalcular por fila: nombres ya normalizados con su índice trigrama, y correo sin mayúsculas.

import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models

import djangom.texto.busqueda
from djangom.texto import IndiceTrigrama


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_contactos", "0002_busqueda"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="contacto",
            name="busqueda_nombres",
            field=djangom.texto.busqueda.CampoBusqueda(
                db_persist=True,
                expression=djangom.texto.busqueda.SinAcentos(
                    django.db.models.functions.text.Concat(
                        "nombre",
                        models.Value(" "),
                        "nombre_comercial",
                        models.Value(" "),
                        "razon_social",
                        output_field=models.CharField(),
                    )
                ),
                output_field=models.TextField(),
            ),
        ),
        migrations.AddIndex(
            model_name="contacto",
            index=models.Index(django.db.models.functions.text.Lower("correo"), name="dm_contacto_correo_min"),
        ),
        migrations.AddIndex(
            model_name="personadecontacto",
            index=models.Index(fields=["telefono"], name="dm_persona_telefono"),
        ),
        migrations.AddIndex(
            model_name="personadecontacto",
            index=models.Index(django.db.models.functions.text.Lower("correo"), name="dm_persona_correo_min"),
        ),
        IndiceTrigrama("contacto", "busqueda_nombres"),
    ]
