"""Rutas de las pruebas de djangom.canal_web: su API, la bandeja (el webhook genérico) y un «sitio ajeno» para el
navegador, con CSP estricta, que además deja a la prueba hacer de agente."""

import base64

from django.core.files.base import ContentFile
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import servicios as servicios_bandeja
from djangom.bandeja.models import Bandeja, Conversacion, Direccion, Mensaje

ESTADO: dict = {"agente": None, "api": ""}
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M/wHwAEBgIApD5fRAAAAABJRU5ErkJggg=="
)
TRAMPA = "<img src=x onerror=\"window.__xss='agente'\"><script>window.__xss='script'</script>"
NOTA = "nota-interna-secreta"


def sitio(request, pk):
    """La página de un sitio ajeno. La CSP solo admite los dos orígenes de la prueba: sin estilos ni guiones en línea. El
    título lleva HTML para probar que tampoco se interpreta la configuración."""
    bandeja = get_object_or_404(Bandeja, pk=pk)
    api_origen = request.GET.get("api", ESTADO["api"])
    propio = f"{request.scheme}://{request.get_host()}"
    origenes = f"{propio} {api_origen}"
    pagina = f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Sitio ajeno</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body><h1>Sitio ajeno</h1>
<script src="{api_origen}/static/djangom/canal_web/widget.js" data-api="{api_origen}/canal-web/{bandeja.clave}/"
 data-titulo="&lt;img src=x onerror=&quot;window.__xss='titulo'&quot;&gt;Atención" data-pide-correo
 data-bienvenida="Hola" data-color="#123456"></script></body></html>"""
    respuesta = HttpResponse(pagina)
    respuesta["Content-Security-Policy"] = (
        f"default-src 'none'; script-src {origenes}; connect-src {origenes}; base-uri 'none'; form-action 'none'"
    )
    return respuesta


@csrf_exempt
def responder(request):
    """Hace de agente en la conversación más reciente: un texto y un archivo con HTML en el nombre, y una nota interna."""
    c = Conversacion.objects.order_by("-pk").first()
    mensaje = servicios_bandeja.responder(ESTADO["agente"], c, TRAMPA)
    adjuntos.subir(mensaje, ContentFile(PNG, name="<img src=x onerror=\"window.__xss='archivo'\">.png"))
    Mensaje.objects.create(bandeja=c.bandeja, conversacion=c, direccion=Direccion.NOTA, cuerpo=NOTA)
    return JsonResponse({"ok": True})


urlpatterns = [
    path("canal-web/", include("djangom.canal_web.urls")),
    path("bandeja/", include("djangom.bandeja.urls")),
    path("sitio/responder/", responder),
    path("sitio/<int:pk>/", sitio),
]
