# Plataforma Hatch: canales, agente de IA y automatizaciones

Investigación interna, 29 de octubre de 2026.
No es para cliente: decide qué construimos en `djangoM` después de descartar el fork de Chatwoot.
Se hizo en `~/Chamba/chatwootM` y se movió aquí; el plan vigente es [`../plataforma.md`](../plataforma.md).
Horas siempre en trabajo conjunto (usuario + agente), formato `~N h`.
Precios en USD sin IVA, consultados el 2026-10-29.

Anexos con el detalle y las fuentes:

- [01-meta.md](01-meta.md): WhatsApp Cloud API, Instagram y Messenger.
- [02-telegram-correo-modelo.md](02-telegram-correo-modelo.md): Telegram, correo, otros canales y modelo de datos multi-canal.
- [03-agente-ia.md](03-agente-ia.md): capa para que un agente de IA opere el CRM (MCP, OAuth, asistente interno).
- [04-motor-flujos.md](04-motor-flujos.md): motor de flujos propio frente a n8n y Windmill.

## 1. Resumen ejecutivo

Las tres ideas valen la pena y son una sola arquitectura, no tres proyectos.
El eje es un registro de **acciones** (`djangom.acciones`): cada función del CRM nace con su nombre, su esquema y su permiso, como en Janus nace con su método de socket y su comando.
De ese registro salen a la vez la interfaz humana, las herramientas MCP para agentes externos, el asistente interno, los comandos CLI y las acciones de las automatizaciones.
Los canales alimentan la bandeja; la bandeja emite eventos; las automatizaciones reaccionan; todo actúa a través de las mismas acciones con los permisos del usuario.

| Pieza | Posible | Recomendación | Costo mensual | Horas |
|---|---|---|---|---|
| `djangom.bandeja` (núcleo multi-canal + push a agentes) | Sí | Construir; un submódulo por canal sobre una interfaz `Canal` | US$0 | ~46-64 h |
| WhatsApp Cloud API (+ núcleo Meta) | Sí; coexistencia con condiciones | Primer canal; app por cliente al inicio, Tech Provider en paralelo | Mensajes los paga el cliente | ~62-84 h |
| Instagram | Con condiciones (cuenta profesional, no inicia conversación) | Segundo grupo de canales | US$0 | ~18-26 h |
| Messenger | Sí | Junto con Instagram (misma app de Meta) | US$0 | ~12-18 h |
| Correo | Sí | Empezar por dirección dedicada con inbound parse (Resend); buzón real solo bajo pedido | US$0-20 | ~16-22 h |
| Telegram | Sí, gratis | Barato pero marginal en México; útil para avisos internos | US$0 | ~8-12 h |
| Pruebas E2E y docs de canales Meta | — | — | — | ~10-14 h |
| `djangom.acciones` + MCP + OAuth + asistente | Sí, con condiciones (spec y SDK jóvenes) | Registro propio; por fases, lectura primero | Haiku ~US$12 por 3,000 consultas | ~100-140 h |
| `djangom.automatizaciones` | Sí | Motor ligero por formularios + Python; nunca canvas | US$0 + un worker | ~120-180 h |
| Clon de n8n/Windmill con editor visual | Sí, pero no rentable | **No** | ~15-30 h/mes de mantenimiento | ~700-1,200 h |
| Spike del backend de tareas (Procrastinate o DBOS) | Sí | Antes de bandeja y automatizaciones | US$0 | ~4-6 h |

**Total de lo recomendado: ~396-566 h** (cinco canales, agente de IA y automatizaciones, sin contar horas compartidas dos veces; ver sección 6).
A ~4-5 h por sesión son ~85-120 sesiones: es una línea de producto de varios meses, no un encargo.
El primer corte con valor vendible (núcleo + WhatsApp + acciones de lectura) son ~120-160 h.

Decisiones que bloquean (detalle en la sección 7):

1. Primer consumidor real: gardenia (recomendado).
2. Tramitar desde ya la app de Hatch como Tech Provider de Meta (recomendado: sí).
3. Backend de tareas en segundo plano: Procrastinate o DBOS (spike de ~4-6 h).
4. Orden: acciones y bandeja antes que automatizaciones (recomendado).

