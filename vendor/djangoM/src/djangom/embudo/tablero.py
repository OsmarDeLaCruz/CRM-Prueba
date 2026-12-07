"""El tablero kanban del embudo sobre djangom.tablero: una columna por etapa activa, el filtro por responsable arriba
y mover con servicios.mover.

Las columnas salen de la base (las etapas se configuran): `columnas_para(request)` las arma en cada petición, así
`Tablero.rutas()` no toca la tabla al cargar las URL (antes de que exista, en un `migrate` nuevo).
Las cerradas solo salen las del mes en curso (mes de calendario, no una ventana): las de antes están en la lista.
Soltar en una etapa perdida abre el diálogo del motivo (`PerderForm`), como el «No interesado» de cimejal; sin
motivo no se mueve y cancelar devuelve la tarjeta.
"""

from django import forms
from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, OuterRef, Q, Subquery
from django.db.models.functions import Cast
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, permisos
from djangom.conf import ajuste
from djangom.fechas import inicio_de_mes
from djangom.tablero import Columna, MovimientoNegado, Tablero

from . import consultas
from .formularios import PerderForm
from .models import Etapa, Oportunidad, TipoEtapa

VACIAS = {
    TipoEtapa.ABIERTA: "Ninguna oportunidad en esta etapa.",
    TipoEtapa.GANADA: "Ninguna ganada este mes.",
    TipoEtapa.PERDIDA: "Ninguna perdida este mes.",
}


def con_siguiente_actividad(qs):
    """Anota `siguiente_titulo` y `siguiente_vence`: la primera actividad pendiente de cada oportunidad (si
    djangom.actividades está instalado). Una subconsulta por columna, no una consulta por tarjeta."""
    if not apps.is_installed("djangom.actividades"):
        return qs
    from djangom.actividades.models import Actividad, Estado

    pendientes = Actividad.objects.filter(
        content_type=ContentType.objects.get_for_model(Oportunidad),
        object_id=Cast(OuterRef("pk"), output_field=CharField()),
        estado=Estado.PENDIENTE,
    ).order_by("vence", "hora", "pk")
    return qs.annotate(
        siguiente_titulo=Subquery(pendientes.values("titulo")[:1]),
        siguiente_vence=Subquery(pendientes.values("vence")[:1]),
    )


def responsable_pedido(request):
    """«yo», «sin», la pk de un usuario o "" (todos), de ?responsable=."""
    return consultas.responsable_pedido(request.GET)


def filtrar_responsable(qs, request, valor):
    return consultas.por_responsable(qs, request.user, valor)


def responsables_visibles(request):
    """Quienes son responsables de alguna oportunidad que el usuario ve (no toda la tabla de usuarios)."""
    from django.contrib.auth import get_user_model

    ids = permisos.visibles(request.user, Oportunidad).exclude(responsable=None).values("responsable")
    return get_user_model().objects.filter(pk__in=ids).order_by("first_name", "last_name", "username")


class FiltrosTablero(forms.Form):
    """El filtro por responsable del tablero. Lo aplica `responsable_pedido`, el mismo de la lista y los indicadores."""

    responsable = forms.ChoiceField(label="Responsable", required=False)

    def __init__(self, *args, request, **kwargs):
        super().__init__(*args, **kwargs)
        usuarios = [(str(u.pk), u.get_full_name() or u.get_username()) for u in responsables_visibles(request)]
        self.fields["responsable"].choices = [("", "Todos"), ("yo", "Las mías"), ("sin", "Sin responsable"), *usuarios]


class TableroEmbudo(Tablero):
    titulo = "Embudo"
    queryset = Oportunidad.objects.select_related("contacto", "etapa", "responsable")
    campo = "etapa"
    filtros = FiltrosTablero
    plantilla = "djangom/embudo/kanban.html"
    plantilla_tarjeta = "djangom/embudo/_tarjeta.html"
    orden = ("cierre_estimado", "-monto", "pk")
    permiso_ver = "embudo.ver"
    permiso_mover = "embudo.editar"
    accion = None  # mover ya pasa por embudo.mover; el tablero no suma otra acción
    pista = "Arrastra una tarjeta a otra etapa o usa «Mover a…». Pasarla a una etapa de pérdida pide el motivo."

    def __init__(self):
        self.limite = ajuste("EMBUDO_TABLERO_LIMITE", 20)
        self.etapas: list[Etapa] = []
        super().__init__()

    def columnas_para(self, request):
        self.etapas = list(Etapa.objects.filter(activa=True).order_by("orden", "pk"))
        return [
            Columna(
                str(e.pk), e.nombre, e.tono, vacia=VACIAS.get(e.tipo, VACIAS[TipoEtapa.ABIERTA]),
                pide=PerderForm if e.perdida else None,
            )
            for e in self.etapas
        ] or [Columna("0", "Sin etapas", vacia="Configura las etapas del embudo.")]  # fmt: skip

    def consulta(self, request):
        hoy = timezone.localdate()
        qs = (
            super()
            .consulta(request)
            .filter(Q(etapa__tipo=TipoEtapa.ABIERTA) | Q(fecha_cierre__gte=inicio_de_mes(hoy), fecha_cierre__lte=hoy))
        )
        return con_siguiente_actividad(qs)

    def filtros_de(self, request):
        return FiltrosTablero(request.GET, request=request)

    def filtrar(self, qs, datos, request):
        return filtrar_responsable(qs, request, responsable_pedido(request))

    def mover(self, objeto, destino, usuario, datos=None):
        etapa = next((e for e in self.etapas if str(e.pk) == destino), None)
        if etapa is None:
            raise MovimientoNegado("Esa etapa ya no está activa. Recarga la página.")
        entrada = {"id": objeto.pk, "etapa": etapa.pk}
        if etapa.perdida:
            entrada |= {"motivo": datos["motivo"].pk, "nota": datos["nota"]}
        try:
            acciones.ejecutar("embudo.mover", usuario, entrada)
        except acciones.ErrorDeAccion as error:
            raise MovimientoNegado(error.mensaje) from error
        if etapa.perdida:
            return f"«{objeto}» quedó como perdida."
        return f"«{objeto}» se ganó." if etapa.ganada else None

    def url_mas(self, request, columna):
        return f"{reverse('djangom_embudo:lista')}?etapa={columna.valor}"

    def contexto(self, request):
        return {
            "hoy": timezone.localdate(),
            "ahora": timezone.now(),
            "responsable": responsable_pedido(request),
            "puede_editar": permisos.puede(request.user, "embudo.editar"),
            "seccion": "tablero",
        }
