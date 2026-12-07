from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Max, Sum

from djangom.pagos.destino import dependencia_de_ventas, modelo_venta


def llenar(apps, schema_editor):
    Pago = apps.get_model("djangom_pagos", "Pago")
    AcumuladoVenta = apps.get_model("djangom_pagos", "AcumuladoVenta")
    db = schema_editor.connection.alias
    filas = (
        Pago.objects.using(db).filter(direccion="cobro", venta__isnull=False)
        .order_by().values("venta_id").annotate(c=Sum("monto"), h=Max("fecha"))
    )  # fmt: skip
    AcumuladoVenta.objects.using(db).bulk_create(
        [AcumuladoVenta(venta_id=f["venta_id"], cobrado=f["c"], hasta=f["h"]) for f in filas], batch_size=1000
    )


class Migration(migrations.Migration):
    dependencies = [
        ("djangom_pagos", "0002_indices_saldo_por_fecha"),
        dependencia_de_ventas("0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="AcumuladoVenta",
            fields=[
                (
                    "venta",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        related_name="acumulado_cobros",
                        serialize=False,
                        to=modelo_venta(),
                    ),
                ),
                ("cobrado", models.DecimalField(decimal_places=2, default=Decimal("0"), max_digits=18)),
                ("hasta", models.DateField(verbose_name="fecha del último pago")),
            ],
            options={
                "verbose_name": "acumulado de cobros de una venta",
                "verbose_name_plural": "acumulados de cobros de ventas",
            },
        ),
        migrations.RunPython(llenar, migrations.RunPython.noop),
    ]
