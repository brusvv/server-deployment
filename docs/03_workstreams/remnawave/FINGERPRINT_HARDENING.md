# Remnawave fingerprint hardening

## Nginx

В проверенной upstream генерации Nginx отсутствовал `server_tokens off;`. В текущем baseline после eGamesAPI stage запускается guarded helper, который:

- проверяет host config и running `remnawave-nginx`;
- не принимает неоднозначную/противоречащую директиву;
- создаёт timestamped backup;
- добавляет директиву идемпотентно;
- выполняет `nginx -t` в контейнере;
- reload только Nginx container;
- восстанавливает файл при неуспешной проверке/reload.

## Panel subscription settings

Автоматическая правка Panel `customResponseHeaders` и subscription-page branding не выполняется.

Проверить вручную:
1. Удалить/заменить demo `support-url`, если он указывает на `https://dummy.docs.rw`.
2. Сохранить стандартный ключ `profile-title`, изменив его значение на нужное название.
3. Отдельно проверить subscription-page `brandingSettings.supportUrl`, title и logo.
4. Проверить реальный subscription response на тестовом аккаунте и не публиковать UUID/URL.

Не путать Nginx Server header с subscription response headers: это разные уровни.
