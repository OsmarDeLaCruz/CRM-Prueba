"""URLconf de tests/test_web_contrasena_navegador.py: la página de cambio de contraseña con el marco de djangom.ui y un
fetch al cargar (lo que en coebsa era la campanita), más la vista protegida que pide."""

from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse, JsonResponse
from django.template import engines
from django.urls import path

PAGINA = """{% extends "djangom/base.html" %}
{% block encabezado %}Cambiar mi contraseña{% endblock %}
{% block contenido %}<form method="post"><input name="nueva" id="nueva" type="password"></form>{% endblock %}
{% block final %}<script>
document.addEventListener("DOMContentLoaded", () => {
  window.djangomUi.enviarJSON("/avisos/", { metodo: "GET" })
    .catch((error) => { document.body.dataset.avisos = error.message; });
});
</script>{% endblock %}"""


@login_not_required
def entrar(request):
    return HttpResponse("login")


def salir(request):
    return HttpResponse("salir")


def cambiar_contrasena(request):
    return HttpResponse(engines["django"].from_string(PAGINA).render({}, request))


def avisos(request):
    return JsonResponse({"ok": True, "avisos": []})


urlpatterns = [
    path("entrar/", entrar, name="login"),
    path("salir/", salir, name="logout"),
    path("cuenta/contrasena/", cambiar_contrasena, name="cambiar_contrasena"),
    path("avisos/", avisos, name="avisos"),
]
