"""Resumen diario por correo: las actividades pendientes vencidas, de hoy y de mañana de cada responsable.

Viene del comando de cimejal (regla 9 de su especificación). Lo recibe cada usuario activo, con correo y que pueda ver
el módulo «actividades», que tenga algo vencido, para hoy o para mañana. Texto plano y HTML simple, sin marca.

Idempotente: a lo más un resumen por usuario por día (RecordatorioEnviado, restricción única). El aviso se aparta en
una transacción corta (estado «apartado») y el correo sale fuera de ella: mandar dentro retenía el candado de escritura
todo lo que tardara SMTP (hasta EMAIL_TIMEOUT) y el CRM no podía guardar nada (hatch-crm ab1cc09). Si el correo sale,
la marca pasa a «enviado»; si falla, se suelta y la siguiente corrida lo reintenta (las dos cosas, solo si la marca
sigue como se apartó: misma fila, «apartado» y misma `enviado_en`); si dos corridas coinciden, la
segunda choca con la restricción y no lo vuelve a mandar. Si el proceso muere entre apartar y mandar, la marca queda
«apartado»; pasado DJANGOM["ACTIVIDADES_APARTADO_VENCE_MIN"] (30 minutos; `enviado_en` guarda cuándo se apartó) se
toma por huérfana y la siguiente corrida la vuelve a apartar con un UPDATE condicionado a su estado y su fecha: de dos
corridas, solo una cambia la fila y manda (auditoría 2026-11-08). El plazo debe pasar de sobra EMAIL_TIMEOUT.
El día es el de la zona horaria de Django (TIME_ZONE), no el del servidor.

    python manage.py enviar_recordatorios                  # el de hoy
    python manage.py enviar_recordatorios --dry-run        # qué enviaría, sin enviar ni marcar (-v 2: el texto)
    python manage.py enviar_recordatorios --fecha 2026-10-05

Se programa una vez al día (cron o tarea programada del despliegue, p. ej. 07:30 hora local). Usa el backend de
correo de Django (EMAIL_BACKEND, DEFAULT_FROM_EMAIL) y DJANGOM["ACTIVIDADES_URL_BASE"] para los enlaces. Si algún
envío falla, termina con error para que el programador de tareas lo marque; correrlo otra vez no duplica.
"""

from collections import defaultdict
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from djangom.conf import ajuste
from djangom.fechas import DIAS_SEMANA, MESES, fecha_corta

from ...apps import MODULO
from ...models import Actividad, Estado, EstadoRecordatorio, RecordatorioEnviado, orden
from ...servicios import cuando, nombre_de

AVISO = "resumen_diario"


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _url(nombre: str, *args) -> str:
    try:
        ruta = reverse(nombre, args=args)
    except NoReverseMatch:  # el proyecto no incluyó las urls de actividades
        return ""
    return f"{str(ajuste('ACTIVIDADES_URL_BASE', '')).rstrip('/')}{ruta}"


def _puede_ver(usuario) -> bool:
    from djangom.permisos import puede, registro

    return MODULO not in registro.modulos or puede(usuario, f"{MODULO}.ver")


