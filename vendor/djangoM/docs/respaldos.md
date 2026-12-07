# Respaldos automáticos de las bases de clientes

Decidido el 2026-11-25, tras una deliberación de cinco asesores y la respuesta del usuario.
Construido en 0.15.0 (2026-11-26): la capa 1 en [`herramientas/respaldo-vps/`](../herramientas/respaldo-vps/README.md) y la capa 2 en `respaldar_base`; falta el piloto en una VPS real.
La regla vigente (respaldo manual, gpg simétrico y Drive) sigue mandando hasta que esto esté probado.

## Las dos capas

Dos capas separadas a propósito: distinto código, distintas credenciales y, de preferencia, distinto proveedor.
Si una falla en silencio, queda la otra.

| Capa | Cubre | Cuándo corre | Destino |
|---|---|---|---|
| 1. Script en la VPS de cada cliente | Todos los clientes con base en producción, con o sin Django | Cada noche | Bucket B2 con bloqueo de objetos (decidido el 2026-11-26) |
| 2. `respaldar_base` de djangoM | Solo los proyectos Django (cimejal, gardenia, Creativo) | Antes de cada `migrate` y cada noche | R2, el que djangoM ya espera |

Lo que se descartó y por qué:

- **"Solo las tablas, para que pese poco".** Un `pg_dump` completo de estas bases pesa megas. Sin esquema, RLS, `auth`, secuencias, funciones y `pg_cron`, el volcado no restaura un sistema: restaura filas sueltas.
- **Solo dentro de Django.** La mayoría de los datos reales vive en Supabase y varios proyectos no son Django (2romano, babyland, Nussen). Además, un respaldo dentro de la app se cae junto con ella.
- **Runner central.** Junta en un solo servidor las credenciales de todos los clientes. Con el script en cada VPS, cada servidor solo tiene las de su propio cliente. El usuario aceptó instalarlo en cada VPS.

## Capa 1: script en la VPS de cada cliente

**Qué respalda**

- `pg_dump -Fc` completo de la base del cliente: los esquemas propios, `auth`, roles y las tareas de `pg_cron`.
- Un manifiesto con la versión de Postgres, las extensiones, el tamaño, el hash y los conteos tomados en la misma instantánea que el volcado.
- Los archivos van aparte (Supabase Storage, R2, volúmenes de la VPS), sin propagar borrados, como tar cifrado con `age`: completo cada `RESPALDO_ARCHIVOS_COMPLETO_DIAS` días e incremental el resto (0.15.1).
  La retención del bucket tiene que guardar al menos dos ciclos de completos: un incremental sin su completo no se restaura.
  Supabase no respalda Storage.

**Cómo corre**

- `pg_dump` dentro de una imagen `postgres:17` fija, para no depender de la versión instalada en cada VPS. Tiene que ser igual o más nueva que la del servidor.
- Base en Supabase: por el pooler en modo sesión, porque la conexión directa pide IPv6.
- Base en un contenedor: por la red local de la VPS, sin abrir Postgres a internet.
- El rol tiene que leer todos los esquemas y saltarse RLS, o `pg_dump` falla. En Supabase se averigua en el piloto qué rol mínimo sirve.
- Un timer de systemd por VPS.
  Se instala con un solo script de despliegue desde la Mac y un archivo de configuración por cliente.

**Cifrado**

- `age` con llave pública: la VPS cifra, pero no puede descifrar.
- La llave privada vive en la Mac, más una copia fuera de línea.
- La frase simétrica de la regla vigente nunca va a un servidor: quien lo comprometa descifraría todo el histórico.

**Destino** (decidido por el usuario el 2026-11-26: B2 con bloqueo de objetos)

- Recomendado: bucket B2 con bloqueo de objetos.
  Cada cliente lleva su propia llave, limitada a su carpeta y sin permiso de borrar.
- La retención la pone una regla del bucket, no el script. Propuesta inicial: 30 diarios y 12 mensuales, ajustable por contrato.
- Drive por rclone obliga a dejar en el servidor un token con acceso a todo el Drive del usuario, y con permiso de borrar los respaldos.

**Monitoreo**

- Un check de Healthchecks por cliente, todos en el mismo tablero.
- El ping se manda solo después de subir el respaldo y verificar su tamaño y su hash.
- Hay alarma si falta el ping, si el respaldo falla o si el tamaño cae de golpe.
- Se da por bueno cuando apagar el timer y romper una contraseña producen alertas reales.

**Cobertura** (inventario del 2026-11-25)

| Proyecto | Dónde vive la base | VPS | Pendiente |
|---|---|---|---|
| 2romano | Supabase | Sí (n8n, correo, panel) | Confirmar el plan de Supabase |
| babyland | Supabase, con Storage | Sí (`babyland-vps`, n8n) | Confirmar el plan de Supabase |
| Nussen | Supabase Pro, archivos en R2 | Cotizada para n8n; en el repo no hay evidencia de que exista | Confirmar la VPS |
| cimejal | Supabase Pro, con Storage | Sí (Coolify) | Respaldo de Storage, que hoy no existe |
| gardenia | Postgres en contenedor de Coolify | Sí | — |
| omnia | Postgres de n8n y Chatwoot en Coolify | Sí | Guardar aparte la clave de cifrado de n8n |
| Creativo | Sin desplegar | Por contratar | Entra al desplegar |
| comedores | Supabase | — | Fuera hasta que sea cliente completo |

