"""Estados y políticas de arranque. Solo si la tabla está vacía: un proyecto que ya configuró los suyos no recibe
repetidos ni le cambian los que tiene."""

from django.db import migrations

ESTADOS = [
    # (nombre, orden, grupo, tono)
    ("Abierto", 10, "abierto", "activo"),
    ("En proceso", 20, "proceso", "activo"),
    ("En espera del cliente", 30, "espera", "aviso"),
    ("Resuelto", 40, "resuelto", "bien"),
    ("Cerrado", 50, "cerrado", "neutro"),
]
# (prioridad, horas para responder, horas para resolver): punto de partida; cada CRM fija las suyas.
POLITICAS = [("baja", 24, 120), ("media", 8, 48), ("alta", 4, 24), ("urgente", 1, 8)]


def sembrar(apps, schema_editor):
    Estado = apps.get_model("djangom_servicio", "Estado")
    PoliticaTiempo = apps.get_model("djangom_servicio", "PoliticaTiempo")
    usando = schema_editor.connection.alias
    if not Estado.objects.using(usando).exists():
        Estado.objects.using(usando).bulk_create(Estado(nombre=n, orden=o, grupo=g, tono=t) for n, o, g, t in ESTADOS)
    if not PoliticaTiempo.objects.using(usando).exists():
        PoliticaTiempo.objects.using(usando).bulk_create(
            PoliticaTiempo(prioridad=p, horas_respuesta=r, horas_resolucion=s) for p, r, s in POLITICAS
        )


class Migration(migrations.Migration):
    dependencies = [("djangom_servicio", "0001_initial")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
