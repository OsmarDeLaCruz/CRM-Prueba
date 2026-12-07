from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_auditoria", "0002_registro_token_id_registro_via"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="registro",
            index=models.Index(
                fields=["content_type", "estado_campo", "object_id", "fecha", "id"],
                include=["estado_valor"],
                name="dm_auditoria_pasos",
            ),
        ),
    ]
