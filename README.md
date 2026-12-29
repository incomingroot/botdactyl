# BotDactyl

Лёгкая панель управления Python-ботами и VPS в стиле **Pterodactyl** — **без шаблонов и конструкторов**.  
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

### Что делает установщик (видимые шаги `[1/8]`–`[8/8]`)
1. Определяет ОС, архитектуру, внешний IPv4 и генерирует домен `<ip>.sslip.io` (если не передан `--domain`).
2. Устанавливает `python3`, `python3-venv`, `python3-pip`, `git`, `curl`, `tar`, `caddy`, `ufw`.
3. Создаёт непривилегированного системного пользователя `botdactyl` и изолированный каталог `/var/lib/botdactyl` (`0700`).
4. Скачивает и устанавливает файлы панели в `/opt/botdactyl`.
5. Создаёт администратора `admin` со случайным паролем (`scrypt` в SQLite + резервный файл `/var/lib/botdactyl/credentials.txt` с правами `0600`).
6. Настраивает `botdactyl.service` (`systemd`) и `Caddy` с автоматическим HTTPS-сертификатом Let's Encrypt, заголовками безопасности, лимитом загрузки 20 МБ и небуферизованным SSE (`flush_interval -1`).
7. Включает `UFW` (`22/tcp`, `80/tcp`, `443/tcp`, `443/udp`).
8. Проверяет здоровье API и выпуск SSL-сертификата, после чего выводит URL, логин и пароль.

### Флаги установщика
- `--domain <fqdn>` — свой домен вместо `sslip.io`
- `--ip <ipv4>` — указать IP вручную
- `--user <login>` — логин администратора (по умолчанию `admin`)
- `--repo <owner/repo>` — другой GitHub-репозиторий (по умолчанию `incomingroot/botdactyl`)
- `--branch <name>` — ветка (по умолчанию `main`)
- `--no-ufw` — пропустить настройку фаервола

---

## Возможности

### Серверы (в стиле Pterodactyl, без шаблонов)
- **Console** — живой поток stdout/stderr (SSE), кнопки питания **`Start / Restart / Stop / Kill`**, live-статистика `Uptime / PID / CPU / RAM / Disk`, поиск, автоскролл, скачивание и очистка лога.
- **Files** — полноценный файловый менеджер с навигацией по папкам, созданием файлов и папок, загрузкой файлов и `.zip` (защита от zip-slip), `Git Clone` (HTTPS), переименованием, удалением и редактором кода (`Ctrl+S`).
- **Startup** — своя команда запуска (`python bot.py`, `python -m pkg` и т. д.), автоперезапуск при падении (exponential backoff до 8 попыток), редактор `requirements.txt` с установкой пакетов в **изолированный `venv`** с live-выводом в консоль.
- **Env** — менеджер переменных окружения `.env` (секреты маскируются в UI и логах, файл защищён правами `0600`).
- **Settings** — переименование, описание, сброс `venv`, удаление контейнера.

### VPS
- Живые метрики по SSE: CPU, RAM/Swap, Disk/IO, Network RX/TX, аптайм, Load Average.
- Интерактивные графики (1 / 2 / 4 мин), службы `systemd`, характеристики хоста, топ процессов (CPU / RAM), открытые порты TCP/UDP.

### Интерфейс и UX
- Матовый тёмный UI с фиксированным 3-блочным сайдбаром (метаданные хоста, нумерованная навигация с градиентной рамкой активного пункта, нижняя карточка действия), плавными переходами и кастомным курсором на десктопе.

### Безопасность
- Запуск от непривилегированного пользователя `botdactyl` (`ProtectSystem=strict`, `NoNewPrivileges=true`, запись только в `/var/lib/botdactyl`, лимит `MemoryMax=1200M`).
- Пароли хэшируются `scrypt` (`n=16384`), сессии в SQLite, cookie `HttpOnly; Secure; SameSite=Strict`.
- Обязательный `X-CSRF-Token` на все изменяющие запросы + rate-limit попыток входа.
- Строгая проверка путей (path traversal), защита от zip-slip и флагов `pip`, только HTTPS-ссылки для `git clone`, без `shell=True`.
- Автоматическое скрытие секретов (`*TOKEN*`, `*SECRET*`, `*KEY*`, `*PASS*`) в UI и логах.

---

## Управление и удаление

```bash
systemctl status botdactyl caddy
journalctl -u botdactyl -f
```

Удалить панель (с сохранением данных ботов):
```bash
sudo bash uninstall.sh
```

Полное удаление вместе со всеми данными и контейнерами:
```bash
sudo bash uninstall.sh --purge
```

## Лицензия
MIT
