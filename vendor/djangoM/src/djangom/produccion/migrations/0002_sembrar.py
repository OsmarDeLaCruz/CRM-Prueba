"""Etapas de arranque. Solo si la tabla está vacía: un proyecto que ya configuró las suyas no recibe repetidas."""

from django.db import migrations

ETAPAS = [("Por iniciar", 10, "neutro"), ("En proceso", 20, "activo"), ("Por revisar", 30, "aviso")]


def sembrar(apps, schema_editor):
    Etapa = apps.get_model("djangom_produccion", "Etapa")
    usando = schema_editor.connection.alias
    if not Etapa.objects.using(usando).exists():
        Etapa.objects.using(usando).bulk_create(Etapa(nombre=n, orden=o, tono=t) for n, o, t in ETAPAS)


class Migration(migrations.Migration):
    dependencies = [("djangom_produccion", "0001_initial")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
