# Plataforma: canales, agente de IA y automatizaciones

Fecha: 2026-10-29.
Estado: fases 1 a 5 en código, en incubación. Fases 4 y 5 (2026-11-04, sin publicar, 0.9.0): `bandeja`, `meta` y todos los canales, sin probar contra ningún proveedor real.
Sale de la investigación [`investigacion-plataforma-2026-10/`](investigacion-plataforma-2026-10/README.md) (README maestro y cuatro anexos con fuentes), hecha en `~/Chamba/chatwootM`, donde se descartó forkear Chatwoot.
Horas en trabajo conjunto (usuario + agente), `~N h`; son estimaciones, no mediciones.

## Qué es

Tres ideas que son una sola arquitectura:

1. **Canales**: un módulo por canal (WhatsApp, Instagram, Messenger, correo, Telegram) sobre una bandeja común, y varios canales activos en el mismo CRM.
2. **Agente de IA**: todo lo que hace un módulo se puede hacer desde un agente (Claude o ChatGPT por MCP, asistente dentro del CRM, CLI), con los permisos del usuario. Mismo principio que Janus: cada función nace con su comando.
3. **Automatizaciones**: reglas «cuando pase X, haz Y» dentro del CRM, sin depender de n8n para lo que ocurre adentro.

El eje es `djangom.acciones`: un registro de acciones del que salen la UI, MCP, el asistente, la CLI y las acciones de las automatizaciones.

Principios (decididos por el usuario el 2026-10-29):

- **Paridad total**: el CRM se puede manejar entero por un agente. Nada existe solo en la interfaz: lecturas, escrituras, configuración y las propias reglas de automatización son acciones.
- **Sin límites de fábrica mientras se construye**: el núcleo no codifica topes ni confirmaciones para ninguna acción, ni de dinero. Lo que puede ver y mover un agente se fija por configuración de cada CRM (alcance del agente, abajo), y al entregar a un cliente esa configuración es obligatoria: `verificar_produccion` falla si el alcance de agentes queda abierto. Los permisos por rol de `permisos` aplican siempre: un token actúa como su usuario.
- **Seguridad primero en esta capa**: un agente con permisos amplios convierte un error o una inyección de prompt en pérdida de datos (PocketOS, abril de 2026) o en fuga (ForcedLeak en Agentforce, 2025); ver [`mercado/reports/`](mercado/reports/CRM%20controlable%20por%20agentes%20de%20IA.md).
- **La API de IA la paga el cliente**: llave del cliente en los ajustes de su CRM, nunca la de Hatch.

```
 WhatsApp  Instagram  Messenger  Correo  Telegram
     \         |          |        /       /
      djangom.meta (webhook, firma, tokens)
                 \        |        /
              djangom.bandeja (núcleo, interfaz Canal)
                         | eventos
                djangom.automatizaciones ── paso IA
                         |
   UI humana ──► djangom.acciones ◄── MCP (Claude, ChatGPT)
                 (permiso, alcance,  ◄── asistente interno
                  confirmación,      ◄── manage.py accion
                  bitácora con actor)
                         |
            servicios.py de cada módulo de djangoM
```

## Módulos

Cada uno es app de Django con label `djangom_<modulo>`, como el resto del paquete.
Un CRM instala solo los canales que usa (`INSTALLED_APPS`); cada canal registra su clase `Canal` en `ready()`.

