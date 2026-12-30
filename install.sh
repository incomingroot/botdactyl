#!/usr/bin/env bash
# BotDactyl — One-command VPS installer (Pterodactyl-style Python Bot Panel + Auto HTTPS)
set -euo pipefail

# Defaults
REPO="${BOTDACTYL_REPO:-incomingroot/botdactyl}"
BRANCH="${BOTDACTYL_BRANCH:-main}"
DOMAIN="${BOTDACTYL_DOMAIN:-}"
PUBLIC_IP="${BOTDACTYL_IP:-}"
ADMIN_USER="${BOTDACTYL_USER:-admin}"
ENABLE_UFW=1
INSTALL_DIR="/opt/botdactyl"
DATA_DIR="/var/lib/botdactyl"
SERVICE_USER="botdactyl"
PANEL_PORT="8080"

# Colors
if [ -t 1 ]; then
  C_RESET="\033[0m"
  C_BOLD="\033[1m"
  C_BLUE="\033[38;5;39m"
  C_GREEN="\033[38;5;42m"
  C_YELLOW="\033[38;5;214m"
  C_RED="\033[38;5;203m"
  C_DIM="\033[2m"
else
  C_RESET=""; C_BOLD=""; C_BLUE=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_DIM=""
fi

step() { echo -e "\n${C_BOLD}${C_BLUE}[$1/8]${C_RESET} ${C_BOLD}$2${C_RESET}"; }
info() { echo -e "  ${C_DIM}→${C_RESET} $1"; }
ok()   { echo -e "  ${C_GREEN}✓${C_RESET} $1"; }
warn() { echo -e "  ${C_YELLOW}!${C_RESET} $1"; }
fail() { echo -e "\n${C_RED}✗ Ошибка:${C_RESET} $1\n" >&2; exit 1; }

usage() {
  cat <<EOF
BotDactyl Installer

Использование:
  sudo bash install.sh [опции]

Опции:
  --domain <fqdn>     Свой домен (по умолчанию <ip>.sslip.io)
  --ip <ipv4>         Явный IPv4 сервера (по умолчанию определяется автоматически)
  --repo <owner/repo> GitHub-репозиторий (по умолчанию: ${REPO})
  --branch <branch>   Ветка (по умолчанию: ${BRANCH})
  --user <login>      Логин администратора (по умолчанию: admin)
  --no-ufw            Не менять настройки UFW-фаервола
  -h, --help          Показать справку
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --ip)     PUBLIC_IP="${2:-}"; shift 2 ;;
    --repo)   REPO="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-}"; shift 2 ;;
    --user)   ADMIN_USER="${2:-}"; shift 2 ;;
    --no-ufw) ENABLE_UFW=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) fail "Неизвестный аргумент: $1 (см. --help)" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || fail "Запусти установщик от root (например: sudo bash install.sh)."

