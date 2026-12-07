"""Actividades: 50 mil tareas y recordatorios a escala 1 sobre contactos (75 %) y oportunidades (25 %), ~30 % abiertas
(vencidas, de hoy y próximas) y seguimientos encadenados con `anterior`, con la bitácora que dejan crear y cerrar."""

from datetime import datetime, time, timedelta

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.actividades.models import Actividad, Estado
from djangom.auditoria.models import Registro
from djangom.contactos.models import Contacto
from djangom.embudo.models import Oportunidad

from .base import Contexto

DEPENDE = ("contactos", "embudo")

TITULOS = {
    "llamada": ("Llamar para dar seguimiento", "Llamar para confirmar la cotización", "Llamar para agendar visita"),
    "correo": ("Enviar propuesta por correo", "Enviar contrato", "Mandar ficha técnica"),
    "reunion": ("Reunión de arranque", "Reunión de revisión de precios", "Presentar la propuesta"),
    "visita": ("Visita a planta", "Visita de levantamiento", "Entrega en sitio"),
    "tarea": ("Preparar cotización", "Revisar el expediente", "Pedir documentos al cliente"),
    "otro": ("Dar seguimiento", "Revisar pendientes del cliente"),
}
TIPOS = list(TITULOS)
LARGO_CADENA = (1, 2, 3, 4)
PESO_CADENA = (50, 25, 15, 10)


def _vence_abierta(a, hoy):
    """Vencidas 35 %, de hoy 8 %, próximas 57 % (en los próximos 90 días)."""
    r = a.random()
    if r < 0.35:
        return hoy - timedelta(days=a.randint(1, 120))
    if r < 0.43:
        return hoy
    return hoy + timedelta(days=a.randint(1, 90))


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    hoy = timezone.localdate(ctx.hoy)
    contactos = list(Contacto.objects.filter(activo=True).values_list("pk", "nombre"))
    oportunidades = list(Oportunidad.objects.values_list("pk", "titulo"))
    tipo_contacto = ContentType.objects.get_for_model(Contacto)
    tipo_oportunidad = ContentType.objects.get_for_model(Oportunidad)
    total = ctx.n(50_000)

    cadenas, creadas = [], 0
    while creadas < total:
        largo = min(a.choices(LARGO_CADENA, PESO_CADENA)[0], total - creadas)
        en_contacto = a.random() < 0.75 or not oportunidades
        pk, texto = a.choice(contactos if en_contacto else oportunidades)
        relacion = (tipo_contacto if en_contacto else tipo_oportunidad, str(pk), texto[:200])
        abierta = a.random() < 0.57
        vence = _vence_abierta(a, hoy) if abierta else hoy - timedelta(days=a.randint(1, 3 * 365))
        fechas = [vence]
        for _ in range(largo - 1):
            fechas.insert(0, fechas[0] - timedelta(days=a.randint(1, 30)))
        cadenas.append((relacion, a.choice(ctx.usuarios), a.choice(TIPOS), fechas, abierta))
        creadas += largo

    # Por niveles: el eslabón k apunta con `anterior` al k-1, que ya tiene pk.
    todas, previas = [], {}
    for nivel in range(max(len(c[3]) for c in cadenas)):
        lote, quien = [], []
        for i, (relacion, responsable, tipo, fechas, abierta) in enumerate(cadenas):
            if nivel >= len(fechas):
                continue
            vence = fechas[nivel]
            es_ultima = nivel == len(fechas) - 1
            pendiente = es_ultima and abierta
            cerrada = None
            if not pendiente:
                cerrada = min(
                    timezone.make_aware(datetime.combine(vence + timedelta(days=a.randint(0, 2)), time(a.randint(8, 19)))),
                    ctx.hoy,
                )  # fmt: skip
            lote.append(
                Actividad(
                    tipo=tipo,
                    titulo=a.choice(TITULOS[tipo]),
                    notas="" if a.random() < 0.7 else "Pidió que le llamen por la tarde.",
                    vence=vence,
                    hora=time(a.randint(8, 18), a.choice((0, 30))) if a.random() < 0.4 else None,
                    responsable=responsable,
                    estado=Estado.PENDIENTE if pendiente else (Estado.CANCELADA if a.random() < 0.1 else Estado.HECHA),
                    resultado="" if pendiente else ("Confirmó" if a.random() < 0.6 else ""),
                    cerrada_en=cerrada,
                    cerrada_por=None if pendiente else responsable,
                    content_type=relacion[0],
                    object_id=relacion[1],
                    objeto_texto=relacion[2],
                    anterior=previas.get(i),
                    creada_por=responsable,
                    creada_en=min(timezone.make_aware(datetime.combine(vence, time(9))) - timedelta(days=a.randint(0, 20)), ctx.hoy),
                )
            )  # fmt: skip
            quien.append(i)
        lote = Actividad.objects.bulk_create(lote, batch_size=5000)
        previas = dict(zip(quien, lote, strict=True))
        todas.extend(lote)

    tipo_act = ContentType.objects.get_for_model(Actividad)
    registros = []
    for x in todas:
        registros.append(
            Registro(content_type=tipo_act, object_id=str(x.pk), objeto_texto=x.titulo, evento="creado", fecha=x.creada_en,
                     usuario=x.creada_por, cambios={"titulo": [None, x.titulo], "vence": [None, x.vence.isoformat()]},
                     via="web")
        )  # fmt: skip
        if x.cerrada_en:
            registros.append(
                Registro(content_type=tipo_act, object_id=str(x.pk), objeto_texto=x.titulo, evento="estado",
                         fecha=x.cerrada_en, usuario=x.cerrada_por, cambios={"estado": ["pendiente", x.estado]},
                         estado_campo="estado", estado_valor=x.estado, via="web")
            )  # fmt: skip
    Registro.objects.bulk_create(registros, batch_size=5000)

    mias: dict[str, dict] = {}
    for x in todas:
        usuario = mias.setdefault(x.responsable.username, {"pendientes": [], "cerradas": []})
        lista = usuario["pendientes" if x.estado == Estado.PENDIENTE else "cerradas"]
        if len(lista) < 8:
            lista.append(x.pk)
    con_actividad = [c for c in {x.object_id for x in todas if x.content_type_id == tipo_contacto.pk}]
    return {
        "mias": mias,
        "contactos": [int(p) for p in a.sample(con_actividad, min(1500, len(con_actividad)))],
        "usuarios": [u.pk for u in ctx.usuarios[:100]],
        "meses": sorted({(ctx.hoy - timedelta(days=30 * k)).strftime("%Y-%m") for k in range(0, 24)}),
        "tipos": TIPOS,
    }
