# Banco de carga

Mide cada módulo de djangoM por separado, con volumen de uso real y usuarios simultáneos, sobre un presupuesto fijo: la app (gunicorn), Postgres y Redis comparten un solo núcleo y unos 2 GB.
Resultados y lectura en [`docs/rendimiento.md`](../../docs/rendimiento.md).

## Piezas

- `proyecto/`: un CRM sin marca con los 13 módulos y los settings de producción de `djangom.despliegue`.
- `proyecto/carga/siembra/<modulo>.py`: volumen de una empresa mediana tras unos 3 años, con `bulk_create` y los invariantes de cada módulo (existencias igual al libro, folios, saldos, bitácora).
- `k6/<modulo>.js`: el día de trabajo de una persona en ese módulo, con pausas de 3 a 8 s entre acciones; `k6/comun.js` tiene la sesión por usuario, el calentamiento y los modos.
- `compose.yml`: app, db y redis en `CPU_NUCLEO`; k6 en `CPU_K6`, otro núcleo.
- `correr.sh <modulo> [sostenido|techo] [etiqueta]`: una corrida con CPU y memoria de cada contenedor.
- `por_pantalla.py`: el techo por ventanas de 15 s (usuarios activos antes de que el p95 pase de 500 ms y de 1 s) y el desglose por pantalla.
- `todos.sh <etiqueta>`: los 13 módulos uno tras otro, con resumen en `resultados/resumen-<etiqueta>.txt`.
- `local.sh`: banco chico con SQLite y gunicorn, para validar una siembra y su escenario sin Docker.

## Correr

```sh
cd herramientas/carga
docker compose up -d --build
APP_MEM=3g docker compose up -d app        # la siembra completa pide más memoria que la medición
docker compose exec app python manage.py sembrar_carga --modulos contactos,catalogo,ventas,compras,inventario,pagos,embudo,actividades,adjuntos,hoja,importar,exportar,automatizaciones
docker compose up -d app                   # de vuelta a 1 GB
./correr.sh contactos techo local          # o ./todos.sh local
```

En un VPS, el trabajo largo va con `systemd-run` (`systemd-run --unit=djangom-carga --collect -E CPU_NUCLEO=1 -E CPU_K6=0 --working-directory=$PWD ./todos.sh vps`).
Con `nohup` o `setsid` desde una sesión SSH, k6 moría al cerrarse la sesión y las corridas salían vacías.

### En hatch-vps (lo que se aprendió el 2026-10-31)

El banco se montó en `/srv/djangom-carga` de hatch-vps (Hostinger, EPYC 7543P, 2 vCPU, 7.8 GB) y se desmontó al terminar; ahí viven también los contenedores `juntas-*`, `crm.service` y caddy, que no se tocan.
- Subirlo: `git archive HEAD` a una carpeta temporal y `rsync -az --delete` a `/srv/djangom-carga`, excluyendo `herramientas/carga/resultados/` y los `*.sh` de corrida de la raíz; luego `CPU_NUCLEO=1 CPU_K6=0 docker compose build app k6`, `up -d app` y `ANALYZE` en la base.
- Esperar una corrida con sondeos cortos (un `ssh` cada 2 min con `ServerAliveInterval`): un solo `ssh` que espera horas se cae con código 255, y una falla de `ssh` no significa que la corrida terminó.
- k6 lleva `mem_limit` y sus datos en `SharedArray`: con 600 usuarios y cada uno parseando su JSON llegó a 4.2 GB y provocó un OOM de todo el VPS.
- Un `pkill -f` cuyo patrón aparece en la propia línea de `ssh` mata la sesión: usar `[x]` en el patrón.
- Desmontar: `docker compose down -v`, borrar las imágenes `djangom-carga-*` y las bases que se bajaron solo para el banco, y `/srv/djangom-carga`.
- El núcleo del VPS es unas 3 veces más lento que uno del M1 en Python: las cifras del Mac no se trasladan.

Variables: `VUS`, `DURACION`, `PAUSA_MIN`, `PAUSA_MAX`, `RAMPA`, `TECHO_MAX`, `CALENTAMIENTO`, `GUNICORN_WORKERS`, `GUNICORN_THREADS`, `DB_POOL_MAX`, `REDIS_URL`, `APP_MEM`.
