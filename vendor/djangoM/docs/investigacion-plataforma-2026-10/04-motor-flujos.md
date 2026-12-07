# Motor de flujos propio: que tan complejo es y que conviene

Consulta: 29 de octubre de 2026.
Horas siempre en trabajo conjunto (dev + agente), formato `~N h`.
Las horas son estimacion propia, no cifras de terceros; las cifras de GitHub salen de la API de GitHub el mismo dia.
Lo que no se pudo verificar esta marcado "no verificado".

## 0. Conclusion corta

1. Un clon de n8n completo (editor visual + catalogo) es un producto, no una tarea: ~700-1,200 h conjuntas la primera version, y el catalogo nunca termina. No conviene.
2. Un motor ligero dentro de djangoM (`djangom.automatizaciones`) con reglas por formulario, acciones de los modulos y un paso de IA es razonable: ~150-220 h completo, con un corte util de ~50-70 h. Conviene.
3. No hay que escribir la ejecucion durable desde cero: Procrastinate (MIT, solo Postgres) cubre cola, reintentos, cron y trabajos a futuro; una tabla propia de ejecuciones cubre esperas de dias y aprobaciones.
4. n8n o Windmill se quedan para integraciones externas y bots, en el VPS del cliente, con la licencia aclarada por escrito.
5. Ningun motor externo se puede incrustar y revender dentro del CRM sin pagar: n8n (Sustainable Use), Windmill CE (prohibe revender y envolver) y Activepieces (el nucleo es MIT, pero embed y multi-tenant son licencia comercial).

## 1. Anatomia de un motor de flujos

Horas = hacerlo nosotros sobre Django, dentro de un CRM por cliente (un solo tenant por despliegue).

| Pieza | Que es en realidad | Complejidad | Horas si lo hacemos | Con pieza libre |
|---|---|---|---|---|
| Disparador webhook | Endpoint firmado + registro del evento + idempotencia por id externo | Baja | ~3-5 h | igual |
| Disparador cron | Tabla de programaciones + tick que encola | Baja-media | ~4-6 h | ~1-2 h con Procrastinate periodic |
| Disparador evento de base (creado, cambio de campo, fecha vencida) | Signals de Django + patron outbox para no perder eventos si cae el proceso; "fecha relativa" necesita barrido periodico | Media | ~8-12 h | no lo da ninguna libreria |
| Reintentos con espera | Politica por accion, contador, error clasificado | Baja | ~4-6 h | ~1 h con Procrastinate |
| Reanudar tras caida | Estado persistido por paso; al reiniciar, retomar pendientes y liberar bloqueos viejos | Media-alta | ~10-15 h | DBOS lo da por diseno (checkpoint en Postgres) |
| Idempotencia | Llave por (regla, evento, paso); `get_or_create` con unicidad | Media | ~4-8 h | DBOS la ofrece; no verificado en esta sesion |
| Espera de dias | Fila con `reanudar_en` + tick; no un sleep en memoria | Media | ~6-10 h | Procrastinate programa trabajos a futuro |
| Aprobacion humana | Estado "esperando", tarea para usuario, boton aprobar/rechazar, caducidad | Media | ~8-12 h | Windmill la trae gratis (URL simple) |
| Colas y concurrencia | `SELECT ... FOR UPDATE SKIP LOCKED`, limites por canal/cliente | Media | ~6-12 h | ~2-4 h con libreria |
| Boveda de credenciales | Cifrado en reposo (Fernet o similar) + rotacion + permisos | Media | ~6-10 h | -- |
| OAuth con refresh | Flujo de consentimiento, almacenar refresh token, renovar con bloqueo para no renovar dos veces | Alta por proveedor | ~12-20 h la primera (Google), ~4-8 h cada proveedor extra | -- |
| Editor visual tipo canvas | React Flow (xyflow, MIT, 38.8 mil estrellas) resuelve el lienzo; lo caro es el formulario de cada nodo, mapeo de datos entre nodos, expresiones, validacion y pruebas por paso | Muy alta | ~80-150 h lienzo + ~40-80 h formularios + ~30-60 h expresiones | no existe pieza libre equivalente que se pueda revender |
| Flujos en codigo (Python) | Una funcion registrada con decorador, pruebas con pytest | Baja | ~10-20 h de andamiaje | Windmill y DBOS son esto |
| Historial de ejecuciones y depuracion | Tabla de ejecucion + pasos + entrada/salida + vista con filtros + reintentar | Media-alta | ~20-35 h | -- |
| Versionado | En codigo: git gratis. En datos (reglas por formulario): version por regla + restaurar | Media | ~10-20 h | -- |
| Multi-tenant | Con un CRM por cliente es casi nulo; en una instancia central, aislamiento de datos, cuotas y credenciales | Baja a alta | ~0-5 h (por cliente) / ~15-30 h (central) | -- |
| Catalogo de conectores | Cada uno: auth, paginacion, errores, limites, pruebas, mantenimiento | Sin fin | ~2-5 h REST con token, ~8-20 h con OAuth o webhooks propios | n8n tiene 308 carpetas de nodos, Activepieces 744 de piezas en GitHub (conteo de directorios, aproximado) |

