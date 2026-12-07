"""Rutas de djangom.automatizaciones: las pantallas (fase E) y el webhook entrante. Se montan en el urls.py del proyecto:

    path("automatizaciones/", include("djangom.automatizaciones.urls")),   # POST /automatizaciones/webhook/<token>/

La URL completa del webhook de una regla es esa ruta con el token que se mostró al crearla o al rotarlo
(`automatizaciones.rotar_webhook`). Sin sesión ni CSRF: la autentican el token y la firma HMAC. El enlace del aviso
a un aprobador (AUTOMATIZACIONES_APROBACION_ENLACE, "/automatizaciones/aprobaciones/{id}/") es la ruta «aprobacion».
"""

from django.urls import path

from . import vistas, vistas_chatbot, vistas_operacion, vistas_reglas

app_name = "djangom_automatizaciones"

urlpatterns = [
    path("", vistas_reglas.lista, name="reglas"),
    path("nueva/", vistas_reglas.nueva, name="nueva"),
    path("<int:pk>/", vistas_reglas.detalle, name="regla"),
    path("<int:pk>/editar/", vistas_reglas.editar, name="editar"),
    path("<int:pk>/activar/", vistas_reglas.activar, name="activar"),
    path("<int:pk>/pausar/", vistas_reglas.pausar, name="pausar"),
    path("<int:pk>/rotar/", vistas_reglas.rotar, name="rotar"),
    path("ejecuciones/<int:pk>/", vistas_operacion.ejecucion, name="ejecucion"),
    path("ejecuciones/<int:pk>/reintentar/", vistas_operacion.reintentar, name="reintentar"),
    path("ejecuciones/<int:pk>/cancelar/", vistas_operacion.cancelar, name="cancelar"),
    path("aprobaciones/", vistas_operacion.aprobaciones, name="aprobaciones"),
    path("aprobaciones/<int:pk>/", vistas_operacion.aprobacion, name="aprobacion"),
    path("aprobaciones/<int:pk>/aprobar/", vistas_operacion.aprobar, name="aprobar"),
    path("aprobaciones/<int:pk>/rechazar/", vistas_operacion.rechazar, name="rechazar"),
    path("avisos/", vistas_operacion.avisos, name="avisos"),
    path("avisos/leidos/", vistas_operacion.marcar_leido, name="marcar_leido"),
    path("consumo-ia/", vistas_operacion.consumo, name="consumo"),
    path("webhook/<str:token>/", vistas.webhook, name="webhook"),
    path("bots/", vistas_chatbot.bots, name="bots"),
    path("bots/nuevo/", vistas_chatbot.bot_nuevo, name="bot_nuevo"),
    path("bots/<int:pk>/", vistas_chatbot.bot_editar, name="bot_editar"),
    path("bots/<int:pk>/conocimiento/", vistas_chatbot.conocimiento, name="conocimiento"),
    path("bots/<int:pk>/consola/", vistas_chatbot.consola, name="consola"),
    path("bots/<int:pk>/consola/enviar/", vistas_chatbot.consola_enviar, name="consola_enviar"),
    path("bots/<int:pk>/consola/<int:conversacion>/", vistas_chatbot.consola_conversacion, name="consola_conversacion"),
    path("conversaciones/", vistas_chatbot.bandeja, name="bandeja"),
    path("conversaciones/<int:pk>/", vistas_chatbot.conversacion, name="conversacion"),
    path("conversaciones/<int:pk>/tomar/", vistas_chatbot.conversacion_tomar, name="conversacion_tomar"),
    path("conversaciones/<int:pk>/responder/", vistas_chatbot.conversacion_responder, name="conversacion_responder"),
    path("conversaciones/<int:pk>/devolver/", vistas_chatbot.conversacion_devolver, name="conversacion_devolver"),
    path("conversaciones/<int:pk>/cerrar/", vistas_chatbot.conversacion_cerrar, name="conversacion_cerrar"),
]