class Command(BaseCommand):
    help = "Envía a cada responsable el resumen de sus actividades vencidas, de hoy y de mañana. Una vez por día."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Muestra qué se enviaría, sin enviar ni marcar.")
        parser.add_argument("--fecha", help="Día a resumir (AAAA-MM-DD). Por defecto, hoy en la zona del proyecto.")

    def handle(self, *args, **opciones):
        hoy = self._fecha(opciones.get("fecha"))
        simulacion = opciones["dry_run"]
        detalle = opciones["verbosity"] >= 2
        manana = hoy + timedelta(days=1)

        # Primero las actividades y luego el permiso, solo de quien tiene algo: _puede_ver cuesta una consulta por
        # usuario y antes se pagaba por cada usuario activo (banco de carga 2026-10-31).
        candidatos = get_user_model()._default_manager.filter(is_active=True).exclude(email="")
        por_usuario: dict[int, list[Actividad]] = defaultdict(list)
        actividades = Actividad.objects.filter(
            estado=Estado.PENDIENTE, vence__lte=manana, responsable__in=candidatos.values("pk")
        ).order_by(*orden())
        for actividad in actividades:
            por_usuario[actividad.responsable_id].append(actividad)
        usuarios = [u for u in candidatos.filter(pk__in=list(por_usuario)).order_by("pk") if _puede_ver(u)]
        vence = timezone.now() - timedelta(minutes=ajuste("ACTIVIDADES_APARTADO_VENCE_MIN", 30))
        huerfana = {"estado": EstadoRecordatorio.APARTADO, "enviado_en__lt": vence}
        ya_enviados = set(
            RecordatorioEnviado.objects.filter(fecha=hoy, aviso=AVISO)
            .exclude(**huerfana)
            .values_list("usuario_id", flat=True)
        )

        enviados = omitidos = errores = 0
        for usuario in usuarios:
            pendientes = por_usuario.get(usuario.pk)
            if not pendientes:
                continue
            if usuario.pk in ya_enviados:
                omitidos += 1
                self.stdout.write(f"  {usuario.email}: ya recibió el resumen del {fecha_corta(hoy)}.")
                continue
            correo = self._correo(usuario, pendientes, hoy)
            if simulacion:
                self.stdout.write(f"  {usuario.email}: {correo.subject}")
                if detalle:
                    self.stdout.write(correo.body)
                continue
            try:
                with transaction.atomic():
                    marca = RecordatorioEnviado.objects.create(
                        usuario=usuario, fecha=hoy, aviso=AVISO, correo=usuario.email,
                        num_actividades=len(pendientes), estado=EstadoRecordatorio.APARTADO,
                    )  # fmt: skip
            except IntegrityError:
                marca = self._reapartar(usuario, hoy, huerfana, len(pendientes))
                if marca is None:
                    omitidos += 1  # otra corrida simultánea ya lo apartó, o ya salió
                    continue
            # Soltar o cerrar solo la marca tal como se apartó: si SMTP tardó más que el plazo, otra corrida la
            # reapartó (cambió `enviado_en`) y borrarla por instancia provocaba un tercer envío (auditoría 2026-11-08).
            mia = RecordatorioEnviado.objects.filter(
                pk=marca.pk, estado=EstadoRecordatorio.APARTADO, enviado_en=marca.enviado_en
            )
            try:
                correo.send(fail_silently=False)
            except Exception as exc:  # SMTP caído, credenciales, destinatario rechazado…
                mia.delete()
                errores += 1
                self.stderr.write(f"  {usuario.email}: no se pudo enviar ({exc}).")
                continue
            mia.update(estado=EstadoRecordatorio.ENVIADO, enviado_en=timezone.now())
            enviados += 1
            self.stdout.write(f"  {usuario.email}: enviado ({_plural(len(pendientes), 'actividad', 'actividades')}).")

        if simulacion:
            self.stdout.write(self.style.WARNING("Simulación: no se envió ni se marcó nada."))
            return
        resumen = (
            f"Recordatorios del {fecha_corta(hoy)}: {enviados} enviados, {omitidos} ya enviados antes, "
            f"{errores} con error."
        )
        if errores:
            raise CommandError(resumen)
        self.stdout.write(self.style.SUCCESS(resumen))

    def _reapartar(self, usuario, hoy: date, huerfana: dict, num: int) -> RecordatorioEnviado | None:
        """Toma una marca «apartado» huérfana. El UPDATE lleva el estado y la fecha vieja en su filtro: si dos corridas
        la ven a la vez, la segunda ya no la encuentra (cambió `enviado_en`) y no manda."""
        ahora = timezone.now()
        filtro = {"usuario": usuario, "fecha": hoy, "aviso": AVISO, **huerfana}
        cambiadas = RecordatorioEnviado.objects.filter(**filtro).update(
            enviado_en=ahora, correo=usuario.email, num_actividades=num
        )
        if not cambiadas:
            return None
        return RecordatorioEnviado.objects.get(usuario=usuario, fecha=hoy, aviso=AVISO)

    def _fecha(self, valor: str | None) -> date:
        if not valor:
            return timezone.localdate()
        try:
            return date.fromisoformat(valor)
        except ValueError:
            raise CommandError("--fecha debe tener el formato AAAA-MM-DD.") from None

    def _correo(self, usuario, pendientes: list[Actividad], hoy: date) -> EmailMultiAlternatives:
        manana = hoy + timedelta(days=1)

        def fila(a: Actividad) -> dict:
            return {
                "titulo": a.titulo,
                "tipo": a.get_tipo_display(),
                "cuando": cuando(a, hoy),
                "objeto": a.objeto_texto,
                "url": _url("djangom_actividades:detalle", a.pk),
            }

        vencidas = [fila(a) for a in pendientes if a.vence < hoy]
        de_hoy = [fila(a) for a in pendientes if a.vence == hoy]
        de_manana = [fila(a) for a in pendientes if a.vence == manana]
        grupos = [
            g
            for g in (
                {"titulo": "Vencidas", "filas": vencidas, "clave": "vencidas"},
                {"titulo": "Para hoy", "filas": de_hoy, "clave": "hoy"},
                {"titulo": f"Para mañana, {DIAS_SEMANA[manana.weekday()]}", "filas": de_manana, "clave": "manana"},
            )
            if g["filas"]
        ]
        partes = [
            texto
            for n, texto in (
                (len(vencidas), _plural(len(vencidas), "vencida", "vencidas")),
                (len(de_hoy), f"{len(de_hoy)} para hoy"),
                (len(de_manana), f"{len(de_manana)} para mañana"),
            )
            if n
        ]
        asunto = f"Tus actividades del {hoy.day} de {MESES[hoy.month - 1]}: {', '.join(partes)}"
        nombre = nombre_de(usuario)
        contexto = {
            "asunto": asunto,
            "nombre": nombre.split()[0] if nombre else "",
            "fecha_larga": f"{DIAS_SEMANA[hoy.weekday()]} {hoy.day} de {MESES[hoy.month - 1]}",
            "grupos": grupos,
            "url_agenda": _url("djangom_actividades:agenda"),
        }
        correo = EmailMultiAlternatives(
            subject=asunto,
            body=render_to_string("djangom/actividades/correo/resumen.txt", contexto),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[usuario.email],
        )
        correo.attach_alternative(render_to_string("djangom/actividades/correo/resumen.html", contexto), "text/html")
        return correo