| Módulo | Qué trae | Depende de | Horas |
|---|---|---|---|
| `acciones` | Decorador `@accion`, ejecutor central, catálogo, alcance del agente, simulación, idempotencia, eventos, lotes, cuentas de servicio, adaptadores REST y CLI; después MCP, OAuth, tokens y asistente | `permisos`, `auditoria` | ~110-150 h con MCP, asistente y acciones de los 11 módulos |
| `bandeja` | Bandeja, identidad de canal, conversación, mensaje, adjunto, asignación, evento entrante; interfaz `Canal` con capacidades; cola de salida; SSE; Web Push a agentes; búsqueda | `contactos`, `adjuntos`, `permisos`, `auditoria`, `ui` | ~46-64 h |
| `meta` | Núcleo común de Meta sin UI: webhook único enrutado por `object`, firma HMAC, eventos crudos, cliente `httpx` con versión de Graph fijada, tokens cifrados y su renovación, Embedded Signup v4 | `bandeja` | ~30-40 h (incluye ~6-8 h de trámites con Meta) |
| `canal_whatsapp` | Cloud API: texto y medios, plantillas sincronizadas, ventana de 24 h, estados, BSUID, coexistencia | `meta` | ~32-44 h |
| `canal_instagram` | Instagram Login (token de 60 días), DM, comentarios y respuesta privada, menciones | `meta` | ~18-26 h |
| `canal_messenger` | Token de Página, plantillas utility, `HUMAN_AGENT`, Conversation Routing mínimo | `meta` | ~12-18 h |
| `canal_correo` | Dirección dedicada con inbound parse (`django-anymail` + Resend), hilos por cabeceras, HTML sanitizado, rebotes; IMAP, Gmail o Graph solo bajo pedido (+14-24 h cada uno) | `bandeja` | ~16-22 h |
| `canal_telegram` | Bot API con `httpx` y `secret_token`; Business Bot opcional (+4-6 h) | `bandeja` | ~8-12 h |
| `canal_web`, `canal_sms` | Widget propio; SMS por Twilio como respaldo | `bandeja` | ~18-26 h y ~6-9 h |
| `automatizaciones` | Regla, disparador (evento de modelo con outbox, cron, fecha relativa; mensaje entrante cuando llegue `bandeja`), ejecución con reintentos, espera `reanudar_en`, aprobación humana opcional, paso de IA, historial; UI por formularios; flujos en Python con decorador | `acciones`; `bandeja` solo para el disparador de mensaje | ~120-180 h |

Total: **~425-600 h**, contando una sola vez lo compartido (pruebas E2E de canales Meta ~10-14 h incluidas).

## Contratos

### `acciones`

```python
@accion(nombre="ventas.enviar", modulo="ventas", nivel="editar",
        modelo=Venta, pk="venta_id", entrada=EnviarIn, salida=VentaOut,
        efecto="escribe", confirmar=False)
def enviar(usuario, venta, datos): return servicios.enviar(venta, usuario, datos.nota)
```

- Las acciones viven en `acciones.py` de cada módulo y se descubren en `ready()`.
- El ejecutor hace, en orden: `permisos.puede`, alcance del agente, validar esquema (quien no puede ejecutar no aprende los campos), `permisos.obtener` (404 sobre lo ajeno), servicio dentro de su `transaction.atomic`, bitácora, evento.
- Hoy los servicios no revisan permisos (lo hacen las vistas): por eso el ejecutor es el único camino de un agente, y una prueba falla si una acción no declara permiso.
- **Paridad**: las vistas llaman a `acciones.ejecutar`, no a `servicios.py`. Una prueba de cobertura falla si una función pública de `servicios.py` que escribe no tiene acción, o si una vista modifica datos sin pasar por el ejecutor. Las lecturas (listar, buscar, detalle, exportar) son acciones con los mismos filtros de la UI (mes específico y rango). La configuración también: roles, usuarios, ajustes, y después canales y reglas.
- `efecto`: `lee`, `escribe`, `configuracion`, `destructiva`, `dinero`, `fiscal`. Es dato de la acción, no una compuerta: la que decide es el alcance del agente.
- **Alcance del agente** (`DJANGOM["ACCIONES_AGENTES"]`, después también por token): qué acciones o módulos puede **ver** (leer) y cuáles puede **mover** (escribir), qué efectos admite, y cuáles exigen confirmación o tope (monto por operación y por día, número de operaciones, límite de tasa). Aplica a toda vía que no sea la pantalla de una persona (`mcp`, `rest`, `cli`, `asistente`, `automatizacion`). Lo fija Hatch por CRM; un cliente no puede ampliarlo desde la interfaz. La confirmación es una `Confirmacion` de un solo uso que una persona aprueba en el CRM. La compuerta va en el servidor, nunca en el cliente de IA.
- `solo_personas=True` (o el texto del motivo) marca lo que decide una persona en el CRM: crear y revocar tokens, aprobar y rechazar confirmaciones y aprobaciones, las conexiones MCP y escribirle al asistente.
  El alcance la niega a toda vía de agente antes del esquema, abierto o cerrado, y el catálogo de esa vía no la lista; ningún transporte la esconde a mano.
  `manage.py accion catalogo` la muestra (`solo-personas`, y `"solo_personas"` en `--json`).