Las demos de hatch-vps no se respaldan: llevan datos ficticios.
Si alguna base de Supabase está en el plan gratis, hoy no tiene ningún respaldo, y es lo primero que hay que atender.

## Capa 2: `respaldar_base` de djangoM

Lo que le da valor propio es **respaldar antes de cada migración**.
Hoy esos respaldos se sacan a mano antes de cada despliegue.
El respaldo nocturno queda como segunda copia de la capa 1.

Así como está, el módulo no sirve ni como segunda capa.
Arreglos obligatorios:

1. **Cifrar antes de subir.** Hoy [`respaldo.py`](../src/djangom/despliegue/respaldo.py) sube el volcado en claro.
   Cifrar con `age` y llave pública, y agregar `age` al [Dockerfile de la plantilla](../src/djangom/despliegue/plantillas/Dockerfile).
2. **Quitar el borrado.** `rotar` ([`respaldo.py:99`](../src/djangom/despliegue/respaldo.py#L99)) borra con la credencial de la app, así que quien comprometa la app borra los respaldos.
   La retención pasa a una regla del bucket, y la llave de la app no puede borrar.
3. **Sacar la restauración de prueba del servidor de producción.** `probar_restauracion` ([`respaldo.py:133`](../src/djangom/despliegue/respaldo.py#L133)) crea una base temporal en el servidor de producción, pide CREATEDB y solo compara el número de tablas.
   Se cambia por `pg_restore --list` antes de cifrar, que valida el archivo sin restaurarlo.
   La restauración de verdad se hace en la Mac.
4. **Exigir un bucket propio.** Sin el storage `respaldos`, el comando cae a `default`, que es el bucket de archivos de la app (en cimejal, Supabase Storage: el mismo proveedor que la base).
   Debe fallar si no existe `respaldos`.
5. **Avisar.** Un ping de Healthchecks al terminar bien, en el mismo tablero que la capa 1.
6. **Respaldar antes de migrar.** En el `entrypoint.sh` de la plantilla, antes de `migrate`: si `migrate --check` dice que hay migraciones pendientes, respaldar primero.
   Hecho en 0.15.0 como `respaldar_base --antes-de-migrar`, que llaman el entrypoint y `desplegar.sh` (VPS sin Coolify).
   Propuesta, por confirmar en la sesión: si el respaldo falla, no se migra y el despliegue se detiene.
7. **Revisar que corra.** No hay evidencia en los repos de que esté programado en ningún proyecto: la tarea programada de Coolify vive en su panel.
   Se revisa en cada Coolify al instalar la versión nueva.

Los CRM ya desplegados copiaron la plantilla vieja, porque `djangom_desplegar_plantillas` no sobrescribe.
Su Dockerfile y su `entrypoint.sh` no traen age ni el respaldo previo, y ninguno tiene el storage `respaldos`.
Al subir la versión nueva a cada uno: recopiar esos dos archivos a mano, crear el bucket y las variables `RESPALDO_S3_*`, `RESPALDO_AGE_DESTINATARIOS` y `RESPALDO_PING_URL`, y revisar la tarea programada en su Coolify.
Con el `entrypoint.sh` nuevo y sin el storage, el despliegue se detiene al migrar; el primer despliegue puede saltarlo con `RESPALDO_ANTES_DE_MIGRAR=0`.

Al terminar, actualizar la fila de `djangom.despliegue` en [`PROJECT_STATUS.md`](../PROJECT_STATUS.md), que hoy dice "con restauración de prueba".

## Restauración

- Una restauración por rotación desde la Mac, que es la única con la llave privada, para que cada base se pruebe al menos una vez al mes. Lleva su propio monitor.
- Lo difícil es Supabase fuera de Supabase sin superusuario: esquemas gestionados, Vault y extensiones.
  Por eso va primero un piloto con una sola base, y no se sigue hasta que restaure, el inicio de sesión funcione y RLS niegue lo que debe.
- Falta un procedimiento de recuperación para lo que no viaja en el volcado: la `SECRET_KEY` de Django, las variables de Coolify, la configuración de Auth y la clave de cifrado de n8n.
- El respaldo manual no se retira hasta que pasen dos semanas sin fallos y todas las bases se hayan restaurado al menos una vez.

## Lo que cambia en las reglas

La regla "Respaldo de la base en el Drive del usuario" de `~/Chamba/AGENTS.md` dice gpg simétrico con la frase del llavero y subida a Drive.
Cuando las capas estén probadas, esa regla se reescribe: cifrado con llave pública y el destino que se decida.

## Abierto

- ~~Destino de la capa 1~~: B2 con bloqueo de objetos (decisión del usuario, 2026-11-26).
- ~~Cifrado de los archivos~~: tar cifrado con `age` por corrida, completo semanal e incremental diario (decisión del usuario, 2026-11-26).
- Planes de Supabase de 2romano y babyland.
- Si Nussen ya tiene la VPS contratada.
- Si los contratos permiten que Hatch guarde copias de los datos.
- Tamaño de los buckets de archivos, y cuánta pérdida tolera cada cliente: con respaldo diario se puede perder hasta un día.
- Dónde vive el script de la capa 1.
  Propuesta: `herramientas/respaldo-vps/` en djangoM, porque ahí ya vive la operación por SSH.

## Estimado

~2-3 h en total: la capa 2 ~30-45 min con sus pruebas, y la capa 1 con el piloto Supabase ~1-2 h.

La deliberación completa está en `~/Chamba/.agents/deliberaciones/2026-11-25-1710-una-agencia-de-software-chica-mantiene-u/` (local, fuera de git).
