"""Rutas de djangom.meta: `path("meta/", include("djangom.meta.urls"))`. La app de Meta apunta a `meta/webhook/`. Las de
`alta/` responden 404 mientras META_EMBEDDED_SIGNUP esté apagado."""

from django.urls import path

from . import vistas, webhook

app_name = "djangom_meta"

urlpatterns = [
    path("webhook/", webhook.webhook, name="webhook"),
    path("alta/", vistas.pantalla, name="alta"),
    path("alta/recibir/", vistas.recibir, name="alta_recibir"),
    path("alta/<int:pk>/reanudar/", vistas.reanudar, name="alta_reanudar"),
    path("alta/<int:pk>/descartar/", vistas.descartar, name="alta_descartar"),
]