Referencia de la prueba previa (Windmill, 2026-10-28, [README](/Users/v01/Chamba/research_notes/windmill-vs-n8n/README.md)): un conector REST con token ~1-2 h, Google con OAuth ~1-3 h usando el Hub, WhatsApp Cloud API ~3-5 h. Coincide con las cifras de arriba para el caso Python.

Lo que mas cuesta y menos se ve: el editor (no el motor), el catalogo (no el editor) y el mantenimiento (que no se acaba). El motor durable es lo mas barato si se apoya en una libreria.

## 2. Tres tamanos

### (a) Clon de n8n completo, con editor visual y catalogo

| Parte | Horas |
|---|---|
| Motor durable (disparadores, ejecucion, colas, historial) | ~120-180 h |
| Boveda + OAuth | ~30-50 h |
| Editor visual con formularios por nodo y expresiones | ~150-290 h |
| Multi-tenant, permisos, versionado | ~50-80 h |
| Catalogo inicial de 20-30 conectores | ~120-300 h |
| Pruebas, documentacion, endurecimiento de seguridad | ~80-150 h |
| Total primera version | **~550-1,050 h; redondeo ~700-1,200 h con tropiezos** |

- Riesgo principal: ejecutar codigo y expresiones de usuarios exige aislamiento (sandbox); es un problema de seguridad propio.
- Costo mensual: mantenimiento continuo, estimo ~15-30 h/mes sostenido (conectores que cambian de API, OAuth que caduca).
- Veredicto: no. Se pagaria 700+ h para tener menos que lo que n8n da gratis para uso interno.

### (b) Motor ligero en `djangom.automatizaciones` (recomendado)

Alcance: reglas "cuando pase X / cada cierto tiempo / al llegar un mensaje, haz Y"; acciones de los modulos de djangoM y de los canales de `bandeja`; paso de IA; configurable por formularios; flujos complejos en Python escritos por nosotros.

| Parte | Horas |
|---|---|
| Modelo (Regla, Disparador, Accion, Ejecucion, Paso) y contratos | ~12-18 h |
| Disparadores: eventos de modelo (signals + outbox), cron, mensaje entrante, fecha relativa | ~20-30 h |
| Registro de acciones y ~10 acciones iniciales (crear actividad, cambiar etapa, asignar, enviar plantilla por canal, crear tarea, notificar, webhook saliente, etc.) | ~35-50 h |
| Paso de IA (Claude: clasificar, redactar, extraer; registro de tokens y tope de gasto) | ~12-20 h |
| UI de formularios con htmx (elegir disparador, condiciones, acciones, variables) | ~30-45 h |
| Ejecucion durable ligera (reintentos, espera `reanudar_en`, aprobacion humana) | ~15-25 h |
| Historial y depuracion (lista, detalle por paso, reintentar) | ~12-18 h |
| Pruebas y documentacion | ~15-20 h |
| Total | **~150-220 h** |

- Corte util (rebanada 1): reglas por evento de modelo + cron + 6 acciones + historial simple, sin paso IA ni espera de dias: **~50-70 h**.
- Flujos complejos en Python: un decorador que registra la funcion y reutiliza la misma ejecucion y el mismo historial; ~10-20 h incluidas arriba.
- Mensual: ~3-6 h/mes (estimo) mas el worker.
- Riesgo: crecer hacia un n8n por la puerta de atras. Regla de contencion: sin canvas, sin ramas arbitrarias en la UI, sin conectores de terceros dentro del motor; lo demas se escribe en Python o se hace en n8n.

