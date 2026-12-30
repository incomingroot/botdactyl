# BotDactyl

Лёгкая панель управления Python-ботами и VPS в стиле **Pterodactyl**.  
Ставится **одной командой** на чистый Ubuntu / Debian VPS, автоматически поднимает **HTTPS (Let's Encrypt через Caddy + `sslip.io`)**, настраивает **UFW**, генерирует логин и пароль администратора и показывает весь процесс установки в терминале.

---

## Установка одной командой

```bash
curl -fsSL https://raw.githubusercontent.com/incomingroot/botdactyl/main/install.sh | sudo bash
```

Со своим доменом (A-запись должна указывать на IP сервера):

```bash
curl -fsSL https://raw.githubusercontent.com/incomingroot/botdactyl/main/install.sh | sudo bash -s -- --domain panel.example.com
```

### Что делает установщик (`[1/8]`–`[8/8]`)
1. Определяет ОС, архитектуру, внешний IPv4 и генерирует домен `<ip>.sslip.io` (если не передан `--domain`).
2. Устанавливает `python3`, `python3-venv`, `python3-pip`, `python3-cryptography`, `git`, `curl`, `tar`, `caddy`, `ufw`.
3. Создаёт системного пользователя `botdactyl` и защищённые каталоги `/var/lib/botdactyl/{servers,updater,backups}`.
4. Разворачивает релиз в `/opt/botdactyl-releases/...`, атомарно переключает симлинк `/opt/botdactyl`, записывает `/etc/botdactyl/config.env` и устанавливает `botdactyl-updater` и `botdactyl-helper` в `/usr/local/libexec/`.
5. Создаёт администратора со случайным паролем (`scrypt`, флаг обязательной смены пароля при первом входе, файл `/var/lib/botdactyl/credentials.txt` с правами `0600` удаляется после смены пароля).
6. Настраивает `botdactyl.service`, `botdactyl-helper.service`, `botdactyl-updater.path` и `Caddy` с автоматическим HTTPS Let's Encrypt и SSE (`flush_interval -1`).
7. Включает `UFW` (`22/tcp`, `80/tcp`, `443/tcp`, `443/udp`).
8. Проверяет `/api/health` и выпуск SSL-сертификата, выводит URL, логин и пароль.

### Флаги установщика
- `--domain <fqdn>` — свой домен вместо `sslip.io`
- `--ip <ipv4>` — указать IP вручную
- `--user <login>` — логин администратора (по умолчанию `admin`)
- `--repo <owner/repo>` — GitHub-репозиторий для обновлений (по умолчанию `incomingroot/botdactyl`)
- `--branch <name>` — ветка (по умолчанию `main`)
- `--no-ufw` — пропустить настройку фаервола

---

## Возможности

### Управление ботами
- **Пустой контейнер по умолчанию** или опциональные шаблоны (`aiogram` 3, `discord.py`).
- **Быстрый список** — поиск, фильтр по статусу (`Все` / `Online` / `Offline` / `Сбои`), быстрые кнопки `Files` и `Start / Stop` прямо в строке и палитра команд **`Ctrl+K`**.
- **Console** — живой поток stdout/stderr (SSE) с цветной подсветкой уровней, `Start / Restart / Stop / Kill`, поиск, фильтр (`INFO`/`WARN`/`ERROR`/`DEBUG`), перенос строк, копирование, скачивание, очистка, график истории ресурсов бота (`24 ч` / `7 д`).
- **Files и IDE-редактор** — открытие кликом по всей строке, поиск, Drag & Drop загрузка файлов и `.zip` (защита от zip-slip и symlink), скачивание любого файла, безопасная карточка для бинарных файлов, `Git Clone` (HTTPS), быстрое создание `bot.py` и `requirements.txt`, а также встроенный **IDE-редактор** с нумерацией строк, подсветкой синтаксиса (Python, JS/TS, JSON, HTML, CSS, Shell, YAML/TOML/`.env`, MD, SQL), `Ctrl+/`, автоотступами и статус-баром (`Ln / Col`).
- **Startup и лимиты** — выбор версии Python для `venv`, установка `requirements.txt` с логом, лимиты CPU/RAM/Tasks/диска, автоперезапуск при падении.
- **Git Deploy** — ветка, ручное обновление, webhook с проверкой подписи `HMAC-SHA256`, откат на предыдущий коммит/снимок.
- **Планировщик задач** — перезапуск бота или запуск `.py` скрипта по интервалу или ежедневно (UTC).
- **Env** — секреты шифруются в SQLite (`Fernet`) и автоматически скрываются в UI и логах.
- **Массовые действия и клонирование** — `Запустить все` / `Остановить все`, клонирование бота со всеми файлами и настройками.

### Мониторинг VPS, уведомления и бэкапы
- Живые метрики по SSE + история за **7 дней** в SQLite (`1/2/4 мин`, `24 ч`, `7 д`) с подписями оси времени.
- Визуальные полосы загрузки `CPU`, `RAM`, `Диск`, `Сеть`, карточка **«Разделы диска»** (все точки монтирования), фильтры служб `systemd` и открытых портов, копирование `Hostname`/`IPv4` в один клик и экспорт снимка VPS в JSON.
- Встроенные локальные variable-шрифты **BotDactyl Sans** и **BotDactyl Mono** (кириллица + латиница, без внешних CDN) и постоянный бейдж текущей версии в сайдбаре с автоматической перезагрузкой UI после обновления.
- **Уведомления** в Telegram и Discord (падение бота, мало места на диске, доступно обновление) с cooldown-защитой от спама.
- **Бэкапы** по расписанию (SQLite WAL-safe snapshot + файлы ботов без `venv`), восстановление из панели (со страховочным бэкапом), политика хранения копий и выгрузка в **S3-совместимое хранилище** (AWS SigV4).

### Безопасность, RBAC и обновления
- Изолированные systemd-юниты `botdactyl-bot-<id>.service` под отдельными пользователями `bd-<id>` через allowlisted root-помощник `botdactyl-helper`.
- Сама панель работает без прав root (`ProtectSystem=strict`, `NoNewPrivileges=true`).
- Безопасные обновления из GitHub Releases через `botdactyl-updater.path` → проверка `SHA256SUMS`, бэкап БД, переключение симлинка, healthcheck и автооткат при ошибке.
- **2FA (TOTP)** с одноразовыми резервными кодами, активные сессии с отзывом, защита rate-limit от подмены `X-Forwarded-For`, журнал аудита.
- **RBAC** — роли `admin`, `operator`, `viewer` с доступом только к назначенным ботам.
- **REST API v1** — Bearer-токены ограниченных прав (`instances:read|control|write`, `vps:read`, `backups:read|write`) и спецификация OpenAPI 3.0.3 по адресу `/api/v1/openapi.json`.

---

## Управление и удаление

```bash
sudo systemctl restart botdactyl-helper
systemctl status botdactyl botdactyl-helper botdactyl-updater.path caddy
journalctl -u botdactyl -f
```

Удалить панель (с сохранением данных в `/var/lib/botdactyl`):
```bash
sudo bash uninstall.sh
```

Полное удаление вместе с данными, юнитами ботов и пользователями `bd-*`:
```bash
sudo bash uninstall.sh --purge
```

## Тесты и CI
```bash
python3 -m unittest discover -s tests -v
```
GitHub Actions (`ci.yml`) автоматически проверяет все тесты (включая Linux symlink-откат обновлений), `py_compile`, `node --check` и `bash -n`.

## Лицензия
MIT
