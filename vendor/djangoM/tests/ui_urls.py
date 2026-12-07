"""Rutas para probar los JS de djangom/ui en Chromium (tests/test_ui_js.py usa ROOT_URLCONF = "tests.ui_urls").

La página de prueba no usa plantillas ni la app djangom.ui: sirve sus JS tal cual desde el paquete; la prueba la maneja
con Playwright. El servidor habla con el JS por las mismas funciones que un CRM: `responder`, `errores_de` y
`respuesta_sin_sesion` de djangom.web.
"""

import time
from pathlib import Path

from django import forms
from django.http import Http404, HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from django.urls import path
from django.utils.html import escape

import djangom
from djangom.web.middleware import respuesta_sin_sesion
from djangom.web.vistas import errores_de, responder

# Los JS de djangom/ui en el orden en que los carga djangom/base.html (tests/test_ui.py comprueba que coincida).
ORDEN_JS = (
    "nucleo.js",
    "formularios.js",
    "dialogos.js",
    "borradores.js",
    "navegacion.js",
    "htmx.js",
    "autocompletar.js",
    "riel.js",
    "seleccion.js",
)
DIR_JS = Path(djangom.__file__).parent / "ui" / "static" / "djangom" / "ui"
ARCHIVOS_JS = [DIR_JS / nombre for nombre in ORDEN_JS]

# Lo que vio el servidor: cuántos POST llegaron a guardar. Lo lee la prueba, que corre en el mismo proceso que el
# servidor en vivo.
ESTADO: dict = {"conteo": 0}


class RegistroForm(forms.Form):
    nombre = forms.CharField(label="Nombre")
    cantidad = forms.IntegerField(label="Cantidad", required=False)


def ui_js(request, nombre):
    if nombre not in ORDEN_JS:
        raise Http404(nombre)
    return HttpResponse((DIR_JS / nombre).read_text(encoding="utf-8"), content_type="text/javascript; charset=utf-8")


def entrar(request, usuario):
    """Simula entrar: anota quién es en una cookie y vuelve a `next` (la página la lee para su data-usuario)."""
    respuesta = redirect(request.GET.get("next") or "/ui/pagina/")
    respuesta.set_cookie("ui_usuario", str(usuario))
    return respuesta


def guardar(request):
    ESTADO["conteo"] += 1
    modo = request.GET.get("modo", "")
    if modo == "sesion":
        return respuesta_sin_sesion(request, login_url=f"/ui/entrar/{request.GET.get('login', '1')}/")
    if modo == "lento":
        time.sleep(0.4)
    form = RegistroForm(request.POST)
    if modo == "errores":
        form.is_valid()
        form.add_error(None, "Ese registro ya cambió.")
        return responder(request, "/ui/pagina/", errores_de(form), ok=False, form=form)
    if not form.is_valid():
        return responder(request, "/ui/pagina/", errores_de(form), ok=False, form=form)
    return responder(request, "/ui/pagina/", f"Registro {form.cleaned_data['nombre']} guardado.")


def pagina(request):
    escenario = request.GET.get("escenario", "errores")
    usuario = request.COOKIES.get("ui_usuario", "")
    modo = {"errores": "errores", "doble": "lento", "confirmar": "lento", "borrador": "sesion"}[escenario]
    accion = f"/ui/guardar/?modo={modo}&login={escape(request.GET.get('login', '1'))}"
    confirmar = (
        ' data-confirmar="¿Guardar el registro?" data-confirmar-boton="Sí, guardar"' if escenario == "confirmar" else ""
    )
    scripts = "\n".join(f'<script src="/ui/js/{nombre}" defer></script>' for nombre in ORDEN_JS)
    html = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>prueba</title>
{scripts}
</head>
<body data-usuario="{escape(usuario)}" data-entrar="/ui/entrar/1/ /ui/entrar/2/">
<main>
<button type="button" id="abrir" data-dm-abrir="dlg">Nuevo registro</button>
<dialog id="dlg" class="dm-dialogo"><h2>Nuevo registro</h2>
<form id="registro" method="post" action="{accion}" data-dm-form="quedar"{confirmar}>
<input type="hidden" name="csrfmiddlewaretoken" value="{get_token(request)}">
<input type="hidden" name="next" value="/ui/pagina/">
<div class="dm-campo"><label for="id_nombre">Nombre</label><input id="id_nombre" name="nombre"></div>
<div class="dm-campo"><label for="id_cantidad">Cantidad</label><input id="id_cantidad" name="cantidad"></div>
<div class="dm-campo"><label for="id_clave">Contraseña</label><input id="id_clave" name="clave" type="password"></div>
<button type="button" data-dm-cerrar>Cancelar</button>
<button type="submit" id="guardar">Guardar</button>
</form>
</dialog>
</main>
</body></html>"""
    return HttpResponse(html)


urlpatterns = [
    path("ui/js/<str:nombre>", ui_js),
    path("ui/entrar/<int:usuario>/", entrar),
    path("ui/pagina/", pagina),
    path("ui/guardar/", guardar),
]
