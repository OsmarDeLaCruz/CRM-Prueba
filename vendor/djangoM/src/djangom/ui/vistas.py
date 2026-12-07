"""Vistas de djangom.ui: por ahora, fijar o soltar el menú (`djangom_ui:fijar_riel`)."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST

from djangom.web.vistas import es_htmx, quiere_json, volver

from .preferencias import RIEL_FIJO, fijar_preferencia


@login_required
@require_POST
def fijar_riel(request):
    """`fija=1` deja el menú abierto con rótulos desde 1200 px; `fija=0` vuelve al riel colapsado. Es preferencia de la
    persona (ui.preferencias), no una acción del catálogo: no toca datos del negocio. riel.js ya cambió la página y
    espera {"fijo": bool}; htmx recibe 204; sin JS vuelve a `next` (solo si es local)."""
    fijo = request.POST.get("fija") == "1"  # sin `fija` no se fija, igual que riel.js
    fijar_preferencia(request, RIEL_FIJO, fijo)
    if quiere_json(request):
        return JsonResponse({"fijo": fijo})
    if es_htmx(request):
        return HttpResponse(status=204)
    return volver(request, "/")
