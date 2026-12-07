"""Automatizaciones a escala 1: 20 reglas (8 por evento, 4 programadas, 3 por fecha relativa, 5 por webhook entrante),
~200 mil eventos en el outbox repartidos en un año y ~100 mil ejecuciones históricas con sus pasos.

Deja la base como la tendría un CRM al día: la marca de avance del outbox en el último evento y las ejecuciones de
fecha de la ventana ya hechas (si no, el primer tick dispararía una por cada contacto). Los eventos no traen
`Ejecucion` de acción (200 mil filas más en una bitácora que nadie lee aquí) ni hay Avisos de las ejecuciones.

Para que las reglas por fecha tengan qué ver, reparte `creado` de los contactos en 3 años: el bulk_create de contactos
los deja todos con la fecha de la siembra.
"""

from datetime import timedelta
from fnmatch import fnmatchcase

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom import acciones
from djangom.acciones.models import CuentaDeServicio, Evento
from djangom.automatizaciones import webhooks
from djangom.automatizaciones.models import Avance, EjecucionDeRegla, Estado, PasoEjecutado, Regla, TipoDisparador
from djangom.conf import ajuste
from djangom.contactos.models import Contacto

from .base import Contexto

DEPENDE = ("contactos",)

EVENTOS = {
    "contactos.creado": 10, "contactos.actualizado": 18, "contactos.archivado": 2, "ventas.creada": 12,
    "ventas.editada": 10, "ventas.enviada": 8, "ventas.aceptada": 4, "ventas.cancelada": 2,
    "pagos.cobro_registrado": 8, "pagos.pago_registrado": 4, "actividades.creada": 10, "actividades.completada": 8,
    "embudo.movida": 6, "embudo.ganada": 2, "embudo.perdida": 1, "inventario.entrada_registrada": 3,
    "inventario.salida_registrada": 3, "compras.creada": 3, "compras.recibida": 2, "catalogo.precio_cambiado": 3,
}  # fmt: skip
PATRONES = [
    "contactos.creado", "contactos.*", "ventas.enviada", "ventas.*", "pagos.*", "embudo.ganada", "actividades.completada",
    "*.cancelada",
]  # fmt: skip
CRONES = ["*/5 * * * *", "0 8 * * 1-5", "* * * * *", "30 * * * *"]
DIAS_FECHA = [0, 2, 14]
MODELO_FECHA = "djangom_contactos.contacto"
WEBHOOKS = 5
LOTE = 5000


def _cuenta_de_servicio():
    existente = CuentaDeServicio.objects.select_related("usuario").filter(usuario__username="servicio-carga").first()
    return existente.usuario if existente else acciones.crear_cuenta_de_servicio("carga", "jefe")


def _reglas(ctx: Contexto, cuenta) -> tuple[list[Regla], list[dict]]:
    avisar = [u.pk for u in ctx.jefes[:2]]
    desde = ctx.hoy - timedelta(days=365)

    def notificar(titulo):
        return [{"tipo": "notificar", "usuarios": avisar, "titulo": titulo, "texto": "{{evento.nombre}}"}]

    reglas = []

    def nueva(nombre, tipo, config, pasos, **campos):
        reglas.append(Regla(nombre=nombre, activa=True, activa_desde=desde, disparador_tipo=tipo,
                            disparador_config=config, pasos=pasos, cuenta=cuenta, creada_por=ctx.jefes[0],
                            creada=desde, modificada=desde, **campos))  # fmt: skip

    for i, patron in enumerate(PATRONES):
        config = {"evento": patron}
        if i == 1:
            config["filtro"] = {"todas": [{"campo": "evento.nombre", "op": "contiene", "valor": "actualizado"}]}
        pasos = notificar(f"Evento {patron}")
        if i == 2:
            pasos = [
                {"tipo": "condicion", "todas": [{"campo": "evento.object_id", "op": "existe", "valor": True}]},
                *pasos,
            ]
        nueva(f"Evento {i + 1}: {patron}", TipoDisparador.EVENTO, config, pasos)
    for i, cron in enumerate(CRONES):
        nueva(f"Programada {i + 1}: {cron}", TipoDisparador.PROGRAMADO, {"cron": cron},
              [{"tipo": "notificar", "usuarios": avisar, "titulo": "Resumen", "texto": "{{disparo.fecha}}"}],
              programado_hasta=ctx.hoy)  # fmt: skip
    for i, dias in enumerate(DIAS_FECHA):
        nueva(f"Fecha {i + 1}: contacto creado + {dias} días", TipoDisparador.FECHA,
              {"modelo": MODELO_FECHA, "campo": "creado", "dias": dias},
              [{"tipo": "notificar", "usuarios": avisar, "titulo": "Seguimiento", "texto": "{{objeto.texto}}"}])  # fmt: skip
    entrantes = []
    for i in range(WEBHOOKS):
        token, secreto = f"carga-{i}-{ctx.azar.getrandbits(96):024x}", webhooks.nuevo_secreto()
        entrantes.append({"token": token, "secreto": secreto})
        nueva(f"Webhook {i + 1}", TipoDisparador.WEBHOOK, {},
              [{"tipo": "notificar", "usuarios": avisar, "titulo": "Webhook", "texto": "{{webhook.id}}"}],
              webhook_token_hash=webhooks.hash_token(token), webhook_secreto=secreto)  # fmt: skip
    return Regla.objects.bulk_create(reglas), entrantes


