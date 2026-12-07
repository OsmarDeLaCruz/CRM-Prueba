# Pruebas de punta a punta

Decisión del usuario, 2026-11-25: **todo módulo de djangoM se prueba de punta a punta antes de llegar a un cliente.**
Las pruebas con dobles, fixtures y `runtests.py` siguen siendo la base, pero no cuentan como prueba de punta a punta.

## Qué cuenta como punta a punta

Una prueba es de punta a punta cuando recorre el camino completo que vería el usuario, con las tres piezas reales:

| Pieza | Real quiere decir | No cuenta |
|---|---|---|
| Base | Postgres, como en producción | SQLite en memoria (no ve `FOR UPDATE`, `pg_advisory` ni el índice trigrama) |
| Navegador | Chromium por Playwright o `janus browser`, con el JS ejecutándose y `errors list` vacío | Leer el HTML que devuelve el servidor |
| Proveedor | La API del servicio con una cuenta de prueba (Meta, Twilio, Resend, Telegram, IA por llave) | Un doble del SDK o un payload copiado de la documentación |

Cada recorrido arranca donde arranca la persona (pantalla, mensaje que llega del proveedor, webhook) y termina donde ella ve el resultado (pantalla, mensaje en su teléfono, correo en su buzón).
Los webhooks de proveedor llegan a un despliegue con HTTPS público (la preview en hatch-vps), no a un túnel.
La IA se prueba con la llave de API del proveedor, como ya se hizo el 2026-11-01; los conectores hospedados de claude.ai y ChatGPT no son objetivo.

## Cuándo

- Un módulo sale de incubación solo con su recorrido de punta a punta en verde y anotado abajo.
- Un CRM no se entrega con un módulo de djangoM que no tenga su recorrido, aunque toda la suite esté en verde.
- Un cambio que toca el camino con el proveedor (firma, envío, acuses, reintentos) repite el recorrido de ese canal.

## Qué falta por módulo

Lo que sigue salió de las tandas del 2026-11-04 y del `PROJECT_STATUS.md`: todo está escrito contra la documentación de cada proveedor y nunca habló con él.

| Módulo | Recorrido mínimo | Lo que hay que confirmar con el proveedor |
|---|---|---|
| `canal_whatsapp` + `meta` | Número de prueba de Cloud API: entrante con texto y medio, respuesta en la ventana, plantilla fuera de ella, acuses enviado → entregado → leído | Firma del webhook, sincronización de plantillas, códigos de error reales, duplicado si se pierde el acuse |
| `canal_instagram` | Cuenta profesional de prueba: DM con medio, comentario con respuesta privada, mención | Qué secreto firma el webhook de Instagram Login, renovación del token de 60 días |
| `canal_messenger` | Página de prueba: texto, medio, eco, mensaje fuera de 24 h con `HUMAN_AGENT` | El literal `HUMAN_AGENT`, `metadata` dentro de `message` y el tope de 2000 caracteres (sin doc confirmada) |
| `canal_correo` | Dominio de prueba en Resend: correo entrante, respuesta en el mismo hilo, rebote | `Message-ID`, `Idempotency-Key` y la semántica de `authentication` (si no llega como dice la doc, todo correo cae a revisión) |
| `canal_sms` | Cuenta de prueba de Twilio: entrante, respuesta, STOP, tope diario | Los códigos de error de Twilio, escritos de memoria |
| `canal_telegram` | Bot de prueba: texto, medio, webhook con `secret_token` | Descarga de medios y límites de la Bot API |
| `canal_web` | Widget en un sitio de prueba con otro origen | Safari y Firefox, además de Chromium; tasa con caché compartida entre workers |
| `bandeja` | Conversación que entra por un canal real, se asigna, se contesta y la ve otra persona sin recargar (SSE y sondeo) | Web Push en un teléfono real |
| `sinconexion` | Instalar la PWA en un iPhone, capturar sin señal y subir al volver | Safari en iPhone real, Background Sync, fotos HEIC y orientación EXIF |
| Módulos con dinero o candados (`pagos`, `pos`, `folios`, `uuid_fiscal`, `produccion`) | Flujo completo en pantalla sobre Postgres, con dos sesiones a la vez donde aplique | Ningún proveedor; la pieza real es Postgres |
| Módulos con interfaz | Recorrido en navegador de cada pantalla con su interacción (ya es regla en `AGENTS.md`) | Ninguno |
| `despliegue` (`respaldar_base`) | Coolify de prueba con un bucket R2 propio: respaldo antes de `migrate`, respaldo nocturno, `/fail` al romper la contraseña de la base, restauración en la Mac | Llave de R2 sin permiso de borrar, Healthchecks real, imagen construida con `age` |
| `herramientas/respaldo-vps` | Piloto en una VPS real con una base de Supabase por el pooler en modo sesión: timer de systemd, docker, subida, restauración en la Mac con conteos, inicio de sesión y RLS que niega lo que debe | Rol mínimo de Supabase, bloqueo de objetos de B2 (o Drive), alarma de Healthchecks al apagar el timer |
| `exportar` y `documentos` | Clic real en «Exportar a Excel» y «Descargar PDF» en un listado y en un documento sobre Postgres, abrir el archivo; mandar el PDF por correo | Resend: adjunto con nombre acentuado y tamaño máximo |
| `web` (contraseña temporal) | En un CRM con htmx y una campanita o sondeo en su marco: entrar con una contraseña temporal, escribir la nueva sin que la página se recargue, cambiarla y volver al `next` | Ninguno; htmx 1.x y Safari |
| IA (agente, asistente, chatbot, paso `ia`, MCP) | Hecho el 2026-11-01 con Haiku 5.5 y Sonnet 5.5, 10 de 10 | Catálogo grande con herramientas estrictas (puede dar 400) |

