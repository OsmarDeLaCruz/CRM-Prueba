"""Lectura de una corrida de k6 (salida --out csv): techo por ventanas de 15 s y desglose por pantalla.

    python3 por_pantalla.py resultados/<modulo>-<modo>-<etiqueta>.csv.gz

Techo: los usuarios activos de la última ventana antes de la primera con p95 de páginas por encima de 500 ms (y de
1 s). El p95 acumulado de k6 tarda en reaccionar y sobreestima. Lo del calentamiento no cuenta.
"""

import csv
import gzip
import sys
from collections import Counter, defaultdict
from urllib.parse import parse_qsl

VENTANA = 15  # segundos
MINIMO = 20  # peticiones para que una ventana cuente


def percentil(valores, p):
    valores = sorted(valores)
    return valores[min(len(valores) - 1, int(len(valores) * p))] if valores else 0


tiempos, codigos = defaultdict(list), defaultdict(Counter)
ventanas, vus = defaultdict(list), defaultdict(int)
with gzip.open(sys.argv[1], "rt") as f:
    for fila in csv.DictReader(f):
        metrica, t = fila["metric_name"], int(float(fila["timestamp"]))
        if metrica == "vus":
            vus[t // VENTANA] = max(vus[t // VENTANA], int(float(fila["metric_value"])))
            continue
        if metrica != "http_req_duration" or fila.get("scenario") == "calentamiento":
            continue
        etiquetas = dict(parse_qsl(fila.get("extra_tags") or ""))
        nombre = etiquetas.get("nombre") or fila.get("name") or "?"
        valor = float(fila["metric_value"])
        tiempos[nombre].append(valor)
        if etiquetas.get("tipo") == "pagina":
            ventanas[t // VENTANA].append(valor)
        if not fila["status"].startswith(("2", "3")):
            codigos[nombre][fila["status"]] += 1

serie = [(v, vus[v], percentil(ventanas[v], 0.95), len(ventanas[v]) / VENTANA) for v in sorted(ventanas)]
serie = [s for s in serie if len(ventanas[s[0]]) >= MINIMO]
for limite in (500, 1000):
    techo, rps = 0, 0
    for _, usuarios, p95, por_segundo in serie:
        if p95 > limite:
            break
        techo, rps = max(techo, usuarios), max(rps, por_segundo)
    print(f"techo p95<{limite} ms: {techo} usuarios ({rps:.0f} req/s de páginas)")

print(f"\n{'pantalla':30} {'peticiones':>10} {'p50':>7} {'p95':>7} {'p99':>7}  no 2xx/3xx")
for nombre, v in sorted(tiempos.items(), key=lambda x: -percentil(x[1], 0.95)):
    malos = " ".join(f"{c}x{n}" for c, n in codigos[nombre].items())
    print(
        f"{nombre[:30]:30} {len(v):10} {percentil(v, 0.5):7.0f} {percentil(v, 0.95):7.0f} {percentil(v, 0.99):7.0f}  {malos}"
    )
