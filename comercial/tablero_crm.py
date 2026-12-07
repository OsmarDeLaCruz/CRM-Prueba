"""El tablero del CRM sobre djangom.tablero: una columna por etapa activa, con los filtros del listado.

Hereda TableroEmbudo (columnas de la base, perder pide el motivo) pero responde al módulo «crm» de COEBSA y no al
«embudo» de djangoM, y mueve con djangom.embudo.servicios directamente (la acción «embudo.mover» pide embudo.editar,
que Ventas no tiene). La consulta es la del listado: empresa activa, alcance de Ventas y los mismos filtros.
"""

from django.db.models import Q
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone
from djangom.embudo import servicios as embudo
from djangom.embudo.models import TipoEtapa
from djangom.embudo.tablero import TableroEmbudo, con_siguiente_actividad
from djangom.fechas import inicio_de_mes
from djangom.tablero import MovimientoNegado

from . import crm


class TableroCrm(TableroEmbudo):
    titulo = "CRM"
    filtros = None
    plantilla_tarjeta = "comercial/crm/_tarjeta.html"
    permiso_ver = "crm.ver"
    permiso_mover = "crm.editar"
    alcance = False  # crm.base ya aplica el alcance de Ventas y la empresa activa

    def consulta(self, request):
        qs = crm.base(request)
        if request.method == "GET":
            params = request.GET.copy() if isinstance(request.GET, QueryDict) else dict(request.GET)
            estado = params.get("estado") or ""
            params["estado"] = estado or "todas"
            qs = crm.filtrar(qs, crm.FiltrosCrm(params, usuario=request.user), crm.periodo_cierre(params))
            if not estado:
                hoy = timezone.localdate()
                qs = qs.filter(
                    Q(etapa__tipo=TipoEtapa.ABIERTA) | Q(fecha_cierre__gte=inicio_de_mes(hoy), fecha_cierre__lte=hoy)
                )
        return con_siguiente_actividad(qs)

    def filtros_de(self, request):
        return None

    def mover(self, objeto, destino, usuario, datos=None):
        etapa = next((e for e in self.etapas if str(e.pk) == destino), None)
        if etapa is None:
            raise MovimientoNegado("Esa etapa ya no está activa. Recarga la página.")
        if etapa.perdida:
            embudo.mover(objeto, etapa, usuario, motivo=datos["motivo"], nota=datos["nota"])
            return f"«{objeto}» quedó como perdida."
        embudo.mover(objeto, etapa, usuario)
        return f"«{objeto}» se ganó." if etapa.ganada else None

    def url_mas(self, request, columna):
        return f"{reverse('comercial:crm')}?etapa={columna.valor}&estado=todas"

    def contexto(self, request):
        return {"hoy": timezone.localdate()}
