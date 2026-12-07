"""Lleva al CRM las cotizaciones de antes de que nacieran ligadas. Se puede correr las veces que haga falta."""

from django.core.management.base import BaseCommand
from django.db import transaction

from comercial import servicios, servicios_crm
from comercial.models import Cotizacion, EstadoCotizacion, PartidaCotizacion

E = EstadoCotizacion
# Una cotización perdida, rechazada o cancelada no se vuelve pipeline: solo se anota si ya tenía oportunidad.
SIN_OPORTUNIDAD_NUEVA = (E.PERDIDA, E.RECHAZADA, E.CANCELADA)


class Simulacion(Exception):
    pass


class Command(BaseCommand):
    help = "Liga cada cotización vigente con su oportunidad (la crea si falta), gana las aceptadas y completa marcas."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="Cuenta lo que haría, sin guardar.")

    def handle(self, *args, simular=False, **opciones):
        try:
            with transaction.atomic():
                cuentas = self.ligar()
                if simular:
                    raise Simulacion
        except Simulacion:
            self.stdout.write("Solo simulación: no se guardó nada.")
        for nombre, n in cuentas.items():
            self.stdout.write(f"{nombre}: {n}")

    def ligar(self) -> dict:
        cuentas = {"Marcas completadas": 0, "Oportunidades ligadas o creadas": 0, "Ganadas": 0, "Ya estaban": 0,
                   "Omitidas (perdidas, rechazadas o canceladas)": 0}  # fmt: skip
        sin_marca = PartidaCotizacion.objects.filter(marca="").select_related("partida__producto__ficha__marca")
        for extension in sin_marca:
            if marca := servicios.marca_de_partida(extension.partida):
                extension.marca = marca
                extension.save(update_fields=["marca"])
                cuentas["Marcas completadas"] += 1
        vigentes = Cotizacion.objects.exclude(estado=E.REEMPLAZADA).select_related("venta", "razon_social", "oportunidad")
        for cot in vigentes.order_by("pk"):
            actual = servicios_crm.oportunidad_de(cot)
            if cot.estado == E.ACEPTADA:
                if actual is not None and actual.etapa.ganada and cot.oportunidad_id == actual.pk:
                    cuentas["Ya estaban"] += 1
                    continue
                fecha = cot.convertida_en.date() if cot.convertida_en else cot.venta.fecha
                ganada = servicios_crm.al_aceptar(cot, None, fecha=fecha)
                if ganada is not None and ganada.etapa.ganada:
                    cuentas["Ganadas"] += 1
            elif actual is not None:
                if cot.oportunidad_id == actual.pk:
                    cuentas["Ya estaban"] += 1
                    continue
                servicios_crm.anotar(cot, actual)
                cuentas["Oportunidades ligadas o creadas"] += 1
            elif cot.estado in SIN_OPORTUNIDAD_NUEVA:
                cuentas["Omitidas (perdidas, rechazadas o canceladas)"] += 1
            elif servicios_crm.crear_de(cot, None) is not None:
                cuentas["Oportunidades ligadas o creadas"] += 1
        return cuentas
