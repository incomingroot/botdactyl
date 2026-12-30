# Changelog

Все заметные изменения **BotDactyl** фиксируются в этом файле. Формат следует [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/) и [SemVer](https://semver.org/).

## [1.0.0] — 2026-12-30
### Добавлено
- Начальный релиз BotDactyl: панель управления Python-ботами и VPS в стиле Pterodactyl.
- Автоматический установщик `install.sh` с Caddy + Let's Encrypt HTTPS (`sslip.io` или свой домен) и UFW.
- Раздел «Настройки» с вкладками: Общие, Безопасность, Уведомления, Бэкапы, Система.
- Поиск обновлений из GitHub Releases (`VERSION`, SemVer, ETag-кеш, обработка 404/лимитов/офлайна).
- GitHub Actions workflow для автоматической сборки релиза с архивом и `SHA256SUMS` по тегу `vX.Y.Z`.
- Обратимые миграции SQLite с автоматической резервной копией перед применением.
