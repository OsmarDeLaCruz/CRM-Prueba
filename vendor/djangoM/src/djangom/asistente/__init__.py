"""Asistente dentro del CRM: una persona le pide en lenguaje natural lo que haría a mano, y lo hace con sus permisos.

App de Django (`djangom.asistente`, label `djangom_asistente`), sobre `djangom.agente`. Corre por la vía «asistente»:
el rol de la persona, el alcance de agentes del CRM para esa vía (`ACCIONES_AGENTES["por_via"]["asistente"]`) y, si
se da, ASISTENTE_ALCANCE como alcance propio. Cada conversación es de una persona; nadie más la ve.

    path("asistente/", include("djangom.asistente.urls")),

Acciones `asistente.*` (ver `acciones`). Una acción que el alcance manda confirmar muestra en el chat un botón
«Aprobar», que corre `acciones.aprobar_confirmacion` por la vía web y repite la llamada una vez. La respuesta corre
síncrona en la petición, después del commit (ver el shortcut en `servicios`).

Ajustes (`DJANGOM`): ANTHROPIC_API_KEY (la del cliente), ASISTENTE_SISTEMA (indicaciones del CRM que se suman al
sistema de fábrica), ASISTENTE_MODELO («rapido» o «potente»), ASISTENTE_ESFUERZO («low», «medium»), ASISTENTE_ALCANCE,
ASISTENTE_PERMISOS (True: registra el módulo «asistente»); topes y precios, los AGENTE_* de djangom.agente.
"""