def _repartir_creado(ctx: Contexto) -> list:
    contactos = list(Contacto.objects.only("pk", "creado"))
    for c in contactos:
        c.creado = ctx.fecha()
    Contacto.objects.bulk_update(contactos, ["creado"], batch_size=2000)
    return contactos


def _eventos(ctx: Contexto, contactos: list) -> list[tuple]:
    a = ctx.azar
    nombres, pesos = list(EVENTOS), list(EVENTOS.values())
    tipo = ContentType.objects.get_for_model(Contacto)
    total = ctx.n(200_000)
    # Del más viejo al más nuevo, como los ids del outbox; el último, con minutos de margen del repaso del tick.
    segundos = sorted(a.randint(300, 365 * 86400) for _ in range(total))[::-1]
    filas = []
    for s in segundos:
        nombre = a.choices(nombres, pesos)[0]
        pk = a.choice(contactos).pk
        filas.append(Evento(nombre=nombre, content_type=tipo, object_id=str(pk), fecha=ctx.hoy - timedelta(seconds=s),
                            datos={"accion": f"{nombre.split('.')[0]}.crear", "salida": {"id": pk, "texto": f"Registro {pk}"}}))  # fmt: skip
    Evento.objects.bulk_create(filas, batch_size=LOTE)
    return list(Evento.objects.order_by("pk").values_list("pk", "nombre", "fecha"))


def _ejecucion(ctx: Contexto, regla: Regla, clave: str, creada, evento=None, contaminada=False) -> EjecucionDeRegla:
    a = ctx.azar
    sorteo = a.random()
    estado = Estado.HECHA if sorteo < 0.92 else Estado.FALLIDA if sorteo < 0.97 else Estado.CANCELADA
    inicio = creada + timedelta(milliseconds=a.randint(5, 900))
    pasos = [{"tipo": "notificar", "salida": {"avisos": 2}}] if estado == Estado.HECHA else []
    return EjecucionDeRegla(
        regla=regla, version_regla=1, clave_disparo=clave, evento_id=evento, estado=estado, contaminada=contaminada,
        paso_actual=len(pasos), variables={"evento": {"id": evento}, "pasos": pasos}, intentos=1,
        error="" if estado == Estado.HECHA else "Paso 1 (notificar): el rol no está registrado."[: a.randint(20, 55)],
        creada=creada, iniciada=inicio, terminada=inicio + timedelta(milliseconds=a.randint(20, 400)),
    )  # fmt: skip


