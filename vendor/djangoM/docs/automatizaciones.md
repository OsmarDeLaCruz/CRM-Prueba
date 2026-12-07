# Automatizaciones: alcance y diseño

Fecha: 2026-10-29.
Estado: fases A-G en código (sin publicar, 0.7.0): el chatbot (G) se prueba en la consola del CRM; los canales llegan con `bandeja` (fase 4). Fase 3 de [plataforma.md](plataforma.md).
Sale de [investigacion-plataforma-2026-10/04-motor-flujos.md](investigacion-plataforma-2026-10/04-motor-flujos.md) (opción b, motor ligero) y de las respuestas del usuario del 2026-10-29.
Horas en trabajo conjunto (usuario + agente), `~N h`; son estimaciones, no mediciones.

## Lo que decidió el usuario

| Tema | Decisión |
|---|---|
| Disparadores | Eventos del CRM, programado (cron), fechas relativas y webhook entrante |
| Pasos | Cualquier acción del catálogo, condiciones, esperas y aprobación, paso de IA, notificar y webhook saliente |
| Edición | Formularios (sin lienzo) + flujos en Python + agente: las reglas son acciones |
| Ejecución | Procrastinate (MIT, solo Postgres) |
| Además | Un **chatbot completo** dentro de las automatizaciones |

## Por qué ahora sale más barato

La paridad de la fase 1 cambió dos cosas frente a la investigación:

- No hay que escribir «~10 acciones iniciales»: un paso de regla puede ser **cualquier acción del catálogo** (crear actividad, mover oportunidad, registrar cobro…), con su permiso, su alcance y su bitácora.
- El disparador «evento del CRM» ya existe: cada acción que escribe deja su `Evento` en el outbox, en la misma transacción.

## Contención

Para no crecer hacia un n8n:

- Sin lienzo visual.
- Sin ramas arbitrarias en la UI: una condición deja seguir o termina la ejecución.
- Sin conectores de terceros dentro del motor: lo externo sale por webhook a n8n o Windmill, en el VPS del cliente.
- Lo complejo se escribe en Python, con el mismo historial.

## Modelo

| Pieza | Qué es |
|---|---|
| `Regla` | Nombre, activa, disparador (tipo + configuración), condiciones, pasos (lista ordenada), cuenta de servicio con la que corre, quién la creó, versión |
| `@flujo` | Un flujo en Python registrado con decorador, como `@accion`: mismo disparador, misma ejecución, mismo historial |
| `EjecucionDeRegla` | Un disparo: regla, qué lo disparó, estado (pendiente, corriendo, esperando, en aprobación, hecha, fallida, cancelada), paso actual, variables, `reanudar_en`, intentos |
| `PasoEjecutado` | Cada paso corrido: tipo, entrada, salida, error y la `Ejecucion` de la acción que usó |
| `Aprobacion` | Quién aprueba (usuarios o rol), caducidad, decisión y quién la tomó |

Idempotencia: `EjecucionDeRegla` única por (regla, clave del disparo); el mismo evento nunca dispara dos veces la misma regla.

## Disparadores

| Tipo | Cómo |
|---|---|
| Evento del CRM | Patrón sobre el nombre del evento (`ventas.enviada`, `pagos.*`) + filtro sobre sus datos. Un trabajo lee el outbox `Evento` por orden y con marca de avance |
| Programado | Expresión cron por regla; el tick de Procrastinate encola |
| Fecha relativa | Modelo, campo de fecha y desplazamiento («3 días antes de `vigencia`», «30 días sin actividad»). Barrido periódico; la clave del disparo es (regla, objeto, fecha) |
| Webhook entrante | URL por regla con secreto y firma HMAC, límite de tasa; el cuerpo es texto de terceros y marca el contexto como contaminado |
| Mensaje entrante | Evento `automatizaciones.mensaje_recibido` que publica `chatbot.responder` por cada mensaje a un bot en su consola, y `bandeja.mensaje_recibido` por cada entrante de un canal (`{"tipo": "mensaje", "bot": 3, "bandeja": 1, "canal": "correo"}`, todos opcionales); la ejecución va contaminada |