## Cómo se corre

- Las cuentas de prueba y credenciales las da el usuario; nunca entran al repo.
  Van en el `.env` de la preview o en `DJANGOM["BANDEJA_CREDENCIALES"]` de un settings local fuera de git.
- Los scripts de prueba real viven en `.agents/pruebas-reales/` (local): `prueba_real.py` para la IA y `mcp_claude.py` para MCP.
  Cada canal suma el suyo ahí, con el docstring diciendo qué cuenta necesita y cómo correrlo.
- Cada recorrido que se pueda automatizar sin proveedor (Postgres y navegador) entra a la suite con `DJANGOM_PG` y `DJANGOM_NAVEGADOR=1`, y lo corre el CI.
- Lo que dependa del proveedor se corre a mano contra la preview y se anota en la tabla de abajo.

## Registro

Una fila por recorrido corrido, en verde o no.

| Fecha | Módulo | Commit | Contra qué | Resultado | Notas |
|---|---|---|---|---|---|
| 2026-11-01 | IA (agente, asistente, chatbot, paso `ia`) | — | API de Anthropic, Haiku 5.5 y Sonnet 5.5 | 10 de 10 | `prueba_real.py` |
| 2026-11-01 | MCP | — | SDK oficial y Claude real, en local | OAuth, alcance, 428 y nombres `__` en verde | `mcp_claude.py` |
| 2026-11-27 | `web`, página de cambio de contraseña | `contrasena-bucle` | Chromium con Playwright, htmx 2 real (el de coebsa) y el JS de `djangom.ui`, en SQLite | Antes del arreglo, 174 recargas en 2.5 s con htmx y una por cada 1.5 s con fetch; después, una carga y se puede escribir | La de htmx no entra a la suite (djangoM no trae htmx); falta el recorrido en un CRM con el cambio de contraseña completo |
| 2026-11-26 | Respaldos, capas 1 y 2 | `version-0.15` | Postgres 17, `age` y rclone reales en la Mac; remoto en un directorio, Healthchecks local | Parcial: respaldar y restaurar cuadran conteos | No cuenta como punta a punta: faltan VPS, docker, systemd, bucket y Healthchecks reales |
