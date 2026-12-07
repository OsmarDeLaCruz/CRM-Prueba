"""Las próximas acciones de uso común. COEBSA las ajusta en Configuración > Embudo."""

from django.db import migrations

OPCIONES = ["Llamar al cliente", "Enviar cotización", "Dar seguimiento a la cotización", "Visitar al cliente",
            "Hacer levantamiento", "Enviar información técnica", "Agendar reunión", "Negociar precio o condiciones",
            "Esperar orden de compra", "Confirmar con el proveedor"]  # fmt: skip


def sembrar(apps, schema_editor):
    ProximaAccion = apps.get_model("comercial", "ProximaAccion")
    for orden, nombre in enumerate(OPCIONES, start=1):
        ProximaAccion.objects.get_or_create(nombre=nombre, defaults={"orden": orden})


class Migration(migrations.Migration):
    dependencies = [("comercial", "0006_cotizacion_oportunidad_y_proximas_acciones")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
