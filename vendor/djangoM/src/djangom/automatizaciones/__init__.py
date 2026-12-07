"""Automatizaciones: reglas «cuando pase X, haz Y» dentro del CRM (docs/automatizaciones.md). Fases A a G.

App de Django (`djangom.automatizaciones`, label `djangom_automatizaciones`). Una `Regla` se dispara con un evento del
outbox de `djangom.acciones` (patrón fnmatch sobre el nombre más un filtro sobre sus datos), revisa sus condiciones y
corre sus pasos en orden: `accion` (cualquier acción del catálogo, con variables `{{evento.salida.id}}`,
`{{evento.object_id}}`, `{{pasos.0.salida.id}}`) y `condicion` (si no se cumple, termina como hecha). Cada acción corre
como la cuenta de servicio de la regla por la vía «automatizacion»: pasa por el permiso del rol y por el alcance de
agentes. Las reglas se manejan con acciones: `automatizaciones.crear`, `.editar`, `.activar`, `.pausar`, `.listar`,
`.detalle`, `.ejecuciones`, `.ejecucion`, `.reintentar` y `.rotar_webhook`; los avisos, con `automatizaciones.avisos`
y `.marcar_leido` (módulo de permisos «avisos»).

Disparadores (fase B, detalle en cada archivo):
- `{"tipo": "programado", "cron": "0 8 * * 1"}` (programados.py): cron en TIME_ZONE; tras una caída dispara solo el
  último minuto pendiente, no una tormenta. Variables `{{disparo.fecha}}`.
- `{"tipo": "fecha", "modelo": "ventas.venta", "campo": "vigencia", "dias": -3, "filtro": {...}}` (programados.py):
  objetos que la cuenta ve cuya fecha + días ya llegó, una vez por objeto y fecha. Variables `{{objeto.id}}`,
  `{{objeto.texto}}` y sus campos simples.
- `{"tipo": "webhook"}` (vistas.py, urls.py): POST firmado a `/automatizaciones/webhook/<token>/`; la ejecución queda
  contaminada. Variables `{{webhook.cuerpo.x}}`. Monta `path("automatizaciones/", include("djangom.automatizaciones.urls"))`.
Pasos nuevos: `webhook` (POST firmado con reintentos y anti-SSRF, webhooks.py) y `notificar` (Aviso y correo, avisos.py).
Fase C (esperas.py): `esperar` (`duracion` o `hasta`, con `reanudar_en`) y `aprobacion` (modelo `Aprobacion`, Aviso a
cada aprobador, `{{aprobacion.decision}}`); acciones `.aprobaciones`, `.aprobar`, `.rechazar` (solo una persona, nunca
un agente) y `.cancelar`.

Paso `ia` (fase D, ia.py; extra `ia`, SDK `anthropic`): `{"tipo": "ia", "tarea": "clasificar" | "redactar" | "extraer",
"instrucciones", "entrada": "{{evento.salida.notas}}", "opciones" | "campos", "variable", "modelo": "rapido" | "potente",
"max_tokens"}`. La salida, validada, queda en `{{ia.<variable>}}` y contamina los pasos siguientes. Cada llamada deja
un `ConsumoIA` con sus tokens y costo estimado; `automatizaciones.consumo_ia` lo da por regla y día.

    acciones.ejecutar("automatizaciones.crear", admin, {
        "nombre": "Seguimiento de cotización", "cuenta_id": robot.pk, "activa": True,
        "disparador": {"evento": "ventas.enviada"},
        "pasos": [{"tipo": "accion", "accion": "actividades.crear",
                   "datos": {"titulo": "Llamar por {{evento.salida.texto}}", "objeto": "ventas.venta:{{evento.object_id}}",
                             "vence": "2026-11-05"}}],
    })
    python manage.py automatizaciones procesar     # en local: lee el outbox y corre lo que dispare

En Postgres la ejecución va por Procrastinate (extra `automatizaciones`, `procrastinate.contrib.django` en
INSTALLED_APPS, worker `manage.py procrastinate worker`); en SQLite y en las pruebas corre en línea.

Ajustes (`DJANGOM`):
- AUTOMATIZACIONES_EN_LINEA: correr al despachar, sin worker. Por defecto, sí si la base no es Postgres.
- AUTOMATIZACIONES_PROFUNDIDAD_MAX (5): tope de una cadena de reglas que se disparan unas a otras.
- AUTOMATIZACIONES_MARGEN_SEGUNDOS (60): cuánto repasa el procesador detrás de su marca de avance.
- AUTOMATIZACIONES_CRON ("* * * * *"): cada cuánto corre `procesar_eventos` en el worker.
- AUTOMATIZACIONES_PENDIENTE_MINUTOS (10): una ejecución pendiente más vieja se vuelve a encolar.
- AUTOMATIZACIONES_PERMISOS (True): registrar los módulos «automatizaciones» y «avisos» en permisos.
- AUTOMATIZACIONES_MODELOS_FECHA ([]): lista blanca del disparador de fecha, `["app.modelo"]` o, mejor,
  `{"app.modelo": "modulo"}` con el módulo de permisos que lo protege. Vacía, nadie lo usa.
- AUTOMATIZACIONES_FECHA_VENTANA_DIAS (7): cuánto hacia atrás alcanza el disparador de fecha.
- AUTOMATIZACIONES_WEBHOOK_MAX_KB (256) y AUTOMATIZACIONES_WEBHOOK_POR_MINUTO (60, en la caché de Django): topes del
  webhook entrante, por regla.
- AUTOMATIZACIONES_WEBHOOK_HOSTS ([]): si trae hosts, el webhook saliente solo va a ellos.
- AUTOMATIZACIONES_WEBHOOK_PERMITIR_HTTP (False): dejar http en el saliente, solo para local.
- AUTOMATIZACIONES_WEBHOOK_TIMEOUT (5): segundos por intento del saliente (3 intentos).
- AUTOMATIZACIONES_ESPERA_MAX_DIAS (365): tope de una espera y de la caducidad de una aprobación.
- AUTOMATIZACIONES_APROBACION_ENLACE ("/automatizaciones/aprobaciones/{id}/"): enlace del aviso al aprobador.

Flujos en Python (fase F, flujos.py): `@flujo("ventas.seguimiento", disparador={...}, cuenta="servicio-ventas")` en el
`flujos.py` de cada app; su Regla (`Regla.flujo`, inactiva al crearse) la crea `manage.py automatizaciones
sincronizar_flujos` o post_migrate. El flujo debe ser determinista: reintentar lo corre desde el inicio.
- AUTOMATIZACIONES_FLUJO_PASOS_MAX (200): tope de `ctx.accion` y `ctx.log` por ejecución de un flujo.
- AUTOMATIZACIONES_FLUJOS_AL_MIGRAR (True): sincronizar las reglas de los flujos en post_migrate.
- ANTHROPIC_API_KEY (""): la llave de Anthropic del cliente, que paga la API. Sin ella el paso `ia` falla.
- AUTOMATIZACIONES_IA_MODELO ("claude-haiku-5-5") y AUTOMATIZACIONES_IA_MODELO_POTENTE ("claude-sonnet-5-5"): el id
  detrás de cada alias; la regla solo elige el alias.
- AUTOMATIZACIONES_IA_PRECIOS: USD por millón de tokens por alias, `{"rapido": {"entrada": 0.10, "salida": 0.50},
  "potente": {"entrada": 2, "salida": 10}}` por defecto (Haiku 5.5 y Sonnet 5.5). Son estimados: corregirlos si
  Anthropic cambia su tabla o si el proyecto cambia de modelo.
- AUTOMATIZACIONES_IA_ESFUERZO ("low"): `output_config.effort`. Los dos modelos piensan siempre y el pensamiento
  cuenta contra `max_tokens`: subirlo pide subir también el `max_tokens` del paso.
- AUTOMATIZACIONES_IA_TOPE_DIARIO_USD (5) por regla y día, y AUTOMATIZACIONES_IA_TOPE_GLOBAL_USD (50) por día: si la
  llamada podría pasarlos, el paso falla sin llamar.
- AUTOMATIZACIONES_IA_TIMEOUT (120): segundos por llamada. 3 intentos ante límite de tasa, 5xx o red; un timeout no
  se reintenta, porque Anthropic pudo cobrar la respuesta que no llegó.
- AUTOMATIZACIONES_IA_ENTRADA_MAX (20000) y AUTOMATIZACIONES_IA_REDACTAR_MAX (4000): caracteres del dato que se manda
  y del texto que se redacta.

Pantallas (fase E, vistas_reglas.py y vistas_operacion.py, rutas en urls.py): lista de reglas, formulario sin JSON
(formulario.py), detalle con historial por mes o rango, ejecución con reintentar y cancelar, aprobaciones, avisos y
consumo de IA. Toda escritura va por `acciones.ejecutar`. Para armar una regla desde un agente: `automatizaciones.cuentas`
y `automatizaciones.catalogo`.

Chatbot (fase G, chatbot.py, acciones_chatbot.py, vistas_chatbot.py): `Bot`, `Conocimiento`, `Conversacion` y su memoria;
`chatbot.responder(conversacion, texto)` es la entrada de cualquier canal. Ajuste AUTOMATIZACIONES_BOT_CONOCIMIENTO_MAX.
"""


def __getattr__(nombre: str):
    # Perezoso: Django importa este paquete antes de tener listas las apps, y flujos.py toca modelos.
    if nombre in ("flujo", "Suspender"):
        from . import flujos

        return getattr(flujos, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
