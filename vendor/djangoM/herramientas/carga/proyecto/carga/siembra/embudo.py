"""Embudo: 10 mil oportunidades a escala 1 sobre las seis etapas de arranque, con el camino de etapas de cada una en la
bitácora (como lo deja djangom.embudo.servicios: alta con la etapa de entrada y un registro `estado="etapa"` por paso)."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType

from djangom.auditoria.models import Registro
from djangom.contactos.models import Contacto
from djangom.embudo.models import Etapa, MotivoPerdida, Oportunidad, TipoEtapa, origenes

from .base import Contexto

DEPENDE = ("contactos",)

PRODUCTOS = (
    "Equipo para planta", "Contrato anual de servicio", "Línea de empaque", "Refacciones", "Licencias", "Mantenimiento",
    "Proyecto de ampliación", "Suministro mensual", "Capacitación", "Instalación", "Renovación de flota", "Auditoría",
)  # fmt: skip
MONEDAS = ["MXN"] * 9 + ["USD"]


def _etapas() -> tuple[list[Etapa], Etapa, Etapa]:
    """Las seis de arranque (la migración 0002 las deja); si faltan, se crean."""
    if not Etapa.objects.exists():
        Etapa.objects.bulk_create(
            [
                Etapa(nombre="Nueva", orden=10, probabilidad=10),
                Etapa(nombre="Calificada", orden=20, probabilidad=25),
                Etapa(nombre="Propuesta enviada", orden=30, probabilidad=50),
                Etapa(nombre="Negociación", orden=40, probabilidad=75),
                Etapa(nombre="Ganada", orden=90, probabilidad=100, tipo=TipoEtapa.GANADA, tono="bien"),
                Etapa(nombre="Perdida", orden=100, probabilidad=0, tipo=TipoEtapa.PERDIDA, tono="error"),
            ]
        )
    etapas = list(Etapa.objects.filter(activa=True))
    abiertas = [e for e in etapas if e.abierta]
    return abiertas, next(e for e in etapas if e.ganada), next(e for e in etapas if e.perdida)


def _motivos() -> list[MotivoPerdida]:
    if not MotivoPerdida.objects.exists():
        MotivoPerdida.objects.bulk_create(
            [MotivoPerdida(nombre=n, orden=i) for i, n in enumerate(["Precio", "Sin presupuesto", "Sin respuesta"])]
        )
    return list(MotivoPerdida.objects.filter(activo=True))


def _camino(a, n_abiertas: int, pasos: int, final: int, cerrada: bool) -> list[int]:
    """Índices de etapa del alta al estado actual: `pasos` registros (alta incluida). Una cerrada termina en
    `n_abiertas` (la ganada) o `n_abiertas + 1` (la perdida)."""
    camino = [0]
    for _ in range(pasos - 2):
        camino.append(a.choice([i for i in range(n_abiertas) if i != camino[-1]]))
    if not cerrada and camino[-1] == final:
        camino[-1] = a.choice([i for i in range(n_abiertas) if i not in (final, camino[-2])])
    camino.append(final)
    return camino


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    abiertas, ganada, perdida = _etapas()
    motivos = _motivos()
    todas = [*abiertas, ganada, perdida]
    claves_origen = [v for v, _ in origenes()]
    contactos = list(Contacto.objects.filter(activo=True).values_list("pk", "nombre"))
    hoy = ctx.hoy
    oportunidades, caminos = [], []
    for _ in range(ctx.n(10_000)):
        # 20 % abiertas, 30 % ganadas, 50 % perdidas: tres años de seguimiento ya cerrado.
        suerte = a.random()
        cerrada = suerte >= 0.2
        final = len(abiertas) + (0 if suerte < 0.5 else 1) if cerrada else a.randrange(len(abiertas))
        etapa = todas[final]
        pasos = a.randint(3, 5)
        creado = ctx.fecha(400 if not cerrada else 3 * 365)
        camino = _camino(a, len(abiertas), pasos, final, cerrada)
        fechas = [creado]
        for _ in camino[1:]:
            fechas.append(min(fechas[-1] + timedelta(days=a.randint(1, 25), minutes=a.randint(0, 1440)), hoy))
        pk_contacto, nombre = a.choice(contactos)
        o = Oportunidad(
            titulo=f"{a.choice(PRODUCTOS)} · {nombre.split(' S.')[0]}"[:200],
            contacto_id=pk_contacto,
            responsable=a.choice(ctx.vendedores) if a.random() > 0.03 else None,
            etapa=etapa,
            etapa_desde=fechas[-1],
            monto=Decimal(int(a.lognormvariate(11.5, 1.1))) + Decimal(a.randint(0, 99)) / 100,
            moneda=a.choice(MONEDAS),
            probabilidad=a.choice([20, 40, 60, 90]) if not cerrada and a.random() < 0.15 else None,
            origen=a.choice(claves_origen),
            creado=creado,
        )
        if cerrada:
            o.fecha_cierre = fechas[-1].date()
            o.cierre_estimado = o.fecha_cierre + timedelta(days=a.randint(-15, 15))
            if etapa.perdida:
                o.motivo_perdida = a.choice(motivos)
                o.nota_perdida = "Se fue con otro proveedor" if a.random() < 0.3 else ""
        else:
            o.cierre_estimado = hoy.date() + timedelta(days=a.randint(-60, 150))
        oportunidades.append(o)
        caminos.append((camino, fechas))
    oportunidades = Oportunidad.objects.bulk_create(oportunidades, batch_size=2000)

    tipo = ContentType.objects.get_for_model(Oportunidad)
    registros = []
    for o, (camino, fechas) in zip(oportunidades, caminos, strict=True):
        previa = None
        for paso, (indice, fecha) in enumerate(zip(camino, fechas, strict=True)):
            e = todas[indice]
            cambios = {"etapa": [previa, {"pk": e.pk, "texto": e.nombre}]}
            if paso == 0:
                cambios |= {"titulo": [None, o.titulo], "contacto": [None, {"pk": o.contacto_id, "texto": ""}],
                            "monto": [None, str(o.monto)]}  # fmt: skip
            if paso == len(camino) - 1 and o.fecha_cierre:
                cambios["fecha_cierre"] = [None, o.fecha_cierre.isoformat()]
                if o.motivo_perdida_id:
                    cambios["motivo_perdida"] = [None, {"pk": o.motivo_perdida_id, "texto": ""}]
            registros.append(
                Registro(
                    content_type=tipo, object_id=str(o.pk), objeto_texto=o.titulo[:200],
                    evento="creado" if paso == 0 else "estado", fecha=fecha,
                    usuario=o.responsable or a.choice(ctx.usuarios), cambios=cambios,
                    estado_campo="etapa", estado_valor=str(e.pk), via="web",
                )
            )  # fmt: skip
            previa = {"pk": e.pk, "texto": e.nombre}
    Registro.objects.bulk_create(registros, batch_size=5000)

    pks_abiertas = [o.pk for o in oportunidades if o.etapa.abierta]
    cerradas = [o.pk for o in oportunidades if not o.etapa.abierta]
    meses = sorted({(hoy - timedelta(days=30 * k)).strftime("%Y-%m") for k in range(0, 24)})
    return {
        "abiertas": a.sample(pks_abiertas, min(1500, len(pks_abiertas))),
        "cerradas": a.sample(cerradas, min(500, len(cerradas))),
        "etapas": [e.pk for e in abiertas],
        "ganada": ganada.pk,
        "perdida": perdida.pk,
        "motivos": [m.pk for m in motivos],
        "origenes": claves_origen,
        "vendedores": [u.pk for u in ctx.vendedores[:200]],
        "contactos": [pk for pk, _ in a.sample(contactos, min(1000, len(contactos)))],
        "palabras": ["equipo", "contrato", "perez", "industrial", "refacciones", "logistica", "mantenimiento", "ana"],
        "meses": meses,
    }
