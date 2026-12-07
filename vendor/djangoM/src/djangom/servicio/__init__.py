"""Tickets de atención: estados configurables, asignación, comentarios públicos e internos y tiempos de respuesta.

Estado: en incubación (docs/dominio.md). Sin origen: nuevo, sin uso real todavía.

App de Django (`djangom.servicio`, label `djangom_servicio`). Depende de djangom.contactos, djangom.folios,
djangom.documentos (su `folio`), djangom.auditoria, djangom.acciones, djangom.permisos, djangom.tablero, djangom.periodo
y djangom.exportar (extra `excel`); djangom.adjuntos es opcional.

    INSTALLED_APPS = [..., "djangom.contactos", "djangom.tablero", "djangom.servicio"]
    urlpatterns = [..., path("servicio/", include("djangom.servicio.urls"))]
    DJANGOM = {"ADJUNTOS_MODELOS": ["djangom_servicio.ticket"]}     # archivos en el detalle (opcional)

    from djangom import acciones
    t = acciones.ejecutar("servicio.crear", usuario, {"contacto": 7, "asunto": "No enciende"}).valor
    acciones.ejecutar("servicio.cambiar_estado", usuario, {"id": t.pk, "estado": en_espera.pk})

    python manage.py servicio_publicar_vencidos        # programarlo cada pocos minutos; es idempotente

Quien escriba desde Python usa acciones: `servicios.py` no publica los eventos que publica el ejecutor.

Modelos: Estado (nombre, orden, grupo, tono, activo; la migración 0002 siembra cinco si la tabla está vacía), Categoria,
PoliticaTiempo (horas por prioridad, también sembradas), Ticket, Comentario y AvisoVencimiento.

Reloj: `reloj.py` es la única fuente de vencimiento y vencido, con reloj corrido y sin horario laboral. Se detiene en
los grupos espera, resuelto y cerrado; al volver recorre los vencimientos que aún no pasaban. Lo ya vencido no se recorre.

Contaminado: `Ticket.contaminado` marca asunto y descripción venidos de fuera (`externo=True` o cualquier vía de agente)
y `Comentario.contaminado` todo comentario público. Las lecturas que los devuelven llaman a `contexto.contaminar()`. Por
eso `str(ticket)` es el folio y ni bitácora ni eventos llevan ese texto: `auditoria.historial` y las variables de una
automatización no marcan el contexto.

Comentarios internos: los ven quienes tienen `servicio.editar`. `servicio.conversacion` y
`consultas.conversacion_publica` nunca los devuelven, sea quien sea el que lee: es la lectura de la vía externa.

Eventos: servicio.creado, servicio.asignado, servicio.estado_cambiado, servicio.resuelto, servicio.reabierto,
servicio.prioridad_cambiada, servicio.comentado, servicio.editado y servicio.vencido (`salida.tipo`: respuesta o
resolucion; uno por ticket, tipo y fecha de vencimiento).

Permisos: módulo «servicio» (ver, editar, administrar). Alcance por fila: con SERVICIO_ALCANCE_POR_ASIGNADO, quien no
administra ve lo asignado a él y, si tiene `servicio.editar` (lo que pide tomar), la cola viva sin asignar; lo asignado a
otra persona responde 404. Con el mismo ajuste, quien no administra solo escribe en lo suyo: sobre lo sin asignar el único
camino es tomar. `servicios.py` lo revisa con la fila bloqueada. Sin usuario (el sistema) o por la vía «automatizacion» (con
la cuenta de la regla, que sigue limitada a lo que ve) no aplica.

Cola: `consultas.cola(usuario)` y `servicio.cola` dan lo vivo sin asignar que el usuario ve; `servicio.tomar` (o
`servicios.tomar`) lo asigna a quien llama. De dos a la vez gana una y la otra recibe un error que lo dice.

Indicadores (`indicadores.resumen`): `abiertos` y `vencidos` son la cola viva de hoy, sin importar cuándo se creó;
`creados`, `resueltos` y los tiempos son el flujo del periodo.

Ajustes (`DJANGOM`): SERVICIO_ALCANCE_POR_ASIGNADO (True), SERVICIO_SERIE («tickets»), SERVICIO_PREFIJO («TKT-»),
SERVICIO_NOMBRE («Servicio», en el menú y en la ficha), SERVICIO_SECCION_CONTACTO (True), SERVICIO_POR_PAGINA (50),
SERVICIO_TABLERO_LIMITE (20), PLANTILLA_BASE.
"""
