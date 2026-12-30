#!/usr/bin/env bash
# BotDactyl uninstaller
set -euo pipefail

PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

[ "$(id -u)" -eq 0 ] || { echo "Запусти от root: sudo bash uninstall.sh [--purge]" >&2; exit 1; }

echo "→ Останавливаю и удаляю сервисы botdactyl…"
systemctl disable --now botdactyl-updater.path botdactyl-updater.service botdactyl-helper.service botdactyl 2>/dev/null || true
rm -f /etc/systemd/system/botdactyl.service \
      /etc/systemd/system/botdactyl-updater.path \
      /etc/systemd/system/botdactyl-updater.service \
      /etc/systemd/system/botdactyl-helper.service

echo "→ Удаляю исполняемые помощники и конфигурацию…"
rm -f /usr/local/libexec/botdactyl-updater /usr/local/libexec/botdactyl-helper
rm -rf /etc/botdactyl /run/botdactyl

echo "→ Удаляю файлы приложения /opt/botdactyl и релизы…"
rm -f /opt/botdactyl
rm -rf /opt/botdactyl /opt/botdactyl-releases

if [ -f /etc/caddy/Caddyfile.botdactyl.bak ]; then
  echo "→ Восстанавливаю исходный /etc/caddy/Caddyfile…"
  mv -f /etc/caddy/Caddyfile.botdactyl.bak /etc/caddy/Caddyfile
  systemctl reload caddy 2>/dev/null || true
fi

if [ "$PURGE" -eq 1 ]; then
  echo "→ Удаляю изолированные юниты и пользователей bd-*…"
  for unit in /etc/systemd/system/botdactyl-bot-*.service; do
    [ -e "$unit" ] || continue
    uname="$(basename "$unit")"
    systemctl disable --now "$uname" 2>/dev/null || true
    rm -f "$unit"
  done
  for usr in $(awk -F: '$1 ~ /^bd-[a-z0-9]+$/ {print $1}' /etc/passwd); do
    userdel "$usr" 2>/dev/null || true
  done
  echo "→ Удаляю данные и контейнеры /var/lib/botdactyl…"
  rm -rf /var/lib/botdactyl
  userdel botdactyl 2>/dev/null || true
else
  echo "! Данные сохранены в /var/lib/botdactyl (для полного удаления передай --purge)."
fi

systemctl daemon-reload
echo "✓ BotDactyl удалён."
