# Профили установки Remnawave

## Standard

Стадии: `preflight → backup → system → remnawave → api → validate`.

eGamesAPI combined mode устанавливает Panel + локальную Node, subscription page и reverse proxy. Upstream предупреждает, что комбинированный Panel + Node режим не рекомендуется для production. Стадия `api` опциональна: общий Remnawave API token можно настроить позднее через Manage server.

## Extended

Стадии: `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque`.

API token, MTProxyL/HAProxy proxy stack и WARP/MASQUE — optional stages. На чистой установке upstream installer может запустить отдельный MTProto bootstrap на временном TCP/24443 с WEB disabled. Это не включает Remnawave SNI/HAProxy ingress: тот остаётся OFF и стадия возвращает `MANUAL_REQUIRED`, пока нет loopback inbound Xray. После добавления inbound `127.0.0.1:1443`, применения Config Profile и перезапуска Node оператор продолжает через Manage server → Network Services → Remnawave SNI ingress. Только typed READY + live Xray preflight разрешают включить SNI/HAProxy ingress, PROXY flags и соответствующий путь к Xray.

## Extended+

**Статус: реализован в профиле и management workflow; live acceptance на отдельной целевой Panel всё ещё требуется.**

Одиночный зарубежный сервер с той же базовой топологией, что Extended, но с включённым при первоначальной установке Routing & Protection. Вариант Extended остаётся без изменений.

Целевой ID: `remnawave-extended-plus`; целевой файл профиля: `profiles/remnawave-extended-plus/profile.sh`. В меню это отдельный выбор внутри семейства Extended.

Целевые стадии: `preflight → backup → system → remnawave → api → proxy-stack → routing-protection → validate → warp-masque`.

Для Extended+ действительный общий Remnawave API token и стадия `routing-protection` обязательны. Xray Host Binding выполняется первым и фиксируется в Extended+ journal; затем Client Whitelist, Server Xray RU Guard и nftables RU Guard включаются с политикой `foreign-single`. Менеджер подписок/Response Rules доступен из `Manage server → Routing & Protection → Client Subscriptions & Templates`; он использует отдельный token с точными scopes `subscription-settings:get/update`, а не общий Config Profile или Client Whitelist token. Его API операции покрыты локальными fake-Panel tests, но пока не заявляются как live-accepted на конкретной Panel. Для клиентской защиты дополнительно есть Response Rules-aware preview/apply: он связывает активные форматы с пятью Subscription Templates, но не смешивает их с серверным Xray RU Guard. Выбор форматов и применение покрыты локальными фикстурами, реальная доставка ещё требует acceptance. MTProxyL, HAProxy и WARP/MASQUE остаются optional; Router Export предлагается как отдельный выбор. При ошибке обязательной части требуется rollback или явный переход к базовому Extended — тихий пропуск whitelist/Guard недопустим.

## Cascade A / Entry

Стадии: `preflight → backup → system → validate`.

Это подготовка VPS A. Профиль не устанавливает/регистрирует Node, не создаёт inbound и не конфигурирует routing.

## Cascade B / Panel + Exit

Стадии: `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque`.

API token, MTProxyL/HAProxy proxy stack и WARP/MASQUE — optional stages. Размещает Panel и локальную Exit Node на VPS B. Не создаёт автоматически live A→B Shadowsocks bridge. The upstream may run its separate MTProto bootstrap listener on TCP/24443 with WEB disabled; SNI/HAProxy ingress remains OFF until typed READY and live-Node preflight succeed.

## Общие правила

Профиль не должен объявлять компонент установленным, если соответствующая стадия была skipped. Не расширяйте обязанности профиля без кода, проверок предусловий, rollback и тестов.


## Fresh-install guard and direct CLI boundaries

The interactive profile installer checks root first, then runs the read-only eGamesAPI
fresh-install guard for profiles that contain the `remnawave` hand-off stage. This
happens **before** the Domain Wizard, Backup, System Preparation, or any other profile
stage. If the guard returns `RECOVERY_REQUIRED` (currently exit code 20), the exact
status is propagated and the profile stops: the Domain Wizard is not started and
`config/domains.env` is not changed. The guard fails closed when Docker daemon or
inventory inspection is unavailable, or when known eGamesAPI component paths,
containers, or volumes already exist. It never cleans up, reinstalls, or resumes an
existing deployment. `modules/02-remnawave.sh` independently repeats this check
immediately before the eGamesAPI installation hand-off.

Direct CLI entry points have a deliberately narrower contract:

- `sudo ./install.sh --run` applies the full guard before the all-stage run.
- `sudo ./install.sh --run --stage remnawave` applies the guard before the stage;
  `modules/02-remnawave.sh` then repeats it at the hand-off.
- `sudo ./install.sh --check` is read-only and intentionally does not run the
  fresh-install profile guard.
- `sudo ./install.sh --configure-bridge` changes only explicit local bridge
  configuration and exits before the profile guard.
- `sudo ./install.sh backup ...` is a standalone Backup utility and intentionally
  does not certify the full profile's fresh-install state.
- Other individual stage commands such as `sudo ./install.sh --run --stage system`,
  `backup`, or `api` are lower-level stage entry points, not a full profile run,
  and intentionally do not claim to execute the full profile guard. The Remnawave
  module retains its own guard whenever that stage is invoked.

The Standard and Extended profiles treat Backup as optional because a clean VPS has
no existing source tree to archive and the Backup stage can return exit code 10 for
a deliberate skip. Extended+ already declares Backup optional and remains unchanged.
A deliberate optional skip (exit code 10) is recorded and later stages continue.
A stage failure with unknown effects (exit code 11 or another unproven mutating
failure) stops the profile for journal reconciliation, even when that stage is
optional; optionality does not prove rollback. A manual hand-off (exit code 12)
is recorded as MANUAL_REQUIRED and later declared stages may continue.