- Nombres estables y versionados: `nombre` no cambia nunca; un cambio incompatible de entrada sube `version`. Una instantánea del catálogo en las pruebas falla si cambia el esquema de una acción sin subir su versión (Dataverse rompió listas de permitidos al renombrar herramientas).
- Una herramienta por acción de negocio, con su esquema: nunca una herramienta genérica de «haz cualquier petición».
- `simular=True`: ejecuta dentro de una transacción que se revierte y devuelve qué cambiaría. Sirve al agente para comprobar antes de actuar y a la `Confirmacion` para mostrar el resumen. Una acción con efectos fuera de la base (archivos, correo, PAC, Meta) se declara `externa=True` y no se simula.
- Seguridad del ejecutor:
  - Es el único camino de un agente; una acción que no está en el catálogo no existe.
  - Entrada con esquema estricto (`extra="forbid"`): un campo desconocido es error, no se ignora.
  - Toda acción declara `nivel`; sin él no se registra.
  - Lo ajeno responde «no encontrado», igual que en la UI, para no confirmar que existe.
  - Cada ejecución, también las negadas y las fallidas, queda en `Ejecucion` (acción, versión, usuario, vía, token, contexto contaminado, resultado, duración).
  - Las cuentas de servicio no tienen contraseña utilizable: solo entran por token.
  - Los tokens (fase 2) se guardan con hash, caducan, se revocan y llevan su propio alcance.
- Idempotencia: toda acción que escribe acepta `clave_idempotencia`; la misma clave devuelve el resultado guardado en vez de repetir la operación.
- Eventos: cada acción que escribe publica un evento (`ventas.enviada`, `pagos.registrado`…) en el outbox que también alimenta a `automatizaciones`. El agente los consume con `acciones.esperar(evento, filtro, timeout)`, suscripción MCP o webhooks de salida firmados (n8n y otros).
- Lotes: `acciones.lote([...])` ejecuta varias en una llamada, todo o nada, con una sola entrada agrupada en la bitácora.
- Cuentas de servicio: usuarios sin login con rol propio, para automatizaciones e integraciones. No dependen de que siga activa la persona que las creó.
- Bitácora: `Registro` gana `via` (`web`, `mcp`, `rest`, `cli`, `asistente`, `automatizacion`) y `token_id`, leídos de un contextvar para no tocar los servicios.
- CLI: `manage.py accion <nombre> --campo valor` y `manage.py accion catalogo`, salida compacta para agentes y `--json`.
- MCP: especificación 2026-07-28 (sin estado, Streamable HTTP), OAuth 2.1 con metadatos de recurso protegido, PKCE, audiencia y CIMD; `django-oauth-toolkit` (BSD, 3.4.1 en PyPI al 2026-10-29) como servidor de autorización; confirmar en su changelog CIMD y RFC 8707 antes de depender de ello.
- Inyección de prompts: el texto de terceros (mensajes de la bandeja, notas, PDF) llega envuelto como dato y marca el contexto como contaminado (contextvar, como `via`).
  El alcance del agente usa la marca con la llave `contaminado`: un sub-alcance con las mismas llaves (`ver`, `mover`, `efectos`, `negar`, `confirmar`, `topes`) que se aplica además cuando el contexto está contaminado.
  `ver`, `mover` y `efectos` se intersectan (una llave ausente no recorta), `negar` y `confirmar` se suman, y cada tope se cumple aparte, así que manda el más estricto.
  La marca vive en una llamada, y MCP y REST no guardan estado entre llamadas: una acción sobre un registro con texto de terceros declara `@accion(contamina=...)` y la llamada de agente cuenta como contaminada por el registro mismo.
  Va en el global, en cada `por_via` y en el alcance propio de un token; por ejemplo, `"contaminado": {"mover": ["bandeja.*"], "confirmar": ["exportar.*", "pagos.*"]}` deja responder en la misma conversación y pide confirmación para exportar o mover dinero.
