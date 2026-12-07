"""Pone la marca real de COEBSA e IFB a las razones sociales que ya existen. Idempotente y conservador.

Cada campo solo cambia si está vacío o trae exactamente el valor provisional que sembró la demo anterior: lo capturado
en Configuración no se pisa. CDM Pumps no se toca: sigue sin datos reales.
"""

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction

from nucleo.models import RazonSocial

from .sembrar_demo import COLORES, LOGOS, RAZONES, logo_provisional, logo_real, sigla_provisional

COLOR_PROVISIONAL = {"COE": "#14505F", "IFB": "#1D4ED8"}
DIRECCION_PROVISIONAL = {"COE": "Calle 6-A No. 1580, Ferrocarril, 44440 Guadalajara, Jal."}
DATOS = {datos["prefijo_folios"]: datos for datos in RAZONES}


def _es_provisional(razon: RazonSocial) -> bool:
    """¿Su logo es byte a byte el PNG que generó la siembra? Si el archivo no se puede leer, no se asume que lo sea."""
    try:
        with razon.logo.open("rb") as archivo:
            return archivo.read() == logo_provisional(sigla_provisional(razon))
    except OSError:
        return False


def _aplicar(razon: RazonSocial) -> list[str]:
    prefijo = razon.prefijo_folios
    cambios = []

    if not razon.logo or _es_provisional(razon):
        razon.logo.save(f"{prefijo.lower()}.png", ContentFile(logo_real(prefijo)), save=False)
        cambios.append("logo")

    if razon.color_primario.upper() in ("", COLOR_PROVISIONAL[prefijo].upper()):
        razon.color_primario = COLORES[prefijo]
        cambios.append("color_primario")

    for campo in ("direccion", "telefono", "sitio"):
        real = DATOS[prefijo].get(campo)
        provisional = DIRECCION_PROVISIONAL.get(prefijo) if campo == "direccion" else None
        if real and getattr(razon, campo) in ("", provisional):
            setattr(razon, campo, real)
            cambios.append(campo)

    if cambios:
        razon.save(update_fields=[*cambios, "actualizado"])
    return cambios


class Command(BaseCommand):
    help = "Pone logo, color y contacto reales de COEBSA e IFB donde sigan vacíos o provisionales (idempotente)."

    def handle(self, *args, **opciones):
        with transaction.atomic():
            for razon in RazonSocial.objects.filter(prefijo_folios__in=LOGOS).select_for_update():
                cambios = _aplicar(razon)
                detalle = ", ".join(cambios) if cambios else "sin cambios; lo que tiene se respeta"
                self.stdout.write(f"{razon}: {detalle}.")
