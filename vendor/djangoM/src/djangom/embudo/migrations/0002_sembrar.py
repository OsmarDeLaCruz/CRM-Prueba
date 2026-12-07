"""Etapas y motivos de pérdida de arranque, con textos neutros. Solo si la tabla está vacía: un proyecto que ya
configuró las suyas (o que vuelve a correr las migraciones) no recibe repetidas ni le cambian las que tiene
(gardenia `sembrar_catalogos`, que usaba get_or_create por nombre)."""

from django.db import migrations

ETAPAS = [
    # (nombre, orden, probabilidad, tipo, tono)
    ("Nueva", 10, 10, "abierta", "neutro"),
    ("Calificada", 20, 25, "abierta", "activo"),
    ("Propuesta enviada", 30, 50, "abierta", "activo"),
    ("Negociación", 40, 75, "abierta", "aviso"),
    ("Ganada", 90, 100, "ganada", "bien"),
    ("Perdida", 100, 0, "perdida", "error"),
]
MOTIVOS = ["Precio", "Eligió otra opción", "Sin presupuesto", "Sin respuesta", "No era el momento", "Otro"]


def sembrar(apps, schema_editor):
    Etapa = apps.get_model("djangom_embudo", "Etapa")
    MotivoPerdida = apps.get_model("djangom_embudo", "MotivoPerdida")
    usando = schema_editor.connection.alias
    if not Etapa.objects.using(usando).exists():
        Etapa.objects.using(usando).bulk_create(
            Etapa(nombre=n, orden=o, probabilidad=p, tipo=t, tono=c) for n, o, p, t, c in ETAPAS
        )
    if not MotivoPerdida.objects.using(usando).exists():
        MotivoPerdida.objects.using(usando).bulk_create(
            MotivoPerdida(nombre=n, orden=i * 10) for i, n in enumerate(MOTIVOS, start=1)
        )


class Migration(migrations.Migration):
    dependencies = [("djangom_embudo", "0001_initial")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