### (c) Seguir con n8n o Windmill para integraciones externas

| Concepto | Dato |
|---|---|
| Horas por proyecto | Ya es el flujo actual; ~1-5 h por conector nuevo |
| Costo unico | 0 (uso interno) si la licencia lo permite; ver seccion 4 |
| Costo mensual | RAM: n8n ~465 MB, Windmill ~700 MB medidos en el VPS de prueba (README previo) |
| Riesgo | Licencia, versionado de n8n y cache envenenada en Omnia (README previo y contexto) |

(c) no compite con (b): (b) cubre lo que ocurre dentro del CRM; (c) cubre lo que sale a servicios de terceros.

## 3. Piezas libres

Cifras de GitHub (API, 2026-10-29). Licencia leida del archivo LICENSE del repo cuando se indica. "Peso en VPS de 4 GB": solo hay cifra oficial donde se dice; el resto es "no verificado".

| Pieza | Licencia | Estrellas | Ultima version | Autohospedar y llevar dentro de un producto | Peso (4 GB) | Encaje con Django |
|---|---|---|---|---|---|---|
| [Temporal](https://github.com/temporalio/temporal) | MIT | 24.1 mil | v1.32.1 (2026-10-08) | Si, MIT | Servidor + base de datos; Elasticsearch opcional ([guia de terceros](https://www.activepieces.com/blog/temporal-self-hosted-setup-and-costs-2026-guide.md)); sin minimo oficial hallado. Pesado para un solo CRM | SDK de Python; flujos como codigo determinista; mucha ceremonia |
| [Hatchet](https://github.com/hatchet-dev/hatchet) | MIT (leido en LICENSE) | 8.2 mil | v0.114.2 (2026-10-26) | Si | Postgres obligatorio, RabbitMQ opcional ([docs](https://docs.hatchet.run/self-hosting)); sin cifras de memoria | SDK Python; servicio extra a operar |
| [DBOS Transact (Python)](https://github.com/dbos-inc/dbos-transact-py) | MIT (leido en LICENSE) | 1.7 mil | 3.4.0 (2026-10-28) | Si | Es una libreria; guarda estado en Postgres (SQLite por defecto), sin servicio nuevo ([guia](https://docs.dbos.dev/python/programming-guide)) | Buen encaje conceptual: pasos con checkpoint, colas, durable sleep. Guia consultada solo muestra FastAPI; integracion con Django no verificada |
| [Procrastinate](https://github.com/procrastinate-org/procrastinate) | MIT ([docs](https://procrastinate.readthedocs.io/en/stable/)) | 1.4 mil | 3.10.0 (2026-09-23) | Si | Solo Python 3.10+ y Postgres 13+; sin Redis | Tiene integracion con Django; periodicas, reintentos, trabajos a futuro, bloqueos |
| [django-tasks](https://github.com/RealOrangeOne/django-tasks) / framework de tareas de Django 6 | BSD-3 (django-tasks); Django es BSD | 812 | 0.12.0 (2026-02-06) | Si | El framework de Django define y encola tareas pero **no trae worker de produccion**: los backends integrados son solo para desarrollo y pruebas ([doc oficial](https://docs.djangoproject.com/en/6.0/topics/tasks/)) | Nativo; la doc consultada no documenta reintentos ni `run_after`, asi que depende del backend |
| [Celery](https://github.com/celery/celery) + beat | BSD (encabezado del LICENSE; GitHub lo marca NOASSERTION) | 29.1 mil | v5.7.0rc1 (prerelease, 2026-10-18) | Si | Necesita broker (Redis o RabbitMQ) + worker + beat | Muy usado con Django; no es durable ante caidas por si solo; un servicio mas |
| [Inngest](https://github.com/inngest/inngest) | SSPL v1 con licencia futura Apache 2.0 (LICENSE.md) | 6.0 mil | v1.49.0 (2026-10-23) | **Riesgo**: SSPL; la clausula de ofrecer como servicio es delicada. Revisar con abogado antes | No verificado | SDK de Python existe; servidor aparte |
| [Trigger.dev](https://github.com/triggerdotdev/trigger.dev) | Apache 2.0 | 16.7 mil | v4.8.1 (2026-10-23) | Si | No verificado; stack TypeScript con varios contenedores (no confirmado) | Bajo: pensado para TypeScript |
| [Prefect](https://github.com/PrefectHQ/prefect) | Apache 2.0 | 24.1 mil | 3.9.0 (2026-10-21) | Si | Servidor + Postgres; no verificado en cifras | Orientado a pipelines de datos; encaje debil para eventos de CRM |
| [Activepieces](https://github.com/activepieces/activepieces) | MIT fuera de `packages/ee/` y `server/api/src/app/ee`; esas carpetas, licencia comercial (LICENSE leido) | 25.3 mil | 0.92.3-hotfix.2 (2026-10-28) | Parcial: ver seccion 4 | No verificado | Es un servicio Node aparte; se comunica por API/webhook |
| [Kestra](https://github.com/kestra-io/kestra) | Apache 2.0 (LICENSE leido; la edicion Enterprise es aparte) | 30.1 mil | v2.0.7 (2026-10-20) | Si (edicion OSS) | Java; una guia de terceros dice heap por defecto ~3.8 GB en contenedor de 4 GB y recomienda 2 vCPU/4 GB minimo para produccion ([Railway](https://railway.com/deploy/kestra-orchestration), [valebyte](https://valebyte.com/en/guides/installing-kestra-on-a-vps-workflow-orchestration-docker-postgresql-ssl-and-schedules/)). Demasiado pesado | YAML declarativo; encaje debil |
| [Node-RED](https://github.com/node-red/node-red) | Apache 2.0 | 23.8 mil | 5.0.9 (2026-10-21) | Si | No verificado | Editor de flujos listo (lo que mas se parece a un canvas libre), pero es otro stack (Node) y poco durable por defecto |

Lectura:

- Para (b) lo mas barato en infraestructura es Procrastinate (Postgres que ya existe, MIT) o el backend de base de datos de django-tasks si el estandar de Django importa mas que las funciones.
- DBOS es la mejor opcion si se quiere que los flujos complejos en Python sobrevivan caidas sin escribir ese codigo; su integracion con Django hay que probarla (spike ~4-6 h).
- Temporal, Hatchet, Kestra y Prefect son servicios que operar por cliente; para un CRM de PyME es mucho peso.
- Un ejemplo de que lo pesado no siempre vale: Nango dejo Temporal por un planificador propio sobre Postgres porque no usaba la reanudacion de flujos ([resumen](https://www.plushcap.com/content/nango/blog/nango-migrating-from-temporal-to-a-postgres-based-task-orchestrator)); no dice cuantas personas ni meses.
- Contraejemplo de escala: Quo (Temporal sobre Postgres) migro a Cassandra por rendimiento de escritura (nota de busqueda, no leido el articulo). Con el volumen de un CRM de PyME no aplica.

## 4. Licencias: incrustar o revender

Resumen del trabajo previo ([investigacion 2026-10-28](/Users/v01/Chamba/research_notes/windmill-vs-n8n/investigacion-2026-10-28.md)) mas lo nuevo de hoy.

| Producto | Que dice la fuente | Podemos incrustarlo y revenderlo dentro de un CRM? |
|---|---|---|
| n8n | [LICENSE.md](https://github.com/n8n-io/n8n/blob/master/LICENSE.md): Sustainable Use License, uso interno o no comercial; archivos `.ee.` requieren licencia Enterprise. El help center ([articulo](https://support.n8n.io/article/can-i-use-your-license-for-my-use-case)) permite instalarlo en el servidor del cliente; white label y hospedarlo como servicio requieren licencia comercial. Contacto: license@n8n.io | **No** sin licencia. Embed/OEM es de pago; el precio no es publico y la cifra mas repetida es ~US$50,000 al anio, de fuentes de terceros ([NovelVista via busqueda](https://www.novelvista.com/blogs/ai-and-ml/n8n-pricing-2026), foro). Sin confirmar con n8n |
| Windmill | [LICENSE](https://github.com/windmill-labs/windmill/blob/main/LICENSE): AGPLv3 + Apache 2.0 en clientes + propietario para lo `enterprise`. CE gratis para uso interno o por API; revender u ofrecer como servicio administrado, modificar o envolver requiere licencia comercial ([README](https://github.com/windmill-labs/windmill)). White label requiere licencia especial ([doc](https://www.windmill.dev/docs/misc/white_labelling)) | **No** sin acuerdo. Cobrar un servicio de desarrollo sobre una instancia del cliente: no verificado, escribir a sales@windmill.dev |
| Activepieces | [LICENSE](https://github.com/activepieces/activepieces/blob/main/LICENSE): MIT fuera de `packages/ee/` y `packages/server/api/src/app/ee`. [packages/ee/LICENSE](https://github.com/activepieces/activepieces/blob/main/packages/ee/LICENSE): en produccion solo con suscripcion o acuerdo, prohibido copiar, publicar o vender ese codigo | **Con condiciones**: el nucleo MIT si se puede redistribuir, con aviso de copyright. Lo que un SaaS necesita (embed SDK, multi-tenant, white label) vive en la parte comercial. Su propio blog ([embed](https://www.activepieces.com/blog/activepieces-embed-pricing-real-costs-in-2026.md)) cita Embed desde US$36,000 al anio; fuente del fabricante, confirmar en la pagina de precios |
| Node-RED, Kestra OSS, Prefect, Trigger.dev, Temporal, Hatchet, DBOS, Procrastinate | Apache 2.0 o MIT (arriba) | **Si**, con los avisos de licencia |
| Inngest | SSPL + Apache futura | Zona gris; abogado |
| Twenty (para comparar) | AGPLv3 salvo archivos `@license Enterprise` y paquetes MIT ([LICENSE](https://github.com/twentyhq/twenty/blob/main/LICENSE)) | Referencia, no es opcion de motor |

Nota practica: el modelo "un VPS por cliente, instalado por Hatch" es el mas seguro con n8n, y sigue sin ser una autorizacion por escrito. Pendiente heredado: correos a license@n8n.io y sales@windmill.dev.

## 5. Como lo ha hecho otra gente

| Caso | Que hicieron | Fuente | Costo en personas/meses |
|---|---|---|---|
| Twenty (CRM open source, 60 mil estrellas) | Motor propio dentro del CRM: disparadores de registro (crear/actualizar/borrar/upsert), manual, cron y webhook; acciones de registros, correo, HTTP, codigo, ramas, iterador, agente de IA, espera y formularios. Es lo mas cercano a (b) con canvas | [docs](https://docs.twenty.com/getting-started/core-concepts/workflows), [triggers](https://docs.twenty.com/user-guide/workflows/capabilities/workflow-triggers); modulos `workflow-executor`, `workflow-trigger`, `workflow-wait` en el repo | No lo dicen (no encontrado) |
| Odoo | Reglas de automatizacion (Studio): disparadores de valores, correo, tiempo (el planificador revisa cada 240 min por defecto), personalizado y webhook; acciones: actualizar, actividad, correo/SMS/WhatsApp, crear, ejecutar Python, webhook. Mantener codigo Python propio no esta incluido en los planes estandar | [doc 18.0](https://www.odoo.com/documentation/18.0/applications/studio/automated_actions.html) | No lo dicen |
| HubSpot | Workflows por nivel; codigo propio solo en Operations Hub Professional/Enterprise, JavaScript (Python en beta) | [doc](https://developers.hubspot.com/docs/api/workflows/custom-code-actions); precios de terceros, no confiables | No lo dicen |
| EspoCRM | Workflows y BPM (BPMN 2.0, esperas, interaccion de usuario) son de la extension de pago Advanced Pack; el nucleo AGPL no los trae | [docs BPM](https://docs.espocrm.com/administration/bpm/), [Advanced Pack](https://docs.espocrm.com/extensions/advanced-pack/overview/); precio solo por foros (~EUR 300, fecha dudosa) | No lo dicen |
| SuiteCRM | Modulo Workflow (AOW) incluido; corre al guardar o por planificador | [docs](https://docs.suitecrm.com/user/advanced-modules/workflow) | No lo dicen |
| Nango | Dejo Temporal por cola y planificador propios sobre Postgres | [resumen](https://www.plushcap.com/content/nango/blog/nango-migrating-from-temporal-to-a-postgres-based-task-orchestrator) | No lo dice el resumen |
| Un desarrollador individual | Reemplazo un cluster de Temporal con una tabla, una funcion y pg_cron | [articulo](https://andikads.vercel.app/articles/i-replaced-our-temporal-cluster-with-one-postgres-function) (blog personal, opinion) | Sin dato de horas |

Patron comun: los CRMs que trajeron automatizacion la hicieron como reglas y formularios, con una puerta de escape a codigo, y la reservaron para planes superiores (HubSpot, EspoCRM, Odoo). Ninguno publico personas-mes del motor. No hay dato duro; mis horas en la seccion 2 son estimacion propia.

## 6. Recomendacion y tabla final

1. Construir (b), por rebanadas, empezando por la de ~50-70 h cuando `bandeja` ya emita eventos.
2. Base de ejecucion: Procrastinate. Spike de ~4-6 h para decidir entre Procrastinate y DBOS para los flujos Python largos; si DBOS integra bien con Django, usarlo solo para esos flujos.
3. Esperas y aprobaciones: tabla propia con `reanudar_en` y estado; no depender de la libreria para ello.
4. No hacer (a). Si un cliente exige canvas, n8n instalado en su servidor (con licencia aclarada) o Node-RED/Activepieces, no un clon.
5. Mantener (c) para integraciones externas; no migrar lo que corre.
6. Antes de vender n8n o Windmill como parte de un producto: respuesta escrita de license@n8n.io y sales@windmill.dev.

| Punto | Posible | Recomendacion | Costo unico | Costo mensual | Horas |
|---|---|---|---|---|---|
| (a) Clon completo de n8n con editor y catalogo | Si, pero poco rentable | No | Solo horas | ~15-30 h/mes de mantenimiento (est.) | ~700-1,200 h |
| (b) `djangom.automatizaciones` por formularios + Python | Si | **Si, por rebanadas** | Solo horas | ~3-6 h/mes (est.) + worker (~RAM de un proceso Django) | ~150-220 h (corte inicial ~50-70 h) |
| (c) n8n/Windmill para integraciones externas | Con condiciones (licencia) | Si, en el VPS del cliente y con confirmacion escrita | 0 si cumple la licencia; OEM n8n ~US$50,000/anio (tercero, sin confirmar) | RAM ~465 MB (n8n) / ~700 MB (Windmill), medidos | ~1-5 h por conector |
| Procrastinate como base de ejecucion | Si | Si | 0 (MIT) | 0 | ~15-25 h de integracion (ya contado en (b)) |
| DBOS para flujos Python durables | Con condiciones | Probar con spike | 0 (MIT) | 0 | ~4-6 h de spike |
| Temporal / Hatchet / Kestra / Prefect | Si | No: servicio extra por cliente | 0 | Pesado o no verificado | -- |
| Inngest | Con condiciones | No: SSPL | -- | -- | -- |
| Activepieces incrustado | Con condiciones | No por ahora: embed y multi-tenant son de pago | Desde ~US$36,000/anio (fabricante) | -- | -- |
| Node-RED | Si (Apache 2.0) | Solo si un cliente pide canvas | 0 | No verificado | ~15-25 h de integracion (est.) |

## 7. Lo que no se verifico

- Personas-meses de Twenty, Odoo, HubSpot, EspoCRM: no publicados en lo hallado.
- Memoria real de Temporal, Hatchet, Prefect, Trigger.dev, Activepieces y Node-RED en 4 GB: sin cifras oficiales; medirlo requiere prueba en el VPS.
- Integracion de DBOS con Django, y que `run_after` y reintentos existan en el framework de tareas de Django 6 (la pagina consultada no los documenta).
- Precio oficial de n8n Embed, Windmill Pro por varias instancias y Odoo Studio por edicion.
- Texto del articulo de Quo sobre Cassandra (solo resumen de busqueda).
- El conteo de nodos/piezas es de directorios en GitHub, no de catalogo oficial.
- Todas las horas son estimaciones propias, sin medicion formal.
