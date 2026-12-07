"""Tarea 23 del 30 de noviembre: el folio de las órdenes de compra lleva el año en dos dígitos (COE-OC-26-0001).

Solo las series de órdenes de compra de cada empresa (`orden_compra-<prefijo>`). El contador sigue donde iba: lo que ya se
emitió no cambia y la siguiente orden del año continúa la cuenta con el folio nuevo."""

from django.db import migrations


def acortar(apps, schema_editor):
    Serie = apps.get_model("djangom_folios", "Serie")
    for serie in Serie.objects.filter(clave__startswith="orden_compra-"):
        serie.formato = serie.formato.replace("{anio}", "{anio2}")
        serie.save(update_fields=["formato"])


def alargar(apps, schema_editor):
    Serie = apps.get_model("djangom_folios", "Serie")
    for serie in Serie.objects.filter(clave__startswith="orden_compra-"):
        serie.formato = serie.formato.replace("{anio2}", "{anio}")
        serie.save(update_fields=["formato"])


class Migration(migrations.Migration):
    dependencies = [("abasto", "0005_facturas_de_proveedor"), ("djangom_folios", "0001_initial")]

    operations = [migrations.RunPython(acortar, alargar)]
