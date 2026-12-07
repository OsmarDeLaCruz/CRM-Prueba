"""Reporte semanal de horas al cliente (hatch-crm `crm/reporte_horas.py`, fedda0c y 97e1cfc).

Cubre una semana de lunes a domingo en la zona del proyecto (DJANGOM["PROYECTOS_ZONA"], por defecto TIME_ZONE): las
horas facturables por día y persona, el total por persona y el saldo al domingo. Solo horas: `proyectos` no lleva
tarifas ni cobros. El correo sale por el backend de Django (EMAIL_BACKEND, DEFAULT_FROM_EMAIL), igual que el resumen
diario de `actividades`.

`reporte_semanal` aparta la fila `EnvioReporte` (única por proyecto y semana) en una transacción corta, manda fuera de
ella y la marca enviada; si el envío falla la suelta y la excepción sube, para que la siguiente corrida lo reintente.

Límites conocidos (se dejan así a propósito):

- Entrega «al menos una vez», no «exactamente una». Si el correo sale y se cae el UPDATE a «enviado» (o el proceso
  muere entre los dos), el apartado queda huérfano y la corrida que llegue pasado PROYECTOS_REPORTE_APARTADO_VENCE_MIN
  (30 min) lo manda otra vez. Igual si SMTP acepta el mensaje y luego lanza: se suelta el apartado y se reintenta.
- Lo que se manda es la foto de la semana al enviarlo: horas registradas o corregidas después del envío no generan otro
  correo; la fila de esa semana ya está «enviado».
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from djangom.conf import ajuste
from djangom.fechas import DIAS_SEMANA, MESES

from . import consultas
from .models import EnvioReporte, EstadoEnvio, Proyecto

CERO = Decimal("0")


class Resultado:
    ENVIADO = "enviado"
    YA_ENVIADO = "ya_enviado"
    SIN_HORAS = "sin_horas"
    SIN_CORREO = "sin_correo"


MOTIVOS = {
    Resultado.YA_ENVIADO: "ya se mandó esa semana",
    Resultado.SIN_HORAS: "sin horas facturables en la semana",
    Resultado.SIN_CORREO: "ni el proyecto ni el contacto tienen correo",
}


def zona():
    nombre = ajuste("PROYECTOS_ZONA", None)
    return ZoneInfo(nombre) if nombre else timezone.get_default_timezone()


def semana_anterior(ahora: datetime | None = None) -> date:
    """Lunes de la semana anterior a la de `ahora`, contada en la zona del proyecto y no en la del servidor."""
    hoy = timezone.localdate(ahora or timezone.now(), zona())
    return hoy - timedelta(days=hoy.weekday() + 7)


def rango_semana(lunes: date) -> str:
    domingo = lunes + timedelta(days=6)
    fin = f"{domingo.day} de {MESES[domingo.month - 1]} de {domingo.year}"
    if lunes.month == domingo.month:
        return f"del {lunes.day} al {fin}"
    inicio = f"{lunes.day} de {MESES[lunes.month - 1]}" + (f" de {lunes.year}" if lunes.year != domingo.year else "")
    return f"del {inicio} al {fin}"


@dataclass(frozen=True)
class Datos:
    proyecto: Proyecto
    lunes: date
    dias: list[dict]
    personas: list[dict]
    horas: Decimal

    def contexto(self) -> dict:
        domingo = self.lunes + timedelta(days=6)
        return {
            "proyecto": self.proyecto.nombre,
            "cliente": str(self.proyecto.contacto),
            "semana": rango_semana(self.lunes),
            "dias": self.dias,
            "personas": self.personas,
            "horas_semana": self.horas,
            "saldo": consultas.saldo_de(self.proyecto, al=domingo),
            "firma": ajuste("PROYECTOS_REPORTE_FIRMA", ""),
        }


def datos_reporte(proyecto: Proyecto, lunes: date) -> Datos:
    """Horas facturables y no anuladas de la semana: son las que cuentan contra lo contratado."""
    domingo = lunes + timedelta(days=6)
    registros = (
        proyecto.horas.filter(facturable=True, anulado=False, fecha__range=(lunes, domingo))
        .select_related("usuario")
        .order_by("fecha", "pk")
    )
    dias: dict[date, dict[int, dict]] = {}
    personas: dict[int, dict] = {}
    for r in registros:
        nombre = consultas.nombre_de(r.usuario)
        fila = dias.setdefault(r.fecha, {}).setdefault(
            r.usuario_id, {"persona": nombre, "actividades": [], "horas": CERO}
        )
        if r.descripcion and r.descripcion not in fila["actividades"]:
            fila["actividades"].append(r.descripcion)
        fila["horas"] += r.horas
        personas.setdefault(r.usuario_id, {"persona": nombre, "horas": CERO})["horas"] += r.horas
    lista = [
        {
            "etiqueta": f"{DIAS_SEMANA[dia.weekday()].capitalize()} {dia.day} de {MESES[dia.month - 1]}",
            "filas": [{**f, "actividades": " · ".join(f["actividades"])} for f in filas.values()],
            "horas": sum((f["horas"] for f in filas.values()), CERO),
        }
        for dia, filas in sorted(dias.items())
    ]
    por_persona = sorted(personas.values(), key=lambda p: (-p["horas"], p["persona"]))
    return Datos(proyecto, lunes, lista, por_persona, sum((p["horas"] for p in por_persona), CERO))


def correo_reporte(proyecto: Proyecto, lunes: date, datos: Datos | None = None) -> EmailMultiAlternatives:
    contexto = (datos or datos_reporte(proyecto, lunes)).contexto()
    correo = EmailMultiAlternatives(
        subject=f"{proyecto.nombre}: reporte de la semana {contexto['semana']}",
        body=render_to_string("djangom/proyectos/correo/reporte_semanal.txt", contexto),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[proyecto.destinatario_reporte],
    )
    correo.attach_alternative(render_to_string("djangom/proyectos/correo/reporte_semanal.html", contexto), "text/html")
    return correo


def _huerfano() -> dict:
    vence = timezone.now() - timedelta(minutes=ajuste("PROYECTOS_REPORTE_APARTADO_VENCE_MIN", 30))
    return {"estado": EstadoEnvio.APARTADO, "apartado__lt": vence}


def _apartar(proyecto: Proyecto, lunes: date, datos: Datos) -> EnvioReporte | None:
    """La fila del envío, o None si ya salió o la tiene otra corrida. Una «apartado» huérfana se toma con un UPDATE
    condicionado a su estado y su fecha: de dos corridas que la ven a la vez, solo una la cambia y manda."""
    valores = {"correo": proyecto.destinatario_reporte, "horas": datos.horas, "apartado": timezone.now()}
    try:
        with transaction.atomic():
            return EnvioReporte.objects.create(proyecto=proyecto, semana=lunes, estado=EstadoEnvio.APARTADO, **valores)
    except IntegrityError:
        if not EnvioReporte.objects.filter(proyecto=proyecto, semana=lunes, **_huerfano()).update(**valores):
            return None
        return EnvioReporte.objects.get(proyecto=proyecto, semana=lunes)


def reporte_semanal(proyecto: Proyecto, lunes: date | None = None) -> str:
    """Manda el reporte de la semana que empieza en `lunes` (por defecto, la anterior), si no salió ya. Una semana sin
    horas facturables no se manda. Devuelve un `Resultado`; si el correo falla, suelta el apartado y relanza."""
    lunes = lunes or semana_anterior()
    if lunes.weekday() != 0:
        raise ValueError(f"La semana del reporte empieza en lunes; {lunes:%d/%m/%Y} no lo es.")
    if not proyecto.destinatario_reporte:
        return Resultado.SIN_CORREO
    datos = datos_reporte(proyecto, lunes)
    if not datos.dias:
        return Resultado.SIN_HORAS
    if EnvioReporte.objects.filter(proyecto=proyecto, semana=lunes).exclude(**_huerfano()).exists():
        return Resultado.YA_ENVIADO
    correo = correo_reporte(proyecto, lunes, datos)
    marca = _apartar(proyecto, lunes, datos)
    if marca is None:
        return Resultado.YA_ENVIADO
    # Cerrar o soltar solo la fila tal como se apartó: si SMTP tardó más que el plazo, otra corrida pudo reapartarla.
    mia = EnvioReporte.objects.filter(pk=marca.pk, estado=EstadoEnvio.APARTADO, apartado=marca.apartado)
    try:
        correo.send(fail_silently=False)
    except Exception:
        mia.delete()
        raise
    mia.update(estado=EstadoEnvio.ENVIADO, enviado=timezone.now())
    return Resultado.ENVIADO


def por_mandar():
    """Los proyectos con el reporte activo."""
    return Proyecto.objects.filter(reporte_semanal=True).select_related("contacto").order_by("pk")
