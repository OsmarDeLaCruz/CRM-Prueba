import django.db.models.deletion
from django.db import migrations, models


def llenar(apps, schema_editor):
    """Un teléfono principal por cada `Contacto.telefono` que ya había, tal como estaba guardado."""
    Contacto = apps.get_model("djangom_contactos", "Contacto")
    Telefono = apps.get_model("djangom_contactos", "TelefonoDeContacto")
    alias = schema_editor.connection.alias
    filas = Contacto.objects.using(alias).exclude(telefono="").values_list("pk", "telefono").iterator(chunk_size=2000)
    lote = []
    for pk, telefono in filas:
        lote.append(Telefono(contacto_id=pk, numero=telefono, principal=True))
        if len(lote) == 2000:
            Telefono.objects.using(alias).bulk_create(lote)
            lote = []
    Telefono.objects.using(alias).bulk_create(lote)


class Migration(migrations.Migration):
    dependencies = [("djangom_contactos", "0005_busqueda_nombre_y_fiscal")]

    operations = [
        migrations.CreateModel(
            name="TelefonoDeContacto",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("numero", models.CharField(max_length=20, verbose_name="número")),
                ("etiqueta", models.CharField(blank=True, help_text="Celular, oficina, conmutador…", max_length=40)),
                ("whatsapp", models.BooleanField(default=True, verbose_name="tiene WhatsApp")),
                ("principal", models.BooleanField(default=False)),
                (
                    "contacto",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="telefonos",
                        to="djangom_contactos.contacto",
                    ),
                ),
            ],
            options={
                "verbose_name": "teléfono",
                "verbose_name_plural": "teléfonos",
                "ordering": ["-principal", "pk"],
                "indexes": [models.Index(fields=["numero"], name="dm_telefono_numero")],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("principal", True)), fields=("contacto",), name="dm_telefono_principal_unico",
                        violation_error_message="Ya hay un teléfono principal.",
                    ),
                    models.UniqueConstraint(
                        fields=("contacto", "numero"), name="dm_telefono_numero_unico",
                        violation_error_message="El contacto ya tiene ese teléfono.",
                    ),
                ],
            },
        ),
        migrations.RunPython(llenar, migrations.RunPython.noop),
    ]
