#!/bin/sh
# Mide el techo de cada módulo, uno por uno, y junta el resumen en resultados/resumen-<etiqueta>.txt.
#   herramientas/carga/todos.sh <etiqueta> [modulos separados por coma]
# Supone el stack arriba y la base sembrada con todos los módulos. Variables de correr.sh (RAMPA, TECHO_MAX…).
set -u
cd "$(dirname "$0")"
etiqueta=$1
modulos=${2:-contactos,catalogo,inventario,ventas,pagos,compras,embudo,actividades,adjuntos,hoja,importar,exportar,automatizaciones}
resumen="resultados/resumen-${etiqueta}.txt"
mkdir -p resultados
: > "$resumen"
for m in $(echo "$modulos" | tr ',' ' '); do
    echo "== $m" | tee -a "$resumen"
    ./correr.sh "$m" techo "$etiqueta" > "resultados/${m}-techo-${etiqueta}.log" 2>&1 < /dev/null
    grep -E "^techo|^app:|^db:|^redis:|^pantalla|^[a-z].* [0-9]+ +[0-9]+ +[0-9]+ +[0-9]+" "resultados/${m}-techo-${etiqueta}.log" \
        | head -12 | tee -a "$resumen"
    sleep 20  # que el stack se calme entre módulos
done