- Asistente interno: API de Anthropic con la llave del cliente (`DJANGOM["ANTHROPIC_API_KEY"]`), Haiku 5.5 por defecto y Sonnet 5.5 para varios pasos; tope de gasto en el alcance del agente.

### `bandeja` y canales

- Interfaz `Canal`: `verificar_webhook`, `normalizar`, `enviar`, `descargar_adjunto`, `ventana`, `ping`, más `capacidades` (tipos y límites, plantillas, ventana, iniciar conversación, acuses, hilos). La UI se adapta a las capacidades; el núcleo nunca codifica «24 h».
- El contacto **no** usa el teléfono como llave: WhatsApp manda mensajes sin teléfono (solo BSUID) para usuarios con nombre de usuario. `IdentidadDeCanal` única por (bandeja, id externo), ligada a `contactos` cuando empata.
- Webhook: guardar el evento crudo con restricción única, responder 200 y procesar en segundo plano. `Mensaje` único por (bandeja, id externo). Estados de entrega que solo avanzan.
- Los medios se descargan al recibir el webhook (los de WhatsApp caducan a los 7 días; las URL, a los 5 minutos) y se guardan en `adjuntos`.
- Clientes de API propios con `httpx`; `pywa` (MIT) solo como referencia. Nada GPL o AGPL (`python-telegram-bot`, Zammad, FreeScout): solo ideas.
- Multi-cliente de Meta: app por cliente para empezar; la app de Hatch como Tech Provider es la única vía para coexistencia y alta con un botón.
  El alta con un botón ya está en `djangom.meta.alta`, apagada por defecto (`META_EMBEDDED_SIGNUP`) y sin probar contra Meta; el trámite de Tech Provider se hace ya (decisión del 2026-11-06).

### `automatizaciones`

- Contención, para no crecer hacia un n8n: sin canvas, sin ramas arbitrarias en la UI, sin conectores de terceros dentro del motor. Lo complejo se escribe en Python; lo externo va a n8n o Windmill en el VPS del cliente.
- Toda acción de una regla pasa por `acciones.ejecutar` con `via="automatizacion"` y la cuenta de servicio de la regla; la bitácora guarda además quién la creó.
- Las reglas son acciones (`automatizaciones.crear`, `.editar`, `.pausar`): un agente puede armarlas.
- Esperas y aprobaciones en tabla propia con `reanudar_en`, no en la librería de tareas.

### Tareas en segundo plano

El framework de tareas de Django 6 no trae worker de producción.
Lo necesitan la cola de salida de `bandeja`, `automatizaciones` y el asistente.
Candidato: Procrastinate (MIT, solo Postgres); DBOS si un spike de ~4-6 h muestra que integra limpio con Django.

## Fases

Orden decidido por el usuario el 2026-10-29: primero los módulos que ya existen quedan manejables por un agente; después `automatizaciones`; al final la bandeja y los canales.

