#!/bin/sh
# Mide un módulo con k6 contra el banco de compose.yml y guarda CPU y memoria de app y db mientras dura.
#
#   herramientas/carga/correr.sh <modulo> [sostenido|techo] [etiqueta]
#
# Antes: docker compose -f herramientas/carga/compose.yml up -d --build
#        docker compose -f herramientas/carga/compose.yml exec app python manage.py sembrar_carga --modulos <modulo>
# Variables que pasan a k6: VUS (500), DURACION (5m), PAUSA_MIN (3), PAUSA_MAX (8), RAMPA (15m), TECHO_MAX (5000).
# Resultado: resultados/<modulo>-<modo>-<etiqueta>.json (k6) y .recursos.csv (docker stats cada 2 s).
set -eu
cd "$(dirname "$0")"
modulo=$1
modo=${2:-sostenido}
etiqueta=${3:-local}
mkdir -p resultados
recursos="resultados/${modulo}-${modo}-${etiqueta}.recursos.csv"

echo "segundo,contenedor,cpu,memoria" > "$recursos"
(
    t=0
    while :; do
        docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' djangom-carga-app-1 djangom-carga-db-1 \
            | sed "s/^/$t,/" >> "$recursos" 2>/dev/null || true
        t=$((t + 2))
        sleep 2
    done
) &
muestreo=$!
trap 'kill $muestreo 2>/dev/null || true' EXIT INT TERM

docker compose build -q k6
docker compose run --rm --no-deps \
    -e MODO="$modo" -e ETIQUETA="$etiqueta" -e VUS="${VUS:-500}" -e DURACION="${DURACION:-5m}" \
    -e PAUSA_MIN="${PAUSA_MIN:-3}" -e PAUSA_MAX="${PAUSA_MAX:-8}" -e RAMPA="${RAMPA:-15m}" \
    -e TECHO_MAX="${TECHO_MAX:-5000}" \
    k6 run --quiet --out "csv=/resultados/${modulo}-${modo}-${etiqueta}.csv.gz" "/k6/${modulo}.js" || true

kill $muestreo 2>/dev/null || true
docker compose run --rm --no-deps --entrypoint cat k6 "/resultados/${modulo}-${modo}-${etiqueta}.json" \
    > "resultados/${modulo}-${modo}-${etiqueta}.json" 2>/dev/null || true
docker compose run --rm --no-deps --entrypoint cat k6 "/resultados/${modulo}-${modo}-${etiqueta}.csv.gz" \
    > "resultados/${modulo}-${modo}-${etiqueta}.csv.gz" 2>/dev/null || true
python3 "$(pwd)/por_pantalla.py" "resultados/${modulo}-${modo}-${etiqueta}.csv.gz" || true
python3 - "$recursos" <<'PY'
import csv, re, sys
def mb(v):
    n, u = re.match(r"([\d.]+)\s*(\w+)", v).groups()
    return float(n) * {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[u]
filas = list(csv.DictReader(open(sys.argv[1])))
for nombre in ("app", "db"):
    f = [r for r in filas if f"-{nombre}-" in r["contenedor"]]
    if not f:
        continue
    cpu = [float(r["cpu"].rstrip("%")) for r in f]
    mem = [mb(r["memoria"].split("/")[0]) for r in f]
    print(f"{nombre}: CPU media {sum(cpu)/len(cpu):.0f} %  max {max(cpu):.0f} %  memoria max {max(mem):.0f} MB")
PY