## 2. Lo que hay hoy

- **djangoM** ([AGENTS.md](file:///Users/v01/Chamba/djangoM/AGENTS.md), [PROJECT_STATUS.md](file:///Users/v01/Chamba/djangoM/PROJECT_STATUS.md)): 27 módulos, 1445 pruebas, ningún CRM lo consume aún; gardenia es el primer candidato.
  La escritura ya vive en `servicios.py` con `usuario` explícito y `transaction.atomic` (por ejemplo `ventas/servicios.py:407`, `pagos/servicios.py:337`): es la base para exponer acciones.
  Hueco: los servicios **no** revisan permisos ni alcance por fila; eso lo hacen las vistas (`ventas/vistas.py:254-275`).
- **omnia**: Chatwoot v4.14 + n8n 2.x con bot de IA; los dolores son de n8n y del pase a humano, no de Chatwoot ([estado_actual_y_pendientes.md](file:///Users/v01/Chamba/omnia/estado_actual_y_pendientes.md)).
  Se queda en Chatwoot.
- **gardenia**: endpoint idempotente `POST /api/conector/mensajes/` alimentado por n8n; Chatwoot se descartó porque las vendedoras no dejan su teléfono, así que necesita **coexistencia** ([arquitectura-crm-whatsapp.html](file:///Users/v01/Chamba/gardenia/docs/arquitectura-crm-whatsapp.html)).
- **cimejal**: concluyó WhatsApp Cloud API directo con Meta y bandeja dentro del CRM en fase 2 ([03-whatsapp-correo.md](file:///Users/v01/Chamba/cimejal/docs/investigacion-telefonia-embudo-2026-10/03-whatsapp-correo.md)).
- **Lahud** (prospecto): número central con API oficial, bandeja compartida, asignación por ramo.
- **Windmill contra n8n** ([README](file:///Users/v01/Chamba/research_notes/windmill-vs-n8n/README.md), 2026-10-28): Windmill mejor para lógica en Python, n8n para pegar servicios; ninguno se puede revender sin acuerdo.

## 3. Canales

### 3.1 Núcleo `djangom.bandeja`

Modelo inspirado en Chatwoot (Inbox, Channel polimórfico, ContactInbox), pero con una clase `Canal` en lugar de una tabla por canal ([02, §4](02-telegram-correo-modelo.md)):

- `Bandeja` (una por número, bot o dirección), `IdentidadDeCanal` (única por bandeja + id externo, ligada a `djangom.contactos`), `Conversacion`, `Mensaje` (único por bandeja + id externo), `Adjunto` (sobre `djangom.adjuntos`), `Asignacion`, `EventoEntrante`.
- Cada canal implementa `verificar_webhook`, `normalizar`, `enviar`, `descargar_adjunto`, `ventana` y `ping`, y declara sus **capacidades**; la UI se adapta a ellas (por ejemplo, pide plantilla cuando la ventana de WhatsApp se cierra).
- Webhook: guardar el evento crudo con restricción única, responder 200 y procesar en segundo plano; Chatwoot pierde mensajes justo por procesar en línea y deduplica sin índice único ([01, §5.1](01-meta.md)).
- Estados de entrega que solo avanzan; cola de salida con reintentos; SSE con `LISTEN/NOTIFY` de Postgres; búsqueda con Postgres FTS + `pg_trgm`; Web Push a agentes (iOS 16.4+ solo con la PWA instalada).
- **Hallazgo que cambia el diseño:** desde 2026 WhatsApp puede mandar mensajes **sin teléfono**, solo con un `user_id` acotado al negocio (BSUID), para usuarios que adoptan nombre de usuario ([01, §0](01-meta.md)).
  El contacto no puede usar el teléfono como llave: identidad por canal desde el día uno.

Horas: núcleo ~40-55 h + Web Push ~6-9 h.

### 3.2 Canales de Meta (WhatsApp, Instagram, Messenger)

Una sola app de Meta sirve a los tres, con un webhook que se enruta por el campo `object` ([01, §4](01-meta.md)).
Núcleo compartido `djangom.meta`: firma HMAC, eventos, cliente `httpx` con versión de Graph fijada (vigente v26.0), tokens cifrados, renovación.
No hay librería Python mantenida para Instagram ni Messenger; para WhatsApp, `pywa` (MIT) sirve de referencia, no de dependencia.

- **WhatsApp** (verificado en la página oficial el 2026-10-29): desde el 1 de octubre de 2026 los mensajes de servicio se cobran a partir del 1,001 por número al mes, y las plantillas utility dentro de la ventana también se cobran.
  La tarifa de marketing de México subió ese día; la cifra solo está en el CSV oficial (terceros: marketing ~US$0.04-0.046, utility ~US$0.0085-0.0098, **sin verificar**).
  Embedded Signup v2 y v3 murieron el 2026-10-15; solo v4 (verificado).
  Coexistencia con la app WhatsApp Business: sincroniza 180 días de historial, sin grupos, difusión ni llamadas; **exige que Hatch sea Tech Provider** (o usar un BSP), y México no aparece confirmado en la documentación.
- **Instagram**: Instagram Login con token de 60 días renovable; no puede iniciar conversación; ventana de 24 h y de 7 días con `HUMAN_AGENT`; una respuesta privada por comentario dentro de 7 días.
- **Messenger**: tres etiquetas de mensaje murieron el 2026-04-27 (se sustituyen por plantillas utility); el Handover Protocol se reemplazó por Conversation Routing.

Multi-cliente: empezar con **app por cliente** (sin App Review, ~1-2 h de alta manual) y tramitar en paralelo la **app de Hatch como Tech Provider** (Business Verification + App Review con dos videos, ~6-8 h de trabajo y semanas de espera de calendario).
La app de Hatch es la única vía para coexistencia y para dar de alta clientes con un botón; arranca con tope de 10 altas por semana y sube a 200 verificada.
Costo de Meta para Hatch: US$0; el cliente paga sus mensajes con su tarjeta.

Horas: núcleo Meta ~30-40 h (de ellas ~10-14 h son Embedded Signup y logins, que pueden esperar si se empieza con app por cliente), WhatsApp ~32-44 h, Instagram ~18-26 h, Messenger ~12-18 h, pruebas ~10-14 h.

### 3.3 Correo

Empezar siempre por la variante A: dirección dedicada (`atencion@avisos.cliente.mx`) con inbound parse del proveedor y `Reply-To` por conversación ([02, §2](02-telegram-correo-modelo.md)).
Cubre la mayor parte del valor sin OAuth, sin guardar credenciales del buzón y sin la auditoría de seguridad de Google (CASA).
`django-anymail` normaliza entrada, salida y rebotes de Resend, Postmark, SES y Mailgun.
Resend: inbound en todos los planes (Free con 100 al día, Pro US$20); cifra del agente, no verificada por mí.
Ver el buzón real (IMAP, Gmail API, Microsoft Graph) se agrega por cliente: +14-24 h cada variante; Gmail exige verificación de scopes restringidos salvo con un proyecto de Google Cloud "Interno" del propio cliente (no confirmado con Google).
Lo difícil del correo: hilos (`Message-ID`, `In-Reply-To`, `References`), HTML sanitizado en `iframe sandbox`, citas y firmas, rebotes y autorrespuestas.

Horas: ~16-22 h (variante A).

### 3.4 Telegram y otros

- **Telegram**: gratis, Bot API sencilla (webhook con `secret_token`, ~1 msg/s por chat); `python-telegram-bot` es GPL-3.0, usar `httpx` directo.
  En México tiene ~1/10 del uso de WhatsApp (dato de 2021, el único hallado): marginal para clientes finales, útil para avisos internos al equipo. ~8-12 h.
- **Widget web propio**: único canal sin terceros ni ventana; buen banco de pruebas del núcleo. ~18-26 h, opcional.
- **SMS** (Twilio México US$0.1819 por segmento): solo respaldo para avisos críticos. ~6-9 h, opcional.
- **TikTok**: beta, México sin confirmar; no por ahora. **Google Business Messages**: cerrado desde 2024-07-31.

## 4. Agente de IA sobre el CRM

Registro propio `djangom.acciones` ([03, §1](03-agente-ia.md)):

```python
@accion(nombre="ventas.enviar", modulo="ventas", nivel="editar",
        modelo=Venta, pk="venta_id", entrada=EnviarIn, salida=VentaOut,
        efecto="escribe", confirmar=False)
def enviar(usuario, venta, datos): return servicios.enviar(venta, usuario, datos.nota)
```

Un ejecutor central valida el esquema, revisa `puede` y `obtener` (404 sobre lo ajeno), pide confirmación si aplica, limita la tasa, llama al servicio y escribe la bitácora.
Cuatro adaptadores delgados leen el mismo registro: MCP, REST, `manage.py accion` y las herramientas del asistente.
Se descartaron `django-mcp-server`, FastMCP y los generadores OpenAPI→MCP: resuelven el transporte, no lo difícil (permiso por fila, confirmación, bitácora).

- **MCP vigente: especificación 2026-07-28**, sin estado, Streamable HTTP (verificado en modelcontextprotocol.io).
  Autorización OAuth 2.1 con metadatos de recurso protegido (RFC 9728), PKCE y audiencia (RFC 8707); CIMD recomendado y DCR en desuso, según el agente.
  Claude (web, Desktop, móvil, Code) y ChatGPT se conectan con OAuth; `django-oauth-toolkit` 3.4 traería CIMD, DCR y RFC 8707 (fuente secundaria; confirmar changelog y licencia).
- **Seguridad**: el token actúa como un usuario real con sus permisos, con un tope propio de alcance (`ia.lectura`, `ia.escritura`, `ia.dinero`) para que un token de administrador no sea un agente omnipotente.
  Acciones destructivas o de dinero: confirmación humana **en el servidor**, porque la spec deja ese control al cliente.
  Bitácora con `via` (web, mcp, asistente, automatización) y `token_id` mediante un contextvar, sin tocar los servicios.
  Inyección de prompts desde mensajes de la bandeja: privilegio mínimo, datos externos marcados como datos y confirmación obligatoria para enviar o exportar tras leer contenido externo.
- **Asistente interno** (precios verificados en la página oficial el 2026-10-29): Haiku 5.5 a US$0.10/0.50 por millón de tokens de entrada/salida (prompts de hasta 100k), Sonnet 5.5 a US$2/10.
  Consulta típica de 3 pasos: ~US$0.004 con Haiku, ~US$0.04-0.07 con Sonnet (estimación del agente). Haiku por defecto, Sonnet para tareas de varios pasos; medir calidad con 20-30 tareas reales antes de fijarlo.
- **Diferenciador**: HubSpot, Salesforce, Twenty, Attio, Zoho y Pipedrive ya exponen MCP con OAuth por usuario, pero casi todos dan CRUD genérico.
  Acciones de dominio con reglas probadas (`ventas.cancelar` respeta entregas vigentes) y bitácora con actor IA casi nadie las tiene.
- **Condición**: no abrir escrituras de dinero a agentes antes de que gardenia use los módulos y la suite corra entera en Postgres (los agentes concurren más que las personas).

Horas: núcleo ~14-20 h, MCP + OAuth ~18-28 h, acciones de los 11 módulos ~40-50 h, asistente ~18-26 h, bitácora/confirmaciones/límites ~12-18 h.

## 5. Motor de flujos propio

([04](04-motor-flujos.md))

- **Clon de n8n con editor visual: no.** ~700-1,200 h la primera versión; lo caro no es el motor sino el editor (~150-290 h), el catálogo de conectores (~120-300 h para 20-30) y un mantenimiento que no termina (~15-30 h/mes).
  Además, ejecutar expresiones de usuarios exige sandbox.
- **`djangom.automatizaciones`: sí, por rebanadas.** Reglas "cuando pase X en el CRM / cada cierto tiempo / al llegar un mensaje → haz Y", con las acciones del registro, paso de IA, esperas de días y aprobación humana; configurables por formulario; los flujos complejos en Python, escritos por nosotros.
  Regla de contención: sin canvas, sin ramas arbitrarias en la UI, sin conectores de terceros dentro del motor.
  Así lo hicieron Twenty, Odoo, SuiteCRM y HubSpot: reglas y formularios con una puerta de escape a código.
- **n8n/Windmill se quedan** para integraciones externas y bots, en el VPS del cliente.
  Ninguno se puede incrustar ni revender: n8n (Sustainable Use; OEM ~US$50 mil al año según terceros), Windmill CE (prohíbe revender y envolver), Activepieces (núcleo MIT, pero embed y multi-tenant son comerciales, desde ~US$36 mil al año según el fabricante).
- **Base de ejecución**: el framework de tareas de Django 6 define tareas pero no trae worker de producción (doc oficial, citada por dos agentes).
  Procrastinate (MIT, solo Postgres, integración con Django) cubre cola, reintentos, cron y trabajos a futuro; DBOS (MIT) da flujos Python durables pero su integración con Django no está probada.
  La misma decisión sirve a la cola de salida de la bandeja, a las automatizaciones y al asistente.

Horas: ~150-220 h completo según el agente; con `djangom.acciones` ya hecho, el registro y las ~10 acciones iniciales (~35-50 h en su cálculo) se reducen a adaptarlas, así que aquí se cuenta **~120-180 h**.
Corte útil: eventos de modelo + cron + 6 acciones + historial, ~50-70 h.

## 6. Arquitectura de conjunto y stack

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

| Pieza | Tecnología | Por qué | Alternativa descartada |
|---|---|---|---|
| Bandeja y canales | Django + htmx + SSE, dentro de cada CRM | Una base, mismos permisos, contactos y bitácora; sin segundo servidor | Fork de Chatwoot (Rails, licencia partida, rebase eterno) |
| Clientes de API de canales | `httpx` propio por canal | El contrato de Meta cambia cada trimestre; 150 líneas con pruebas se actualizan en una tarde | `pywa`, `python-telegram-bot` (GPL), `heyoo` (abandonada) |
| Correo | `django-anymail` + Resend inbound | Normaliza proveedores; sin OAuth al inicio | Gmail API de entrada (CASA) |
| Tareas en segundo plano | Procrastinate (o DBOS tras spike) | Solo Postgres, sin Redis | Celery (broker extra), Temporal/Hatchet/Kestra (servicio pesado por cliente) |
| Tiempo real | SSE + `LISTEN/NOTIFY` | Sin Redis ni Channels; el agente envía por POST | Django Channels |
| Agente de IA | Registro propio + SDK MCP oficial + `django-oauth-toolkit` | Lo difícil (permisos por fila, confirmación, bitácora) hay que escribirlo igual | `django-mcp-server`, OpenAPI→MCP |
| IA | API de Anthropic, Haiku 5.5 por defecto | Costo bajo verificado | — |
| Automatizaciones | Motor propio por formularios + Python | Lo que pasa dentro del CRM | Clon de n8n, Activepieces incrustado |
| Integraciones externas | n8n/Windmill en el VPS del cliente | Catálogo y bots ya probados | Escribir conectores dentro del motor |

## 7. Fases

Orden por dependencia y valor; cada fase deja algo usable.

| Fase | Contenido | Horas | Depende de |
|---|---|---|---|
| 0 | Spike Procrastinate/DBOS con Django; tramitar Business Verification y App Review de Hatch (la espera corre sola) | ~10-14 h | — |
| 1 | `djangom.acciones` núcleo + CLI + acciones de lectura de 2 módulos | ~20 h | — |
| 2 | Bandeja núcleo + push + núcleo Meta sin Embedded Signup + WhatsApp, en gardenia | ~92-126 h | 0 |
| 3 | Automatizaciones, corte útil (eventos, cron, 6 acciones, historial) | ~50-70 h | 1, 2 |
| 4 | MCP + OAuth en solo lectura; luego escrituras con confirmación y bitácora IA | ~40-56 h | 1, gardenia en uso |
| 5 | Correo A, Instagram, Messenger, Embedded Signup, Telegram | ~74-106 h | 2 |
| 6 | Asistente interno, resto de acciones, automatizaciones completas (IA, esperas, aprobaciones, UI) | ~110-174 h | 3, 4 |
| **Total** | | **~396-566 h** | |

Primer corte vendible (fases 0-2 más acciones de lectura): ~120-160 h.
Las cifras de las fases salen de los anexos; las horas de los agentes son estimaciones propias sin medición previa en este repo.

## 8. Estimación total y costos

| Concepto | Horas | Costo único | Costo mensual |
|---|---|---|---|
| Bandeja + 5 canales | ~172-240 h | US$0 (Meta, verificación y Tech Provider son gratis) | Mensajes de WhatsApp a cargo del cliente; Resend US$0-20 |
| Agente de IA | ~100-140 h | US$0 | API de Anthropic según uso (~US$12 por 3,000 consultas con Haiku) |
| Automatizaciones | ~120-180 h | US$0 | Un worker en el mismo VPS |
| Spike de tareas | ~4-6 h | US$0 | — |
| **Total** | **~396-566 h** | **US$0** | **~US$0-35 por cliente + mensajes** |

Referencia de un dev humano solo, aparte y etiquetada: ~2-2.5 veces esas horas (estimación de los agentes, sin medir).
Comparación: el clon de n8n por sí solo costaría ~700-1,200 h y entregaría menos que todo lo anterior junto.

## 9. Decisiones abiertas

1. **Primer consumidor.** Recomendación: gardenia, que ya va a consumir djangoM, tiene el conector de WhatsApp y obliga a resolver coexistencia; cimejal como segundo.
2. **App de Hatch como Tech Provider de Meta.** Recomendación: tramitarla ya; es gratis, la espera no consume horas y es la única vía para coexistencia (gardenia, Lahud).
3. **Backend de tareas.** Recomendación: Procrastinate por defecto; DBOS solo si el spike muestra que integra limpio con Django.
4. **Orden de construcción.** Recomendación: acciones (lectura) y bandeja con WhatsApp primero; automatizaciones después; escrituras de dinero por agentes al final.
5. **Licencias de n8n y Windmill por escrito** (pendiente heredado de la prueba del 2026-10-28): escribir a license@n8n.io y sales@windmill.dev antes de venderlos dentro de un esquema nuevo.
6. **Destino de `chatwootM`.** Decidido el 2026-10-29: el documento vive en djangoM y la carpeta se borra al empezar la capa (pasos en [`../plataforma.md`](../plataforma.md)).

7. **Incubación.** Si estos módulos entran en incubación como los de dominio o nacen en el primer CRM y suben después (decisión `incubacion-plataforma`).

### Preguntas para clientes

- gardenia y Lahud: ¿el número que usan hoy en la app WhatsApp Business debe seguir funcionando en el teléfono (coexistencia) o puede pasar solo a la API?
- Lahud: ¿la asignación por ramo es por equipo fijo o por reglas sobre la póliza?
- Cualquiera que pida correo en la bandeja: ¿basta una dirección de atención dedicada o necesitan ver su buzón completo?

## 10. No verificado

- Tarifas de WhatsApp para México (solo en el CSV oficial), coexistencia en México y tiempos reales de App Review.
- Firma `X-Hub-Signature-256` y etiqueta `HUMAN_AGENT` de Messenger en páginas oficiales.
- Precio vigente de CASA, Premium de Telegram Business y el proyecto "Interno" de Google como vía sin verificación.
- Changelog y licencia de `django-oauth-toolkit` 3.4; integración de DBOS con Django; plan de ChatGPT que da acceso a conectores MCP.
- Todas las horas son estimaciones, no mediciones.

## 11. Fuentes

Agrupadas y con fecha de consulta en cada anexo.
Verificadas de nuevo en la fuente oficial el 2026-10-29 para este documento:

- [Precios de Claude](https://platform.claude.com/docs/en/about-claude/pricing): Haiku 5.5 US$0.10/0.50, Sonnet 5.5 US$2/10 por millón de tokens.
- [Precios de WhatsApp](https://developers.facebook.com/docs/whatsapp/pricing): cobro de servicio desde el mensaje 1,001 y utility en ventana cobrado, desde 2026-10-01; marketing de México al alza.
- [Especificación MCP](https://modelcontextprotocol.io/specification/latest): versión 2026-07-28, peticiones sin estado.
- [Embedded Signup](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/overview): v2 y v3 deprecados el 2026-10-15.
