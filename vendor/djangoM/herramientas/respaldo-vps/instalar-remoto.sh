#!/usr/bin/env bash
# Parte de instalar.sh que corre en la VPS, como root: instalar.sh la copia con lo demas y la ejecuta. Idempotente.
#   instalar-remoto.sh <cliente> <carpeta-con-los-archivos>
set -Eeuo pipefail

CLIENTE="$1"
ORIGEN="$2"
CONF=/etc/respaldo-vps

for b in docker age rclone curl systemctl; do
  command -v "$b" >/dev/null 2>&1 || { echo "falta $b en la VPS: instalarlo antes (ver README)" >&2; exit 1; }
done

id -u respaldo >/dev/null 2>&1 ||
  useradd --system --user-group --home-dir /var/lib/respaldo-vps --no-create-home --shell /usr/sbin/nologin respaldo
if getent group docker >/dev/null; then usermod -aG docker respaldo; fi

install -d -m 755 /usr/local/lib/respaldo-vps
install -m 755 "$ORIGEN/respaldar.sh" /usr/local/lib/respaldo-vps/respaldar.sh

install -d -m 750 -o respaldo -g respaldo "$CONF"
install -m 600 -o respaldo -g respaldo "$ORIGEN/$CLIENTE.env" "$CONF/$CLIENTE.env"
if [ -f "$ORIGEN/$CLIENTE.rclone.conf" ]; then
  install -m 600 -o respaldo -g respaldo "$ORIGEN/$CLIENTE.rclone.conf" "$CONF/$CLIENTE.rclone.conf"
fi

install -m 644 "$ORIGEN/respaldo@.service" "$ORIGEN/respaldo@.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now "respaldo@$CLIENTE.timer"

# La config se lee como datos (NOMBRE=valor, comillas opcionales), igual que en respaldar.sh: aqui corre como root.
IMAGEN=$(sed -n 's/^[[:space:]]*RESPALDO_IMAGEN=//p' "$CONF/$CLIENTE.env" | tail -1 | sed -e 's/[[:space:]]*$//' \
  -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/")
IMAGEN="${IMAGEN:-postgres:17}"
docker pull "$IMAGEN"

echo "--- primera corrida de respaldo@$CLIENTE"
rc=0
systemctl start "respaldo@$CLIENTE.service" || rc=$?
journalctl -u "respaldo@$CLIENTE.service" -n 25 --no-pager || true
systemctl list-timers "respaldo@$CLIENTE.timer" --no-pager || true
exit "$rc"
