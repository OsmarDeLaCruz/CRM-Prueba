#!/usr/bin/env bash
# Instala (o actualiza) el respaldo nocturno de un cliente en su VPS, desde la Mac. Plan: docs/respaldos.md.
#
#   instalar.sh <cliente> <host-ssh>
#
# Lee ~/.config/hatch-respaldos/<cliente>.env (o HATCH_RESPALDOS_DIR) y, si existe, <cliente>.rclone.conf. Copia el
# script, la config (600) y las unidades de systemd, habilita el timer, jala la imagen de Postgres, corre una primera
# vez y muestra el resultado. Se puede repetir: deja la VPS igual y sale con el codigo de la primera corrida.
#
# El usuario de ssh tiene que ser root o poder usar `sudo -n`. RESPALDO_SSH y RESPALDO_SCP cambian los comandos
# (las pruebas ponen unos falsos).
set -Eeuo pipefail
umask 077

uso() { echo "uso: instalar.sh <cliente> <host-ssh>" >&2; exit 2; }
[ "$#" -eq 2 ] || uso
CLIENTE="$1"
HOST="$2"
case $CLIENTE in
  "" | [!A-Za-z0-9]* | *[!A-Za-z0-9_-]*) echo "cliente invalido: solo letras, numeros, guion y guion bajo" >&2; exit 2 ;;
esac

AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIR="${HATCH_RESPALDOS_DIR:-$HOME/.config/hatch-respaldos}"
SSH="${RESPALDO_SSH:-ssh}"
SCP="${RESPALDO_SCP:-scp}"

ENV="$DIR/$CLIENTE.env"
RCLONE="$DIR/$CLIENTE.rclone.conf"
[ -f "$ENV" ] || { echo "no existe $ENV (partir de ejemplo.env)" >&2; exit 2; }
permisos() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
for f in "$ENV" "$RCLONE"; do
  [ ! -f "$f" ] || case $(permisos "$f") in 600 | 400) ;; *) echo "$f debe tener permisos 600" >&2; exit 2 ;; esac
done
if grep -q 'AGE-SECRET-KEY' "$ENV"; then echo "$ENV trae una llave secreta de age: la VPS solo recibe la publica" >&2; exit 2; fi
if [ -f "$RCLONE" ] && ! grep -q "^RCLONE_CONFIG=.*$CLIENTE.rclone.conf" "$ENV"; then
  echo "existe $RCLONE pero $ENV no dice RCLONE_CONFIG=/etc/respaldo-vps/$CLIENTE.rclone.conf" >&2
  exit 2
fi

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp "$AQUI/respaldar.sh" "$AQUI/instalar-remoto.sh" "$AQUI/respaldo@.service" "$AQUI/respaldo@.timer" "$STAGE/"
cp "$ENV" "$STAGE/$CLIENTE.env"
if [ -f "$RCLONE" ]; then cp "$RCLONE" "$STAGE/$CLIENTE.rclone.conf"; fi
chmod 600 "$STAGE/$CLIENTE.env" "$STAGE"/*.rclone.conf 2>/dev/null || true

DESTINO=$($SSH "$HOST" 'mktemp -d')
case $DESTINO in /*) ;; *) echo "la VPS no devolvio una carpeta temporal: '$DESTINO'" >&2; exit 1 ;; esac
trap '$SSH "$HOST" "rm -rf $DESTINO" || true; rm -rf "$STAGE"' EXIT

$SCP -p -q "$STAGE"/* "$HOST:$DESTINO/"
REMOTO="bash $DESTINO/instalar-remoto.sh $CLIENTE $DESTINO"
$SSH "$HOST" "if [ \"\$(id -u)\" = 0 ]; then $REMOTO; else sudo -n $REMOTO; fi"
