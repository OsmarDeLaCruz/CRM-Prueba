"""La búsqueda de la paleta: JSON para fetch, solo con sesión."""

from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from djangom.web.middleware import respuesta_sin_sesion

from . import _registro

# Una consulta más larga no es una búsqueda: se corta antes de llegar a las fuentes.
MAX_CONSULTA = 100


@never_cache
@require_GET
def buscar(request):
    """`GET ?q=` → `{"q": …, "grupos": [{"clave", "titulo", "icono", "resultados": [{"titulo", "url", "detalle",
    "icono"}]}]}`. Sin sesión, 401 JSON (fetch no debe seguir un 302 al login y tomarlo por una respuesta vacía)."""
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request)
    q = " ".join(request.GET.get("q", "").replace("\x00", "").split())[:MAX_CONSULTA]
    grupos = _registro.buscar(request, q) if len(q) >= _registro.minimo() else []
    return JsonResponse({"q": q, "grupos": grupos})
