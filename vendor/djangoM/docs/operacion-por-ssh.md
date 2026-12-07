# Operar un CRM por SSH

Un agente opera un CRM de djangoM en su servidor desde la terminal: consultas y arreglos de datos en masa.
Siempre por una de dos puertas, con compuertas distintas (detalle en «Qué compuertas aplican»):
las acciones (`manage.py accion`) y los arreglos (`manage.py arreglo`).
Simula por default; escribir pide `--de-verdad`.

Parchar código no entra aquí: sigue por commit y redeploy.
Nunca se edita dentro del servidor ni del contenedor.

## Piezas

| Pieza | Dónde | Qué hace |
|---|---|---|
| `cuenta_agente` | `manage.py cuenta_agente --rol <rol> [--nombre agente]` | Crea o actualiza la cuenta de servicio `agente`: sin contraseña utilizable, sin superusuario ni staff, con un solo rol |
| `accion` | `manage.py accion catalogo\|esquema\|ejecutar` | Las acciones del catálogo por la vía `cli`, que cuenta como agente |
| `Arreglo` | `djangom.acciones.arreglos.Arreglo` | Base de los comandos de arreglo en masa del CRM |
| `arreglo` | `manage.py arreglo <comando> [args]` | Puerta que solo corre comandos que heredan de `Arreglo` |
| `djangom_estado` | `manage.py djangom_estado` | Versión de djangom y migraciones pendientes, solo lectura |
| `crm` | `herramientas/crm` en este repo | Envoltorio local: arma la llamada por SSH y rechaza todo lo demás |

## Montarlo en un CRM

1. Subir el CRM a una versión de djangom con estas piezas.
2. Darle al agente un rol propio, acotado a lo que va a tocar (no `admin`), registrado en el CRM con `permisos.registrar_rol`.
3. Crear la cuenta en el servidor, una sola vez:
   `manage.py cuenta_agente --rol agente_operacion`.
   Repetirlo solo cambia el rol; nunca le pone contraseña.
4. Poner `ACCIONES_AGENTES` en el CRM: sin él el alcance queda abierto y `verificar_produccion` lo marca.
   El alcance aplica a cualquier `--usuario` en la vía `cli`, sea persona o cuenta de servicio.
5. Llave SSH: una llave propia para operar, con alias en `~/.ssh/config`:

   ```
   Host demo-crm
       HostName 203.0.113.10
       User deploy
       IdentityFile ~/.ssh/operacion_crm
       IdentitiesOnly yes
   ```

6. Config del envoltorio en `~/Chamba/<cliente>/despliegue/crm.toml` (o `--config`).
   No lleva secretos: el envoltorio rechaza cualquier llave que no conozca.

   ```toml
   # Preview con systemd + gunicorn
   modo = "systemd"
   host = "demo-crm"           # alias de ~/.ssh/config
   ruta = "/srv/crm"            # donde vive manage.py
   entorno = "/srv/crm/entorno" # opcional: archivo KEY=valor que se carga antes (el EnvironmentFile de systemd)
   python = "uv run python"     # opcional; es el default en systemd
   usuario = "agente"           # opcional; default agente
   ```

   ```toml
   # Coolify: contenedor Docker en el VPS
   modo = "coolify"
   host = "vps"
   filtro = "name=crm-web"      # filtro de `docker ps`; Coolify cambia el nombre en cada despliegue
   # contenedor = "crm-web"     # o el nombre exacto, en vez de filtro
   # workdir = "/app"           # opcional: -w de docker exec
   # python = "python"          # opcional; es el default en coolify
   ```

   ```toml
   # Local, para pruebas: corre python manage.py en la ruta, sin SSH
   modo = "local"
   ruta = "/Users/yo/Chamba/cliente/crm"
   python = ".venv/bin/python"
   ```

## Uso

```
crm demo estado
crm demo catalogo
crm demo esquema contactos.actualizar
crm demo ejecutar contactos.actualizar --datos '{"id": 7, "telefono": "3312345678"}'
crm demo ejecutar contactos.actualizar --datos '{"id": 7, "telefono": "3312345678"}' --de-verdad --clave tel-7
crm demo arreglo --lista
crm demo arreglo normalizar_telefonos
crm demo arreglo normalizar_telefonos --de-verdad --respaldo Respaldos/demo/2026-11-15 --clave tel-2026-11-15
crm --mostrar demo arreglo normalizar_telefonos   # imprime el comando y no lo corre
```

`herramientas/crm` corre con `uv run --script` (pide Python 3.11 o más por `tomllib`; el `python3` de macOS es 3.9).
Conviene un enlace en el PATH: `ln -s ~/Chamba/djangoM/herramientas/crm ~/.local/bin/crm`.

Cada corrida deja una línea en `~/Chamba/<cliente>/.agents/operaciones.log`: fecha, orden, `simular`/`de-verdad`/`lectura` y código de salida.
No guarda los datos de la orden, que pueden llevar datos personales; esos quedan en `Ejecucion`, dentro del CRM.

