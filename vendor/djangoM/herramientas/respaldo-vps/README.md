# respaldo-vps

Respaldo nocturno de la base de un cliente, cifrado en la VPS y restaurable solo desde la Mac.
Es la capa 1 de [`docs/respaldos.md`](../../docs/respaldos.md); ahí está el porqué de cada decisión.

## Qué hace

- [`respaldar.sh`](respaldar.sh) corre en la VPS cada noche.
  Saca un `pg_dump -Fc` consistente (dentro de `postgres:17`), lo valida con `pg_restore --list`, lo cifra con `age` y llaves públicas, lo sube con `rclone` y verifica tamaño y hash en el destino.
  Escribe un manifiesto `.json` al lado (versión de Postgres, extensiones, conteos por tabla, hashes) y avisa a Healthchecks.
  Los archivos (`RESPALDO_ARCHIVOS`) y los volúmenes (`RESPALDO_VOLUMENES`) también van cifrados con las mismas llaves; ver [Archivos](#archivos).
  Nunca borra nada remoto: la retención es del bucket.
- [`respaldo@.service`](respaldo@.service) y [`respaldo@.timer`](respaldo@.timer) lo programan con systemd.
  Una instancia por cliente (`respaldo@<cliente>`), así una VPS con dos bases lleva dos timers sin pisarse.
  Corre como el usuario `respaldo`, con el sistema de archivos en solo lectura, sin capacidades y con `Persistent=true` y un retardo al azar de hasta 45 min.
- [`instalar.sh`](instalar.sh) (Mac) deja todo en la VPS; [`instalar-remoto.sh`](instalar-remoto.sh) es la mitad que corre allá.
- [`restaurar.sh`](restaurar.sh) (Mac) baja un respaldo, lo verifica, lo restaura en una base local nueva y compara los conteos.

## Dónde vive cada cosa

| Qué | Dónde | Secreto |
|---|---|---|
| Plantilla de config | [`ejemplo.env`](ejemplo.env), en git | no |
| Config real de un cliente | Mac: `~/.config/hatch-respaldos/<cliente>.env`, `chmod 600`, fuera de git | sí (contraseña de Postgres) |
| `rclone.conf` de la VPS (opcional) | Mac: `~/.config/hatch-respaldos/<cliente>.rclone.conf`, `chmod 600` | sí (llave que lista, lee y escribe, sin permiso de borrar: `respaldar.sh` relee lo subido para verificarlo) |
| Llave privada de age | Mac: `~/.config/hatch-respaldos/llave-age.txt`, `chmod 600`, más una copia fuera de línea | sí |
| Config en la VPS | `/etc/respaldo-vps/<cliente>.env` (600, del usuario `respaldo`) | sí |

La VPS solo recibe la llave pública.
`instalar.sh` rechaza una config que traiga una `AGE-SECRET-KEY`.
La config se lee como datos, no como shell: una línea `NOMBRE=valor`, con comillas opcionales que se quitan sin expandir nada (un `$` en una contraseña llega tal cual).

## La llave age

```bash
mkdir -p ~/.config/hatch-respaldos && chmod 700 ~/.config/hatch-respaldos
age-keygen -o ~/.config/hatch-respaldos/llave-age.txt
chmod 600 ~/.config/hatch-respaldos/llave-age.txt
```

`age-keygen` imprime la llave pública (`age1...`): va en `RESPALDO_AGE_LLAVES` de cada config.
Sin la privada nadie descifra los respaldos, ni siquiera quien comprometa la VPS: guardar una copia fuera de línea.
Se pueden poner varias llaves públicas separadas por espacio (la de la Mac y una de recuperación).

## Instalar

Requisitos en la VPS: `docker`, `age`, `rclone`, `curl` y `systemd`; acceso por ssh como root o con `sudo -n`.

```bash
cp ejemplo.env ~/.config/hatch-respaldos/<cliente>.env
chmod 600 ~/.config/hatch-respaldos/<cliente>.env
# editar: base, conexión, llave pública, destino y URL de Healthchecks
./instalar.sh <cliente> <host-ssh>
```

Copia el script, la config (600) y las unidades, crea el usuario `respaldo` si falta, habilita el timer, jala la imagen de Postgres, corre una primera vez y muestra el resultado del journal.
Se puede repetir para actualizar el script o la config; sale con el código de la primera corrida.
El usuario `respaldo` entra al grupo `docker`, que equivale a root en esa VPS: por eso solo sirve a este fin y la unidad lo encierra.

## Archivos

`RESPALDO_ARCHIVOS` son pares `nombre=origen` (un origen de `rclone`: Supabase Storage por S3, R2, una carpeta).
Cada corrida con cambios deja en `<remoto>/archivos/<nombre>/` una pieza de tres objetos:

- `<base>-<AAAAMMDDTHHMMSSZ>-completo.tar.age`: todo el origen, si no hay un completo de los últimos `RESPALDO_ARCHIVOS_COMPLETO_DIAS` días (7 por defecto).
- `<base>-<AAAAMMDDTHHMMSSZ>-incremental.tar.age`: lo modificado desde la última pieza subida de ese par, con una hora de margen por diferencias de reloj (un archivo puede repetirse en dos incrementales; no se pierde).
  Un incremental sin cambios no sube nada, cuenta como corrida buena y no mueve el estado, para que la cadena no tenga huecos.
- `<...>.rutas.age`: la lista de rutas con su tamaño, cifrada con las mismas llaves, porque los nombres de archivo pueden llevar datos personales («contrato-juan-perez.pdf»).
  Va aparte y no dentro del tar para que `restaurar.sh` la compare con el tar sin depender de él.
- `<...>.json`, en claro y subido al final: tipo, `creado`, `desde`, cuántos archivos, y tamaño y `sha256` del tar y de la lista; ningún nombre de archivo.

El estado de cada par (`archivos-<nombre>.completo` y `.ultima` en `RESPALDO_ESTADO`) solo avanza si la subida y su verificación de tamaño y hash salieron bien: una corrida fallida hace que la siguiente vuelva a traer los mismos cambios.
Borrar ese estado fuerza un completo, y también lo fuerza un `.ultima` en el futuro.
El incremental filtra con `rclone --max-age`, que mira la fecha de modificación que reporta el origen: un archivo que llegue con una fecha vieja (una copia que la conserva, una subida que fija `mtime`) no entra hasta el siguiente completo.
**Los borrados no viajan**: un archivo borrado en el origen sigue en los completos e incrementales anteriores, y una restauración lo trae de vuelta.
Las copias en claro que dejaron versiones anteriores a la 0.15.1 en `<remoto>/archivos/<nombre>/` se borran a mano del bucket.

Espacio: antes de bajar, `respaldar.sh` mide con `rclone size` lo que va a bajar y exige en el disco de `RESPALDO_ESTADO` el doble de eso más un poco (el árbol en claro y su tar cifrado conviven un momento); si no cabe, falla con `/fail` y el motivo.
El día del completo es el que manda: hace falta un poco más del doble del bucket entero.
El árbol en claro solo vive en `tmp.<pid>` dentro de `RESPALDO_ESTADO` y se borra al cifrarlo, al fallar, con `SIGTERM`/`SIGINT`/`SIGHUP` y, tras un `SIGKILL`, al arrancar la siguiente corrida.

La retención la pone el bucket: B2 con bloqueo de objetos (object lock) y una regla de ciclo de vida que guarde al menos dos ciclos de completos, para que cada incremental conserve su completo.

## Restaurar

```bash
./restaurar.sh <cliente>                       # el último respaldo, en una base local nueva
./restaurar.sh <cliente> --respaldo cliente-20261126T030000Z --borrar
```

Pasos: baja el `.dump.age` y su `.json`; tamaño y `sha256` contra el manifiesto; descifra con la llave privada; `sha256` del volcado; `createdb` y `pg_restore`; compara el conteo de cada tabla del manifiesto.
Sale distinto de 0 si algo no cuadra, y entonces deja la base local para revisarla.
`--borrar` la tira al terminar bien, para la rotación mensual.
El remoto se lee con el `rclone` de la Mac (una llave de lectura; `RESTAURAR_RCLONE_CONFIG` para otro archivo).
Los clientes de Postgres locales tienen que ser 17 o más nuevos (`brew install postgresql@17`).
`--tolerar-errores` deja pasar los avisos de `pg_restore` por roles y extensiones de Supabase que no existen en local; los conteos siguen mandando.
Con esa opción, una tabla del manifiesto que no llegó a crearse se lista aparte y no tumba la comparación solo si es de un esquema gestionado por Supabase que no viaja a un Postgres común; una que existe con otro conteo falla igual, y una que falta de cualquier otro esquema (`public`, el de la app) también.
Esos esquemas son `RESTAURAR_ESQUEMAS_TOLERADOS` (en el entorno o en el `.env` del cliente, separados por espacio o coma); por defecto `auth storage realtime supabase_functions supabase_migrations graphql graphql_public vault pgsodium net extensions cron pgbouncer`.

Archivos:

```bash
./restaurar.sh <cliente> --archivos storage                                   # al último respaldo
./restaurar.sh <cliente> --archivos storage --hasta 20261120T030000Z --destino ~/restaura-storage
```

Toma el último completo válido hasta `--hasta` y los incrementales que le siguen hasta ese momento; verifica cada parte contra su manifiesto (tamaño y `sha256` del tar y de su lista de rutas, y que el tar traiga justo esas rutas y tamaños), la descifra y la extrae en orden en una carpeta nueva (`--destino`, o `./restaura_archivos_<base>_<nombre>_<marca>`).
Rechaza rutas absolutas, `..` y enlaces, y extrae con permisos saneados (archivos 0644, carpetas 0755, sin setuid).
Una pieza rota (manifiesto truncado, un tar que no cuadra) no se puede borrar con el bloqueo de objetos de B2: se salta con un aviso en stderr, porque la corrida siguiente volvió a traer sus cambios.
Solo se salta si la cadena sigue completa: el `desde` de cada incremental usado tiene que ser igual o anterior al `creado` de la pieza válida previa menos la hora de margen; si queda un hueco, falla.
Si las piezas rotas son las últimas, ninguna posterior las cubre: el árbol se deja en `--destino`, pero llega solo hasta la última pieza válida y `restaurar.sh` sale con 6 diciendo hasta cuándo.
Al final el árbol tiene que traer las rutas de todas las listas usadas con el tamaño de la más reciente; si algo no cuadra sale con 1 y deja la carpeta para revisarla.
Falla cerrado, sin saltar la pieza, si una ruta choca al extraer: en un volumen APFS que no distingue mayúsculas (`Foto.jpg` y `foto.jpg` del origen se pisan y la comparación final no cuadra) o con una ruta que en el origen fue archivo y luego carpeta.
Para esos casos se restaura en un volumen que distinga mayúsculas (una imagen de disco APFS «sensible a mayúsculas» creada con Utilidad de Discos o `hdiutil create -fs "Case-sensitive APFS"`) y, si el choque es archivo contra carpeta, con `--hasta` antes del cambio y luego el resto en otra carpeta.
Necesita `age`, `rclone` y `python3`, no Postgres.

## Pruebas

`uv run python runtests.py tests.test_respaldo_vps tests.test_respaldo_vps_archivos`.
Necesitan `age`, `rclone`, `shellcheck` y un Postgres 17 (`DJANGOM_PG`); sin ellos se saltan con el motivo.
`respaldar.sh` y `restaurar.sh` corren de verdad; `instalar.sh` con `ssh` y `scp` falsos (`RESPALDO_SSH`, `RESPALDO_SCP`).
`systemd-analyze verify` se salta donde no existe (macOS).
La prueba de falta de espacio usa un `df` falso al frente del `PATH`; no hay variable de prueba en `respaldar.sh`.

## Pendiente

- Piloto con una base de Supabase: qué rol mínimo sirve para `pg_dump`, y que la restauración fuera de Supabase deje el inicio de sesión funcionando y RLS negando lo que debe.
- Crear el bucket de B2 con bloqueo de objetos y su regla de retención por cliente (decidido: B2; falta montarlo).
- El incremental se basa en la fecha de modificación que da el origen (`--max-age`; ver [Archivos](#archivos)): probarlo con Supabase Storage y B2 de verdad.
- Probar `instalar.sh` y las unidades en una VPS real: nunca se corrieron contra systemd ni docker de verdad.
- Los volúmenes de Docker (`RESPALDO_VOLUMENES`) son de root: el usuario `respaldo` no los lee; hay que darles un permiso de lectura o dejar esos respaldos fuera hasta el piloto.
- Monitor propio de la restauración por rotación y el calendario mensual.
- Apagar el timer y romper una contraseña tienen que producir alertas reales antes de dar la capa por buena.
