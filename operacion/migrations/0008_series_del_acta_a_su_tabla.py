"""Pasa las series de cada acta (serie_bomba, serie_motor, serie_reductor y serie_variador, textos que unían varias
piezas con comas) a SerieEquipo, una fila por pieza: la n-ésima serie de cada componente va a la pieza n. La remisión
del acta queda en cada pieza. La siguiente migración quita los cuatro textos."""

from django.db import migrations

CAMPOS = (("serie_bomba", "bomba"), ("serie_motor", "motor"), ("serie_reductor", "reductor"),
          ("serie_variador", "variador"))  # fmt: skip


def _partes(texto: str) -> list[str]:
    return [p.strip()[:80] for p in (texto or "").split(",") if p.strip()]


def a_su_tabla(apps, schema_editor):
    Equipo = apps.get_model("operacion", "Equipo")
    SerieEquipo = apps.get_model("operacion", "SerieEquipo")
    filas = []
    for acta in Equipo.objects.all().iterator():
        por_campo = {destino: _partes(getattr(acta, origen)) for origen, destino in CAMPOS}
        for n in range(max((len(v) for v in por_campo.values()), default=0)):
            datos = {destino: (valores[n] if n < len(valores) else "") for destino, valores in por_campo.items()}
            filas.append(SerieEquipo(acta_id=acta.pk, orden=n + 1, remision_id=acta.remision_id, **datos))
    SerieEquipo.objects.bulk_create(filas, batch_size=500)


def de_regreso(apps, schema_editor):
    Equipo = apps.get_model("operacion", "Equipo")
    SerieEquipo = apps.get_model("operacion", "SerieEquipo")
    for acta in Equipo.objects.all().iterator():
        piezas = list(SerieEquipo.objects.filter(acta_id=acta.pk).order_by("orden", "pk"))
        for origen, destino in CAMPOS:
            setattr(acta, origen, ", ".join(getattr(p, destino) for p in piezas if getattr(p, destino))[:80])
        acta.save(update_fields=[origen for origen, _ in CAMPOS])


class Migration(migrations.Migration):
    dependencies = [("operacion", "0007_serie_equipo")]

    operations = [migrations.RunPython(a_su_tabla, de_regreso)]