Órdenes permitidas: `catalogo`, `esquema`, `ejecutar`, `arreglo`, `estado`.
Se rechaza todo lo demás, con código 2 y sin conectar: `shell`, `dbshell`, `migrate`, `flush`, `loaddata` y cualquier orden libre.
`--usuario` lo pone siempre el envoltorio, desde la config; pasarlo a mano es un rechazo.
El comando remoto se arma con `shlex.quote` en cada pieza, sin shell local.

## Arreglos en masa

Un arreglo es un management command del CRM, versionado en su repo, que hereda de `Arreglo`:

```python
from djangom.acciones.arreglos import Arreglo
from crm.contactos.models import Contacto


class Command(Arreglo):
    help = "Quita espacios de los teléfonos."
    permiso = "contactos.editar"  # obligatorio: sin él la clase no carga
    externo = False  # True si manda correo, llama por HTTP o encola trabajos: entonces no se simula

    def argumentos(self, parser):
        parser.add_argument("--solo-activos", action="store_true")

    def filas(self, solo_activos, **opciones):
        filas = Contacto.objects.filter(telefono__contains=" ")
        return filas.filter(activo=True) if solo_activos else filas

    def aplicar(self, filas, usuario, **opciones):
        cambiadas = 0
        for contacto in filas:
            contacto.telefono = contacto.telefono.replace(" ", "")
            contacto.save(update_fields=["telefono"])
            cambiadas += 1
        return cambiadas
```

- `filas()` es lo pendiente: se cuenta antes y después, y se muestran las primeras (`muestra = 5`, `describir(fila)`).
- Simula por default: todo corre en una transacción que se revierte, así que la simulación dice lo que haría de verdad.
- `--de-verdad` sin DEBUG exige `--respaldo <ruta-o-id>`: la constancia del respaldo previo de la base (regla de respaldos de Chamba), que queda en la bitácora.
- Corre como `--usuario agente` por default, en la vía `cli`.
- Deja una fila en `Ejecucion` con `accion="arreglo.<comando>"`: simulada o `ok`, con argumentos, respaldo, conteos y muestra.
  La `ok` se escribe en la misma transacción que el cambio.
- `--clave`: repetirla con los mismos argumentos no vuelve a aplicar el arreglo; con otros argumentos es un error.
- La lógica del arreglo no pasa por el ejecutor de acciones: el código es del CRM, revisado y versionado.
  Si el arreglo debe respetar reglas de negocio, que llame a los servicios del módulo en vez de escribir directo.
- La simulación solo revierte la base.
  Un arreglo con efectos fuera de ella (correo, HTTP, trabajos encolados) declara `externo = True` y no se simula: se revisa el código y se corre con `--de-verdad`.
  Por si alguno lo olvida, mientras simula el correo va al backend en memoria.
  Procrastinate usa su propia conexión: un trabajo encolado durante una simulación **no** se revierte.
- `--clave` admite hasta 100 caracteres; una más larga se rechaza.
- Las opciones no se abrevian (`--usu` no es `--usuario`), ni en el arreglo ni en el envoltorio.

## Qué compuertas aplican

| Compuerta | `accion ejecutar` | `arreglo` |
|---|---|---|
| Permiso del rol del usuario | Sí, el de la acción | Sí, el `permiso` del arreglo (obligatorio) |
| Usuario es cuenta de servicio | No (cualquier `--usuario`) | Sí; con DEBUG se acepta una persona |
| Alcance de agentes `ACCIONES_AGENTES` (`ver`, `mover`, `negar`, `efectos`) | Sí | No |
| Topes y confirmaciones de `ACCIONES_AGENTES` | Sí | No |
| `solo_personas` | Sí | No |
| Alcance por registro de `permisos` (`registrar_alcance`) | Sí | No, salvo que el arreglo lo aplique en `filas()` |
| Simular por default en el envoltorio | Sí | Sí |
| `--respaldo` obligatorio sin DEBUG | No | Sí |
| Idempotencia por `--clave` | Sí | Sí |
| Fila en `Ejecucion` | Sí | Sí (`arreglo.<comando>`) |

Un arreglo que llama a `acciones.ejecutar` dentro de `aplicar` hace pasar esa llamada por todas las compuertas de la acción, en la vía `cli`.

## Riesgos

- **La llave SSH equivale a root.** Con ella se puede correr `shell` o `dbshell`, que no pasan por ninguna compuerta: ni permisos, ni bitácora, ni confirmaciones.
  La protección real es la disciplina del envoltorio y la cuenta `agente`, no el SSH.
- `manage.py shell` en producción solo en una emergencia y con el visto bueno explícito del usuario.
- La cuenta `agente` se acota con su rol y con `ACCIONES_AGENTES`; nunca se le da `admin` ni superusuario (`cuenta_agente` se los quita).
  Un arreglo no pasa por `ACCIONES_AGENTES`: lo acotan su `permiso` y el rol de la cuenta, así que el rol del agente debe ser chico.
- `crm.toml` no admite valores que empiecen con `-`, y `host`, `contenedor`, `filtro`, `workdir`, `ruta`, `entorno` y `usuario` siguen patrones conservadores (rutas absolutas sin espacios).
- Antes de un arreglo `--de-verdad` en producción: respaldo cifrado en el Drive y su ruta en `--respaldo`.
- Probar primero en un CRM de preview, nunca en uno en producción.
