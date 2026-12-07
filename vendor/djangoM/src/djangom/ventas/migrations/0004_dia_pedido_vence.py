import django.db.models.functions.datetime
from django.db import migrations, models

import djangom.documentos.expresiones


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_ventas", "0003_indice_totales"),
    ]

    operations = [
        migrations.AddField(
            model_name="venta",
            name="dia_pedido",
            field=models.GeneratedField(
                db_persist=True,
                expression=django.db.models.functions.datetime.TruncDate("aceptada_el"),
                output_field=models.DateField(),
                verbose_name="día del pedido",
            ),
        ),
        migrations.AddField(
            model_name="venta",
            name="vence",
            field=models.GeneratedField(
                db_persist=True,
                expression=djangom.documentos.expresiones.MasDias(
                    django.db.models.functions.datetime.TruncDate("aceptada_el"), models.F("dias_credito")
                ),
                output_field=models.DateField(),
                verbose_name="vence",
            ),
        ),
        migrations.AddIndex(
            model_name="venta",
            index=models.Index(
                condition=models.Q(("aceptada_el__isnull", False)),
                fields=["moneda", "vence"],
                name="dm_venta_cobranza",
            ),
        ),
    ]