def _historia(ctx: Contexto, reglas: list[Regla], eventos: list[tuple], contactos: list) -> int:
    a = ctx.azar
    total = ctx.n(100_000)
    por_tipo = {t: [r for r in reglas if r.disparador_tipo == t] for t in TipoDisparador.values}
    historia: list[EjecucionDeRegla] = []

    # Por evento (70 %): eventos que cada patrón recoge, repartidos entre las reglas.
    reglas_evento = por_tipo[TipoDisparador.EVENTO]
    cuota = int(total * 0.70) // len(reglas_evento)
    for regla in reglas_evento:
        patron = regla.disparador_config["evento"]
        elegibles = [e for e in eventos if fnmatchcase(e[1], patron)]
        for pk, _, fecha in a.sample(elegibles, min(cuota, len(elegibles))):
            historia.append(_ejecucion(ctx, regla, f"evento:{pk}", fecha, evento=pk))

    # Programadas (15 %): un minuto distinto del cron por ejecución.
    reglas_cron = por_tipo[TipoDisparador.PROGRAMADO]
    for regla in reglas_cron:
        minutos = {
            ctx.hoy.replace(second=0, microsecond=0) - timedelta(minutes=a.randint(10, 365 * 1440))
            for _ in range(int(total * 0.15) // len(reglas_cron))
        }
        for m in sorted(minutos):
            historia.append(_ejecucion(ctx, regla, f"cron:{m:%Y-%m-%dT%H:%MZ}", m))

    # Por fecha (5 %): los contactos de la ventana de cada regla, que el tick ya procesó, y más hacia atrás.
    hoy = timezone.localdate()
    ventana = int(ajuste("AUTOMATIZACIONES_FECHA_VENTANA_DIAS", 7))
    reglas_fecha = por_tipo[TipoDisparador.FECHA]
    for regla in reglas_fecha:
        dias = regla.disparador_config["dias"]
        pendientes = int(total * 0.05) // len(reglas_fecha)
        for c in sorted(contactos, key=lambda c: c.creado, reverse=True):
            fecha = timezone.localtime(c.creado).date()
            en_ventana = hoy - timedelta(days=ventana + dias) <= fecha <= hoy - timedelta(days=dias)
            if en_ventana or pendientes > 0:
                pendientes -= 0 if en_ventana else 1
                historia.append(
                    _ejecucion(ctx, regla, f"fecha:{c.pk}:{fecha.isoformat()}", c.creado + timedelta(days=dias))
                )

    # Webhooks entrantes (10 %): contaminadas, con el id que mandó el otro sistema.
    reglas_web = por_tipo[TipoDisparador.WEBHOOK]
    for regla in reglas_web:
        for i in range(int(total * 0.10) // len(reglas_web)):
            creada = ctx.fecha(365)
            historia.append(_ejecucion(ctx, regla, f"webhook:hist-{regla.pk}-{i}", creada, contaminada=True))

    EjecucionDeRegla.objects.bulk_create(historia, batch_size=LOTE)
    ids = list(EjecucionDeRegla.objects.filter(estado=Estado.HECHA).values_list("pk", flat=True))
    pasos = [
        PasoEjecutado(ejecucion_id=pk, orden=0, tipo="notificar", fecha=ctx.hoy,
                      entrada={"tipo": "notificar", "titulo": "Evento", "usuarios": [1, 2]}, salida={"avisos": 2})
        for pk in ids
    ]  # fmt: skip
    PasoEjecutado.objects.bulk_create(pasos, batch_size=LOTE)
    return len(historia)


def sembrar(ctx: Contexto) -> dict:
    cuenta = _cuenta_de_servicio()
    contactos = _repartir_creado(ctx)
    reglas, entrantes = _reglas(ctx, cuenta)
    eventos = _eventos(ctx, contactos)
    Avance.objects.update_or_create(lector="eventos", defaults={"ultimo_evento": eventos[-1][0], "fecha": ctx.hoy})
    _historia(ctx, reglas, eventos, contactos)
    # Meses con historia, para que el escenario pida periodos que sí tienen filas.
    meses = sorted({f"{e[2]:%Y-%m}" for e in eventos[:: max(1, len(eventos) // 400)]})
    return {
        "reglas": [r.pk for r in reglas],
        "ejecuciones": list(EjecucionDeRegla.objects.order_by("?").values_list("pk", flat=True)[:1000]),
        "webhooks": entrantes,
        "meses": meses[-6:],
        "estados": [e for e in Estado.values if e in ("hecha", "fallida", "cancelada")],
    }
