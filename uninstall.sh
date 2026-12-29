#!/usr/bin/env bash
# BotDactyl uninstaller
set -euo pipefail

PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

[ "$(id -u)" -eq 0 ] || { echo "Запусти от root: sudo bash uninstall.sh [--purge]" >&2; exit 1; }

echo "→ Останавливаю и удаляю сервис botdactyl…"
systemctl disable --now botdactyl 2>/dev/null || true
rm -f /etc/systemd/system/botdactyl.service
systemctl daemon-reload

echo "→ Удаляю файлы приложения /opt/botdactyl…"
rm -rf /opt/botdactyl

if [ -f /etc/caddy/Caddyfile.botdactyl.bak ]; then
  echo "→ Восстанавливаю исходный /etc/caddy/Caddyfile…"
  mv -f /etc/caddy/Caddyfile.botdactyl.bak /etc/caddy/Caddyfile
  systemctl reload caddy 2>/dev/null || true
fi

if [ "$PURGE" -eq 1 ]; then
  echo "→ Удаляю данные и контейнеры /var/lib/botdactyl…"
  rm -rf /var/lib/botdactyl
  userdel botdactyl 2>/dev/null || true
else
  echo "! Данные сохранены в /var/lib/botdactyl (для полного удаления передай --purge)."
fi

echo "✓ BotDactyl удалён."
