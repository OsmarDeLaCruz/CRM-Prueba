# Rendimiento con volumen

Cuántos usuarios simultáneos aguanta cada módulo de djangoM con datos de uso real, y qué recursos pide.
Medido el 2026-10-31 con el banco de [`herramientas/carga`](../herramientas/carga/README.md).

## Método

- **Datos**: siembra a escala 1, unos 3 años de una empresa mediana. Son 20 mil contactos, 5 mil productos, 30 mil ventas con sus pagos, 89 mil ejecuciones de automatizaciones y la bitácora de todo. La base pesa 690 MB.
- **Usuarios**: 500 cuentas (50 jefes, 450 vendedores con permisos por dueño).
  Cada usuario virtual de k6 recorre el día de trabajo de una persona en ese módulo: listados, filtros, búsquedas, detalle, altas, ediciones, PDF y exportes.
  Entre acción y acción hay una pausa de 3 a 8 s.
- **Techo**: k6 sube de 1 a 250 usuarios (VPS) o a 600 (Mac) en 8 minutos.
  El techo es el mayor número de usuarios activos en una ventana de 15 s cuyo p95 de páginas siguió por debajo de 1 s.
  Las cifras se mueven unos ±30 usuarios entre corridas por el ruido del VPS, que comparte el núcleo con otros servicios.
- **Servidor**: gunicorn gthread, 2 workers × 8 hilos, pool de psycopg con una conexión por hilo, Redis para caché y sesiones, Postgres 17.
- **VPS** (hatch-vps, Hostinger, AMD EPYC 7543P): app, Postgres y Redis fijos en **un solo núcleo**, con 1 GB para la app, 1 GB para la base y 64 MB para Redis; k6 en el otro núcleo.
  Ese núcleo es unas 3 veces más lento que uno del M1 en Python puro.
- **Mac** (M1, sin fijar núcleos): el mismo gunicorn, Postgres local y k6 en la misma máquina.
  Sirve para ver el costo del código sin el límite de CPU del VPS.

## Resultados por módulo

Usuarios simultáneos con p95 < 1 s.
«VPS antes» es la primera corrida con datos reales (r1); «VPS después» es r4, con todo lo de esta tanda; ventas se repitió (r5) con el formulario arreglado.

| Módulo | VPS antes | VPS después | Mac después | Lo que lo limita ahora |
|---|---|---|---|---|
| contactos | 107 | 91 | 377 | CPU de Python al pintar el listado |
| catálogo | 52 | 80 | 300 | lista de precios con formularios por renglón |
| inventario | 53 | 67 | 316 | exporte de existencias |
| ventas | 41 | 58 | 276 | búsqueda y «con saldo» del listado (el formulario con 20 mil clientes se arregló después de r4: con él eran 35) |
| pagos | 0 | 18 | 105 | antigüedad de saldos sin paginar (3,400 filas, 2.4 MB); paginada después de medir: 49 KB y 52 ms en local |
| compras | 110 | 104 | 403 | formularios de orden y recepción |
| embudo | 35 | 47 | 176 | indicadores (74 ms en local) |
| actividades | 83 | 100 | 229 | agenda |
| adjuntos | 136 | 179 | 283 | descargas |
| hoja | 0 | 25 | 243 | tamaño de la página (135 KB por petición) |
| importar | 23 | 29 | 124 | vista previa y confirmación de 500 filas (una consulta por fila para el RFC único) |
| exportar | 45 | 48 | 75 | exportes pesados dentro de la petición: bajo el GIL frenan a todo su worker |
| automatizaciones | 32 | 249 | 340 | — |

En el Mac la primera corrida no sirve de «antes»: los PDF mataban al worker (seguridad de fork de macOS, ver `local.sh`).
El escenario de exportar es el peor caso a propósito: cada usuario baja un exporte por vuelta.

Memoria: con los arreglos, ningún OOM en r4.
El contenedor de la app llegó a 634 MB en exportar y a 752 MB en automatizaciones (2 workers); la base no pasó de 470 MB.

## Lo que se arregló

Costo de una petición, en local y sin carga.

| Pantalla | Antes | Después | Causa |
|---|---|---|---|
| autocompletar de contactos | 1.8 s | 5 ms | sin índice de texto; JOIN + DISTINCT con personas |
| bandeja de cobranza | 220 ms | 40 ms | sumaba los pagos de 22 mil ventas por subconsulta en cada consulta |
| búsqueda de la hoja | 465 ms | 38 ms | normalizaba 20 mil filas por petición |
| indicadores del embudo | 290 ms | 74 ms | subconsulta correlacionada en la bitácora |
| formulario de venta | 600 ms, 1.1 MB | 25 ms, 46 KB | `<select>` con todos los clientes |
| historial de automatizaciones | 46 ms | 6 ms | sin índice para el orden |
| exporte de ventas | 7.7 s, 220 MB | 5.8 s, 52 MB | estilo por celda; queryset entero en memoria |

Y lo que solo salió con carga:

- **500 al agotarse el pool**: 4 conexiones para 8 hilos.
  `DB_POOL_MAX` sale ahora de `GUNICORN_THREADS`.
- **OOM del worker**: varios PDF de WeasyPrint (unos 175 MB cada uno) y Excel grandes a la vez en los 8 hilos.
  `EXPORTAR_SIMULTANEOS` (2 por proceso), reciclado con `GUNICORN_MAX_REQUESTS` y `MALLOC_ARENA_MAX=2`.
- **Permisos y sesiones**: en caché compartida (Redis) en vez de consultarlos en cada petición.

El detalle por módulo está en el [CHANGELOG](../CHANGELOG.md).

## Qué falta para 500 usuarios por módulo

Con pausas de 3 a 8 s, 500 usuarios piden unas 90 páginas por segundo.
Un núcleo del VPS da 20 a 40, porque cada página cuesta de 30 a 60 ms de CPU de Python (plantilla, ORM y driver).
Puliendo el código no se cierra esa distancia de 3x: lo que queda es pintar HTML.

Cuatro palancas, que se combinan:

1. **Más núcleos**. Sin medir todavía: la CPU de la app es el cuello y la base va holgada (15-40 % en casi todos los módulos), así que se espera que crezca casi en proporción a los núcleos, con un worker por núcleo. El Mac, con más CPU, aguanta de 3 a 4 veces lo del VPS.
2. **Medir con el uso real**. En un CRM una persona lee, escribe y habla por teléfono entre clic y clic: 15 a 30 s es más realista que 3 a 8 s.
   Con 20 s, la misma capacidad sirve a unas 3 veces más usuarios.
3. **Sacar los exportes grandes de la petición**: armarlos en un trabajo de fondo (procrastinate ya está en el extra de automatizaciones) y avisar al terminar. Dentro de la petición, un Excel de 20 mil filas ocupa el GIL de su worker varios segundos y frena todo lo demás.
4. **Reescribir lo que más pesa**: pintar las tablas grandes sin el motor de plantillas (2.2x más rápido, medido en contactos). La antigüedad de saldos ya se paginó (de 2.4 MB a 49 KB).