| Fase | Contenido | Horas | Depende de |
|---|---|---|---|
| 1 | `acciones` núcleo (ejecutor, catálogo, alcance del agente, simulación, idempotencia, eventos, lotes, cuentas de servicio, CLI, REST) + paridad de los 11 módulos existentes, de `permisos` y de `auditoria` | ~55-70 h | — |
| 2 | MCP + OAuth (lectura y escritura desde el inicio, sin confirmaciones por defecto) + asistente interno | ~55-80 h | 1 |
| 3 | `automatizaciones` con Procrastinate y chatbot (consola de prueba); diseño y subfases en [automatizaciones.md](automatizaciones.md) | ~190-270 h | 1 |
| 4 | `bandeja` + push + `meta` sin Embedded Signup + `canal_whatsapp` | ~92-126 h | 3 (backend de tareas) |
| 5 | `canal_correo`, `canal_instagram`, `canal_messenger`, Embedded Signup, `canal_telegram`, `canal_web`, `canal_sms`; disparador de mensaje entrante y paso de IA sobre conversaciones | ~108-154 h | 4 |
| **Total** | | **~500-700 h** | |

Primer corte vendible (fases 1-2, CRM manejable entero por un agente): ~110-150 h.
La Business Verification y el App Review de Meta pueden tramitarse en cualquier momento, en paralelo; la espera corre sola.

### Fase 6: ERP

Después de la capa de plataforma, djangoM crece hacia ERP (pedido del usuario, 2026-10-29).
Todo módulo ERP nace con sus acciones, eventos y prueba de paridad: un agente lo maneja entero desde el primer día.

| Grupo | Módulos | Estado |
|---|---|---|
| Fiscal MX | `cfdi` (timbrado, complemento de pago, cancelación, factura global) | planeado; el PAC lo decide cada cliente (2026-11-04) |
| Según el giro ([hoja de ruta](hoja-de-ruta.md), capa 3) | `proyectos` y horas, `produccion` con lista de materiales, `pos`, `gastos`, `servicio` con tickets | en código, en incubación (2026-11-04) |
| Vistos en dos o más CRM | `organizacion`, `comisiones`, `portal`, `reportes`; además `campos` | en código, en incubación (2026-11-04) |
| Hoy fuera de alcance | contabilidad general y electrónica, bancos y conciliación, nómina timbrada, activos fijos, Carta Porte | candidatos; entran al plan por decisión del usuario |

Sin horas todavía: cada módulo se dimensiona cuando tenga cliente.

Antes de que un CRM en producción deje a agentes escribir dinero: la suite completa corrida en Postgres. No es un límite del sistema sino una prueba pendiente: los agentes concurren más que las personas, y los candados solo se han probado en SQLite.

## Decisiones cerradas

Del 2026-11-06, con la recomendación del agente:

- `primer-consumidor`: gardenia estrena la capa.
- `tech-provider-meta`: se tramita ya la app de Hatch.
- `licencias-n8n-windmill`: confirmación por escrito a license@n8n.io y sales@windmill.dev; borradores sin enviar en `.agents/borradores/`.
- `incubacion-plataforma`: estos módulos entran en incubación, como los de dominio.

Del 2026-11-08, con la recomendación del agente:

- `reembolso-efectivo-turno`: el reembolso en efectivo desde mostrador no se liga al turno; se captura además como retiro de `pos`.
- `nota-pos-correccion`: una devolución parcial de POS hecha por error se corrige volviendo a vender, como hoy.

## Al arrancar: borrar `~/Chamba/chatwootM`

`~/Chamba/chatwootM` solo existió para esta evaluación y su contenido ya vive aquí.
La primera sesión que empiece trabajo de esta capa en djangoM la borra (lo decidió el usuario el 2026-10-29), tras comprobar:

1. `docs/investigacion-plataforma-2026-10/` y este archivo están en `main` de djangoM.
2. Las decisiones abiertas están en `.agents/decisiones.md` de djangoM (`decisiones.sh listar` desde djangoM).
3. `git -C ~/Chamba/chatwootM log --oneline` y `git -C ~/Chamba/chatwootM status --short` no traen nada que no esté aquí (no tiene remoto: lo que no se copió se pierde).

Después: `rm -rf ~/Chamba/chatwootM` y la memoria del harness de esa carpeta (`~/.claude/projects/-Users-v01-Chamba-chatwootM/`), y quitar esta sección.