echo -e "${C_BOLD}${C_BLUE}"
cat <<'BANNER'
  ____        _   ____             _         _
 | __ )  ___ | |_|  _ \  __ _  ___| |_ _   _| |
 |  _ \ / _ \| __| | | |/ _` |/ __| __| | | | |
 | |_) | (_) | |_| |_| | (_| | (__| |_| |_| | |
 |____/ \___/ \__|____/ \__,_|\___|\__|\__, |_|
                                       |___/
BANNER
echo -e "${C_RESET}${C_DIM}Pterodactyl-style панель управления Python-ботами и VPS${C_RESET}"

# [1/8] Detect OS & Public IP / Domain
step 1 "Проверяю систему, IP и домен"
[ -f /etc/os-release ] || fail "Не найден /etc/os-release."
# shellcheck source=/dev/null
. /etc/os-release
info "ОС: ${PRETTY_NAME:-unknown} ($(uname -m))"
command -v apt-get >/dev/null 2>&1 || fail "Поддерживаются Debian/Ubuntu системы с apt-get."

if [ -z "$PUBLIC_IP" ]; then
  info "Определяю внешний IPv4…"
  for url in "https://api.ipify.org" "https://ifconfig.me/ip" "https://ipv4.icanhazip.com"; do
    cand="$(curl -fsS --max-time 6 "$url" 2>/dev/null | tr -d '[:space:]' || true)"
    if [[ "$cand" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
      PUBLIC_IP="$cand"
      break
    fi
  done
  if [ -z "$PUBLIC_IP" ]; then
    PUBLIC_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -n1 || true)"
  fi
fi
[ -n "$PUBLIC_IP" ] || fail "Не удалось определить публичный IPv4. Передай его вручную: --ip <IP>"
ok "Публичный IPv4: ${PUBLIC_IP}"

if [ -z "$DOMAIN" ]; then
  DOMAIN="${PUBLIC_IP//./-}.sslip.io"
  info "Домен не указан — использую sslip.io"
fi
ok "Домен панели: ${DOMAIN}"

resolved_ip="$(getent ahostsv4 "$DOMAIN" 2>/dev/null | awk '{print $1; exit}' || true)"
if [ "$resolved_ip" = "$PUBLIC_IP" ]; then
  ok "DNS подтверждён: ${DOMAIN} → ${resolved_ip}"
else
  warn "DNS сейчас указывает на '${resolved_ip:-ничего}', а IP сервера — ${PUBLIC_IP}. HTTPS может не выдать сертификат, пока запись не обновится."
fi

# [2/8] Install system dependencies (live output)
step 2 "Устанавливаю системные пакеты (Python, venv, pip, Git, Caddy, UFW)"
export DEBIAN_FRONTEND=noninteractive
info "Обновляю индекс пакетов apt…"
apt-get update
info "Устанавливаю python3, python3-venv, python3-pip, python3-cryptography, git, curl, tar, caddy, ufw…"
apt-get install -y --no-install-recommends ca-certificates curl tar git python3 python3-venv python3-pip python3-cryptography caddy ufw
ok "Python: $(python3 --version)"
ok "Git: $(git --version)"
ok "Caddy: $(caddy version | head -n1)"

# [3/8] Create system user and isolated directories
step 3 "Создаю системного пользователя и каталоги"
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --create-home --shell /usr/sbin/nologin "$SERVICE_USER"
  ok "Создан пользователь: ${SERVICE_USER}"
else
  ok "Пользователь ${SERVICE_USER} уже существует"
fi
mkdir -p "$DATA_DIR/servers" "$DATA_DIR/updater" "$DATA_DIR/backups" /opt/botdactyl-releases
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
chmod 711 "$DATA_DIR" "$DATA_DIR/servers"
chmod 700 "$DATA_DIR/backups"
chmod 750 "$DATA_DIR/updater"
ok "Каталог данных: ${DATA_DIR} (0711 traverse-only, panel.db 0600)"

# [4/8] Fetch / copy BotDactyl source files
step 4 "Устанавливаю файлы BotDactyl в ${INSTALL_DIR}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-}")" 2>/dev/null && pwd || true)"
TMP_SRC=""
cleanup() { [ -n "$TMP_SRC" ] && rm -rf "$TMP_SRC" || true; }
trap cleanup EXIT

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/botdactyl/server.py" ]; then
  info "Копирую из локального каталога ${SCRIPT_DIR}/botdactyl…"
  SRC_APP="$SCRIPT_DIR/botdactyl"
else
  TMP_SRC="$(mktemp -d)"
  TAR_URL="https://github.com/${REPO}/archive/refs/heads/${BRANCH}.tar.gz"
  info "Скачиваю ${TAR_URL}…"
  curl -fL --progress-bar "$TAR_URL" -o "$TMP_SRC/src.tar.gz" || fail "Не удалось скачать репозиторий ${REPO} (${BRANCH}). Проверь имя репозитория или укажи --repo."
  info "Распаковываю архив…"
  tar -xzf "$TMP_SRC/src.tar.gz" -C "$TMP_SRC"
  SRC_APP="$(find "$TMP_SRC" -maxdepth 2 -type d -name botdactyl | head -n1)"
  [ -n "$SRC_APP" ] && [ -f "$SRC_APP/server.py" ] || fail "В архиве не найдена папка botdactyl/server.py"
fi

REL_VER="1.0.0"
if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/VERSION" ]; then
  REL_VER="$(tr -d '[:space:]' < "$SCRIPT_DIR/VERSION")"
elif [ -n "$TMP_SRC" ]; then
  VER_FILE="$(find "$TMP_SRC" -maxdepth 2 -type f -name VERSION | head -n1 || true)"
  [ -n "$VER_FILE" ] && REL_VER="$(tr -d '[:space:]' < "$VER_FILE")"
fi
REL_DIR="/opt/botdactyl-releases/v${REL_VER}-$(date +%s)"
mkdir -p "$REL_DIR"
cp -r "$SRC_APP"/* "$REL_DIR"/
echo "$REL_VER" > "$REL_DIR/VERSION"
chown -R "root:$SERVICE_USER" "$REL_DIR"
find "$REL_DIR" -type d -exec chmod 755 {} +
find "$REL_DIR" -type f -exec chmod 644 {} +
chmod 755 "$REL_DIR/server.py"
# Convert legacy non-symlink dir if present, then atomically point symlink
if [ -d "$INSTALL_DIR" ] && [ ! -L "$INSTALL_DIR" ]; then
  mv "$INSTALL_DIR" "${INSTALL_DIR}.legacy-$(date +%s)"
fi
ln -sfn "$REL_DIR" "${INSTALL_DIR}.new"
mv -Tf "${INSTALL_DIR}.new" "$INSTALL_DIR"

mkdir -p /etc/botdactyl /usr/local/libexec
cat > /etc/botdactyl/config.env <<EOF
REPO=${REPO}
BRANCH=${BRANCH}
DOMAIN=${DOMAIN}
PUBLIC_IP=${PUBLIC_IP}
EOF
chmod 644 /etc/botdactyl/config.env
cp "$REL_DIR/root/botdactyl-updater" /usr/local/libexec/botdactyl-updater
cp "$REL_DIR/root/botdactyl-helper" /usr/local/libexec/botdactyl-helper
chmod 755 /usr/local/libexec/botdactyl-updater /usr/local/libexec/botdactyl-helper
chown root:root /usr/local/libexec/botdactyl-updater /usr/local/libexec/botdactyl-helper
ok "Файлы установлены в ${REL_DIR} → ${INSTALL_DIR} (версия: ${REL_VER})"

# [5/8] Initialize credentials & database
step 5 "Настраиваю учётную запись администратора"
CREDS_FILE="$DATA_DIR/credentials.txt"
ADMIN_PASS=""
NEW_CREDS=0
if [ ! -f "$DATA_DIR/panel.db" ]; then
  ADMIN_PASS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(14))')"
  python3 - "$INSTALL_DIR" "$DATA_DIR" "$ADMIN_USER" "$ADMIN_PASS" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from panel_db import PanelDB
db = PanelDB(Path(sys.argv[2]) / "panel.db")
db.ensure_user(sys.argv[3], sys.argv[4], must_change_password=True)
db.close()
PY
  cat > "$CREDS_FILE" <<EOF
url=https://${DOMAIN}
username=${ADMIN_USER}
password=${ADMIN_PASS}
EOF
  chown "$SERVICE_USER:$SERVICE_USER" "$CREDS_FILE" "$DATA_DIR/panel.db"
  chmod 600 "$CREDS_FILE" "$DATA_DIR/panel.db"
  NEW_CREDS=1
  ok "Создан администратор '${ADMIN_USER}' (пароль сгенерирован автоматически)"
else
  chown "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"/panel.db* 2>/dev/null || true
  ok "Найдена существующая база panel.db — логин и пароль сохранены"
fi

# [6/8] Configure systemd & Caddy HTTPS
step 6 "Настраиваю systemd и Caddy (авто-HTTPS Let's Encrypt)"
sed -e "s|__DOMAIN__|${DOMAIN}|g" -e "s|__IP__|${PUBLIC_IP}|g" \
  "$INSTALL_DIR/systemd/botdactyl.service" > /etc/systemd/system/botdactyl.service
chmod 644 /etc/systemd/system/botdactyl.service
cp "$INSTALL_DIR/systemd/botdactyl-updater.path" /etc/systemd/system/botdactyl-updater.path
cp "$INSTALL_DIR/systemd/botdactyl-updater.service" /etc/systemd/system/botdactyl-updater.service
cp "$INSTALL_DIR/systemd/botdactyl-helper.service" /etc/systemd/system/botdactyl-helper.service
chmod 644 /etc/systemd/system/botdactyl-updater.path /etc/systemd/system/botdactyl-updater.service /etc/systemd/system/botdactyl-helper.service
systemctl daemon-reload
systemctl enable --now botdactyl-helper.service >/dev/null
info "Перезапускаю помощника: sudo systemctl restart botdactyl-helper"
systemctl restart botdactyl-helper
systemctl enable botdactyl >/dev/null
systemctl enable --now botdactyl-updater.path >/dev/null
systemctl restart botdactyl
ok "Сервисы botdactyl, botdactyl-helper и botdactyl-updater.path запущены"

if [ -f /etc/caddy/Caddyfile ] && [ ! -f /etc/caddy/Caddyfile.botdactyl.bak ]; then
  cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.botdactyl.bak
fi
cat > /etc/caddy/Caddyfile <<EOF
${DOMAIN} {
	encode zstd gzip

	request_body {
		max_size 20MB
	}

	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "no-referrer"
		Permissions-Policy "geolocation=(), microphone=(), camera=()"
		Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
		-Server
	}

	reverse_proxy 127.0.0.1:${PANEL_PORT} {
		flush_interval -1
	}
}
EOF
info "Проверяю конфигурацию Caddy…"
caddy validate --config /etc/caddy/Caddyfile
systemctl enable caddy >/dev/null
systemctl restart caddy
ok "Caddy перезапущен для ${DOMAIN}"

# [7/8] Configure UFW firewall
step 7 "Настраиваю межсетевой экран (UFW)"
if [ "$ENABLE_UFW" -eq 1 ]; then
  ufw allow 22/tcp comment 'SSH' >/dev/null
  ufw allow 80/tcp comment 'HTTP (Caddy ACME)' >/dev/null
  ufw allow 443/tcp comment 'HTTPS (Caddy)' >/dev/null
  ufw allow 443/udp comment 'HTTP/3 QUIC' >/dev/null
  ufw default deny incoming >/dev/null
  ufw default allow outgoing >/dev/null
  ufw --force enable >/dev/null
  ok "UFW включён (разрешены 22/tcp, 80/tcp, 443/tcp, 443/udp)"
else
  warn "Настройка UFW пропущена (--no-ufw)"
fi

# [8/8] Wait for health check & TLS certificate
step 8 "Проверяю работу панели и выпуск SSL-сертификата"
local_ok=0
for i in $(seq 1 15); do
  if curl -fsS "http://127.0.0.1:${PANEL_PORT}/api/health" >/dev/null 2>&1; then
    local_ok=1
    break
  fi
  sleep 1
done
[ "$local_ok" -eq 1 ] || fail "Сервис botdactyl не ответил на 127.0.0.1:${PANEL_PORT}. Смотри: journalctl -u botdactyl -n 40"
ok "Локальный API отвечает (127.0.0.1:${PANEL_PORT})"

info "Ожидаю выпуск HTTPS-сертификата Let's Encrypt для https://${DOMAIN} (до 45 с)…"
https_ok=0
for i in $(seq 1 45); do
  if curl -fsS --max-time 4 "https://${DOMAIN}/api/health" >/dev/null 2>&1; then
    https_ok=1
    break
  fi
  sleep 1
  if [ $((i % 5)) -eq 0 ]; then
    info "Всё ещё жду сертификат… (${i}/45 с)"
  fi
done
if [ "$https_ok" -eq 1 ]; then
  ok "HTTPS работает: https://${DOMAIN}"
else
  warn "HTTPS пока не ответил (проверь DNS и журнал: journalctl -u caddy -n 50)."
fi

# Final summary
echo -e "\n${C_BOLD}${C_GREEN}════════════════════════════════════════════════════════════${C_RESET}"
echo -e "${C_BOLD}  ✓ BotDactyl успешно установлен!${C_RESET}"
echo -e "${C_BOLD}${C_GREEN}════════════════════════════════════════════════════════════${C_RESET}"
echo -e "  ${C_BOLD}URL:${C_RESET}       https://${DOMAIN}"
if [ "$NEW_CREDS" -eq 1 ]; then
  echo -e "  ${C_BOLD}Логин:${C_RESET}     ${ADMIN_USER}"
  echo -e "  ${C_BOLD}Пароль:${C_RESET}    ${ADMIN_PASS}"
  echo -e "  ${C_DIM}Файл:${C_RESET}      ${CREDS_FILE} (права 0600 — удали после смены пароля)"
else
  echo -e "  ${C_BOLD}Доступ:${C_RESET}    используй существующие логин и пароль"
fi
echo -e "\n  ${C_DIM}Полезные команды:${C_RESET}"
echo -e "    sudo systemctl restart botdactyl-helper"
echo -e "    systemctl status botdactyl botdactyl-helper caddy"
echo -e "    journalctl -u botdactyl -f"
echo -e "    sudo curl -fsSL https://raw.githubusercontent.com/${REPO}/${BRANCH}/uninstall.sh | sudo bash"
echo -e "${C_BOLD}${C_GREEN}════════════════════════════════════════════════════════════${C_RESET}\n"