## Pasos

| Paso | Qué hace |
|---|---|
| Acción | Cualquier acción del catálogo, con datos armados de variables (`{{evento.salida.id}}`). Corre con `via="automatizacion"` y la cuenta de servicio de la regla |
| Condición | Campo, operador y valor, con «y» / «o»; sin código. Si no se cumple, la ejecución termina |
| Esperar | Una duración o hasta una fecha: fila con `reanudar_en`, no un sleep |
| Aprobación | Se detiene hasta que una persona apruebe o rechace en el CRM; caduca |
| IA | Clasificar, redactar o extraer con Claude (llave del cliente). La salida queda en una variable y es texto contaminado |
| Notificar | Aviso en el CRM y por correo a usuarios o a un rol |
| Webhook saliente | POST firmado con HMAC a n8n u otro sistema, con reintentos |

Las variables se sustituyen por ruta (`{{evento.salida.id}}`), sin plantillas que ejecuten código.

## Chatbot

Un bot es una regla conversacional:

- **Disparador:** mensaje entrante de una conversación (bandeja), o la consola de prueba del CRM mientras no hay canales.
- **Agente con herramientas:** el paso de IA puede llamar acciones del catálogo como herramientas, solo las que deja el alcance de la cuenta de servicio del bot (`ACCIONES_AGENTES["por_via"]["automatizacion"]` o el alcance propio del bot).
- **Memoria** por conversación y **conocimiento** del cliente (textos y preguntas frecuentes que el cliente carga).
- **Traspaso a humano:** por regla («si pide hablar con alguien», «si la IA no está segura») o por horario; la conversación queda asignada y el bot se calla.
- Todo lo que entra del cliente final es texto de terceros: contaminado, y el alcance decide qué puede hacer el bot después de leerlo.

## Seguridad

- Cada regla corre como su cuenta de servicio, con `via="automatizacion"`: pasa por el permiso del rol y por el alcance del agente, como MCP.
- Cadenas: los eventos que produce una automatización pueden disparar otras reglas. El contexto lleva la profundidad; pasado un tope (5) la ejecución falla con motivo. Una regla no se dispara con sus propios eventos salvo que se marque.
- Webhook entrante con secreto por regla, firma HMAC, tope de tamaño y de tasa.
- El paso de IA y el chatbot tienen tope de gasto por regla y por día.
- Crear o editar una regla es una acción de efecto `configuracion`.

## Ejecución

- Procrastinate sobre la misma base Postgres, sin servicio extra; el worker es un proceso más del CRM.
- En local y en las pruebas (SQLite) las ejecuciones corren en línea (`AUTOMATIZACIONES_EN_LINEA`), con la misma lógica.
- Esperas largas y aprobaciones viven en tablas propias (`reanudar_en`), no en la librería.

## Fases

| Fase | Contenido | Horas |
|---|---|---|
| A | Procrastinate + modelos + motor + disparador de evento + pasos acción y condición + historial mínimo + acciones `automatizaciones.*` (crear, editar, pausar, listar, ejecuciones) | ~45-60 h |
| B | Programado, fechas relativas, webhook entrante y saliente, notificar | ~30-40 h |
| C | Esperas y aprobación | ~15-25 h |
| D | Paso de IA con tope de gasto | ~12-20 h |
| E | Pantallas de formularios e historial con reintentar | ~35-50 h |
| F | Flujos en Python (`@flujo`) | ~10-15 h |
| G | Chatbot: agente con herramientas, memoria, conocimiento, traspaso y consola de prueba; los canales reales llegan con `bandeja` | ~40-60 h |
| **Total** | | **~190-270 h** |

La investigación estimaba ~150-220 h sin chatbot; la paridad ahorra las acciones iniciales y el chatbot suma la fase G.
