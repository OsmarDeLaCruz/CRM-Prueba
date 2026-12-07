# Escrita a mano: makemigrations pide settings.OAUTH2_PROVIDER_APPLICATION_MODEL, que DOT no exige definir.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from oauth2_provider.settings import oauth2_settings


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("oauth2_provider", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Concesion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("cliente", models.CharField(blank=True, max_length=300)),
                ("recurso", models.CharField(max_length=500)),
                ("alcance", models.JSONField()),
                ("codigo", models.CharField(blank=True, db_index=True, max_length=64)),
                ("familia", models.UUIDField(blank=True, null=True, unique=True)),
                ("creada", models.DateTimeField(auto_now_add=True)),
                ("ultimo_uso", models.DateTimeField(blank=True, null=True)),
                ("revocada_en", models.DateTimeField(blank=True, null=True)),
                (
                    "aplicacion",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to=oauth2_settings.APPLICATION_MODEL,
                    ),
                ),
                (
                    "revocada_por",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "usuario",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="concesiones_mcp",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "concesión MCP",
                "verbose_name_plural": "concesiones MCP",
                "ordering": ["-creada", "-pk"],
            },
        ),
    ]
