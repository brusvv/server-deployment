# Extended+ — установка и приёмочный чек-лист тестового VPS

> Актуально для объединённой кандидатной ветки `reconcile/ownership-whitelist-lifecycle-2026-12-22` (PR #70). Это отдельный профиль **Foreign Single**: Panel + локальная Node + Client Whitelist + Xray Server RU Guard + host-wide nftables RU Guard. Это не сценарий VPS A / RU Entry и не сценарий VPS B / Cascade Exit.

> **Статус на 24.12.2026:** PR #70 остаётся Draft и не готов к merge: current Canonical Integration diverges from this candidate and needs merge-based reconciliation. Проверенные code/workflow baselines: `6663dafb46274edb06bdb4015aff3bb5d29ed576` / `32a51161674bf2157cec7344e7f2eb45b489ef55`; immutable Node 24 action SHA закреплены в обоих workflows. Текущий source-under-test pin для Ownership VM runner: `015c876726a37765d3cb93811f36e37cb9045838` (tree `9c8ff3847cd9800d1037451948e5fd4f8e475702`); отдельный harness: `e2e6be273dded15046f5dee283ec108a3ff7d73b` (tree `5ccae09af72bc6c8b6248b963eb86c8aadd4fb02`). Точный source/test baseline этого guard: `f5bed8c4768919b4376a67df780957ad84a8918d` (tree `b9d99b302083d67c14526b3c3af34a4614b56025`). На нём GitHub Push run [51592714586](https://github.com/brusvv/server-deployment/actions/runs/51592714586) завершил Fast/static и Integration/filesystem с SUCCESS. Это не PR review, не independent Code/Security approval, не disposable-VM/Panel/VPS acceptance и не MUP certification. После baseline `f5bed8c` допускаются только этот checklist и `tests/test-manifest.json` с точным blob SHA, закреплённым ниже; любые иные source/workflow/test changes требуют нового review/CI baseline. Инструкция не разрешает запуск на production или VPS.

## 0. Важные ограничения и подготовка

- Первую проверку выполняйте на **отдельном чистом Debian/Ubuntu VPS**, не на рабочем узле. Установщик не переустанавливает ОС и не очищает старую Remnawave-инсталляцию.
- Сделайте независимый snapshot VPS у провайдера. Проектный backup не заменяет snapshot и не является гарантированным backup Docker volumes / базы Panel.
- Для Extended+ eGamesAPI устанавливает Panel + Node в комбинированном режиме. Upstream eGamesAPI не рекомендует этот combined mode для production; это отдельный риск, который нужно учитывать при решении о боевом развёртывании.
- У Xray Guard область действия — весь выбранный Config Profile и весь трафик, который его использует, а не один inbound.
- nftables Guard действует на весь хост: IPv4 OUTPUT и FORWARD для новых соединений. IPv6 этим guard не фильтруется.
- Три применения Routing & Protection независимы. Если второй или третий APPLY не прошёл, ранее применённые компоненты не откатываются автоматически одной общей транзакцией.
- Не включайте MTProxyL, HAProxy или WARP/MASQUE ради проверки Extended+. Эти компоненты optional и для базового acceptance не требуются.

## 1. Установить репозиторий

Команды выполняются на тестовом VPS. Сначала установите Git, затем явно клонируйте нужную ветку — bootstrap по умолчанию использует `main`.

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates git

CANDIDATE_BRANCH="reconcile/ownership-whitelist-lifecycle-2026-12-22"
EXPECTED_CODE_BASELINE="6663dafb46274edb06bdb4015aff3bb5d29ed576"
EXPECTED_WORKFLOW_BASELINE="32a51161674bf2157cec7344e7f2eb45b489ef55"
EXPECTED_RECONCILED_BASELINE="f5bed8c4768919b4376a67df780957ad84a8918d"
EXPECTED_RECONCILED_TREE="b9d99b302083d67c14526b3c3af34a4614b56025"
EXPECTED_TEST_MANIFEST_BLOB="3263794c78af6a84066f1bbce9bf16f0501e7220"

sudo git clone --filter=blob:none --no-checkout --single-branch \
  --branch "$CANDIDATE_BRANCH" \
  https://github.com/brusvv/server-deployment.git \
  /opt/server-deployment

sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
sudo git -C /opt/server-deployment checkout --quiet
cd /opt/server-deployment
sudo git -C /opt/server-deployment cat-file -e "$EXPECTED_CODE_BASELINE^{commit}"
sudo git -C /opt/server-deployment cat-file -e "$EXPECTED_WORKFLOW_BASELINE^{commit}"
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_CODE_BASELINE" HEAD || {
  echo "ERROR: PR #70 branch does not contain the reviewed code baseline; stop and refresh the acceptance review." >&2
  exit 1
}
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_WORKFLOW_BASELINE" HEAD || {
  echo "ERROR: PR #70 branch does not contain the reviewed workflow baseline; stop and refresh the acceptance review." >&2
  exit 1
}
sudo git -C /opt/server-deployment cat-file -e "$EXPECTED_RECONCILED_BASELINE^{commit}"
test "$(sudo git -C /opt/server-deployment rev-parse "$EXPECTED_RECONCILED_BASELINE^{tree}")" = "$EXPECTED_RECONCILED_TREE" || {
  echo "ERROR: reconciled candidate baseline tree does not match the reviewed pin." >&2
  exit 1
}
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_RECONCILED_BASELINE" HEAD || {
  echo "ERROR: checked-out candidate does not descend from the exact reconciled baseline." >&2
  exit 1
}
test "$(sudo git -C /opt/server-deployment rev-parse HEAD:tests/test-manifest.json)" = "$EXPECTED_TEST_MANIFEST_BLOB" || {
  echo "ERROR: test manifest differs from the exact validated merged-head status record." >&2
  exit 1
}
sudo git -C /opt/server-deployment diff --quiet "$EXPECTED_CODE_BASELINE" "$EXPECTED_WORKFLOW_BASELINE" -- . \
  ':(exclude).github/workflows/ci.yml' \
  ':(exclude).github/workflows/client-whitelist-candidate.yml' || {
  echo "ERROR: unexpected source/config/test changes exist between the reviewed code and workflow baselines." >&2
  exit 1
}
for workflow in .github/workflows/ci.yml .github/workflows/client-whitelist-candidate.yml; do
  grep -Fqx '        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1, Node 24' "$workflow" || {
    echo "ERROR: checkout action pin does not match the reviewed workflow baseline in $workflow." >&2
    exit 1
  }
  grep -Fqx '        uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0, Node 24' "$workflow" || {
    echo "ERROR: setup-python action pin does not match the reviewed workflow baseline in $workflow." >&2
    exit 1
  }
done
sudo git -C /opt/server-deployment diff --quiet "$EXPECTED_RECONCILED_BASELINE" HEAD -- . \
  ':(exclude)docs/extended-plus-vps-acceptance-checklist.md' \
  ':(exclude)tests/test-manifest.json' || {
  echo "ERROR: non-checklist/non-manifest paths changed after the reconciled candidate baseline." >&2
  exit 1
}
```

На сервере остаются исполняемые исходники и конфигурация, но не Markdown-файлы и не каталог `docs/`. Параметр `--filter=blob:none` не загружает содержимое исключённых Markdown-файлов.

Для уже существующего полного clone выполните один раз. Markdown-файлы исчезнут из рабочей копии, а будущие fetch смогут пропускать их blob-содержимое:

```bash
sudo git -C /opt/server-deployment config extensions.partialClone origin
sudo git -C /opt/server-deployment config remote.origin.promisor true
sudo git -C /opt/server-deployment config remote.origin.partialclonefilter blob:none
sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
```

Будущие обновления можно получать через filtered remote `origin`. Выполняйте весь блок в одной shell-сессии; переменные объявляются повторно, поэтому он не зависит от состояния shell из шага клонирования:

```bash
set -euo pipefail
CANDIDATE_BRANCH="reconcile/ownership-whitelist-lifecycle-2026-12-22"
EXPECTED_CODE_BASELINE="6663dafb46274edb06bdb4015aff3bb5d29ed576"
EXPECTED_WORKFLOW_BASELINE="32a51161674bf2157cec7344e7f2eb45b489ef55"
EXPECTED_RECONCILED_BASELINE="f5bed8c4768919b4376a67df780957ad84a8918d"
EXPECTED_RECONCILED_TREE="b9d99b302083d67c14526b3c3af34a4614b56025"
EXPECTED_TEST_MANIFEST_BLOB="3263794c78af6a84066f1bbce9bf16f0501e7220"

cd /opt/server-deployment
sudo git -C /opt/server-deployment fetch --filter=blob:none origin "$CANDIDATE_BRANCH"
sudo git -C /opt/server-deployment merge --ff-only FETCH_HEAD
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_CODE_BASELINE" HEAD || {
  echo "ERROR: fetched branch no longer contains the reviewed code baseline; stop and re-review before testing." >&2
  exit 1
}
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_WORKFLOW_BASELINE" HEAD || {
  echo "ERROR: fetched branch no longer contains the reviewed workflow baseline; stop and re-review before testing." >&2
  exit 1
}
sudo git -C /opt/server-deployment cat-file -e "$EXPECTED_RECONCILED_BASELINE^{commit}"
test "$(sudo git -C /opt/server-deployment rev-parse "$EXPECTED_RECONCILED_BASELINE^{tree}")" = "$EXPECTED_RECONCILED_TREE" || {
  echo "ERROR: reconciled candidate baseline tree does not match the reviewed pin." >&2
  exit 1
}
sudo git -C /opt/server-deployment merge-base --is-ancestor "$EXPECTED_RECONCILED_BASELINE" HEAD || {
  echo "ERROR: checked-out candidate does not descend from the exact reconciled baseline." >&2
  exit 1
}
test "$(sudo git -C /opt/server-deployment rev-parse HEAD:tests/test-manifest.json)" = "$EXPECTED_TEST_MANIFEST_BLOB" || {
  echo "ERROR: test manifest differs from the exact validated merged-head status record." >&2
  exit 1
}
sudo git -C /opt/server-deployment diff --quiet "$EXPECTED_CODE_BASELINE" "$EXPECTED_WORKFLOW_BASELINE" -- . \
  ':(exclude).github/workflows/ci.yml' \
  ':(exclude).github/workflows/client-whitelist-candidate.yml' || {
  echo "ERROR: unexpected source/config/test changes exist between the reviewed code and workflow baselines." >&2
  exit 1
}
for workflow in .github/workflows/ci.yml .github/workflows/client-whitelist-candidate.yml; do
  grep -Fqx '        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1, Node 24' "$workflow" || {
    echo "ERROR: checkout action pin does not match the reviewed workflow baseline in $workflow." >&2
    exit 1
  }
  grep -Fqx '        uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0, Node 24' "$workflow" || {
    echo "ERROR: setup-python action pin does not match the reviewed workflow baseline in $workflow." >&2
    exit 1
  }
done
sudo git -C /opt/server-deployment diff --quiet "$EXPECTED_RECONCILED_BASELINE" HEAD -- . \
  ':(exclude)docs/extended-plus-vps-acceptance-checklist.md' \
  ':(exclude)tests/test-manifest.json' || {
  echo "ERROR: non-checklist/non-manifest paths changed after the reconciled candidate baseline." >&2
  exit 1
}
```

Уже скачанный полный clone сохраняет старые Markdown Git-объекты внутри `.git`: sparse checkout удалит их копии из рабочей директории, но не отменит первоначальную загрузку и не уменьшит старый pack-файл. Чтобы не скачивать их изначально, нужен новый filtered clone.

Проверьте, что загружена именно нужная ветка и рабочее дерево чистое:

```bash
sudo git -C /opt/server-deployment remote -v
sudo git -C /opt/server-deployment branch --show-current
sudo git -C /opt/server-deployment log -1 --oneline
sudo git -C /opt/server-deployment status --short
sudo git -C /opt/server-deployment diff --quiet HEAD -- . || {
  echo "ERROR: tracked working-tree changes exist; restore the checked-out candidate before acceptance." >&2
  exit 1
}
test -z "$(sudo git -C /opt/server-deployment status --porcelain --untracked-files=normal)" || {
  echo "ERROR: untracked files exist; inspect and remove them before acceptance." >&2
  exit 1
}
sudo git -C /opt/server-deployment diff --check
```

Ожидаемая ветка:

```text
reconcile/ownership-whitelist-lifecycle-2026-12-22
```

Подготовьте домены:

```bash
sudo cp config/domains.env.example config/domains.env
sudo chown root:root config/domains.env
sudo chmod 0600 config/domains.env
sudoedit config/domains.env
```

Заполните реальные домены, которыми вы управляете. Для примера — четыре разных имени, указывающих A-записями на IP тестового VPS:

```bash
PANEL_DOMAIN="panel.example.net"
SUBSCRIPTION_DOMAIN="sub.example.net"
SELFSTEAL_DOMAIN="node.example.net"
WEB_DOMAIN="web.example.net"
```

Замените `example.net` на свои домены. Не оставляйте example-домены. Добавляйте AAAA-записи только при реально настроенном и доступном IPv6. `WEB_DOMAIN` обязателен для preflight; остальные три значения нужны последующим стадиям eGamesAPI.

### Если домены уже сохранены или их нужно изменить до установки

Все исходные домены установщика хранятся в одном файле репозитория:

```bash
/opt/server-deployment/config/domains.env
```

Установщик читает этот файл при загрузке конфигурации. Поэтому редактировать домены нужно **до** запуска `sudo ./install.sh` (включая `--check`), а не в файлах eGamesAPI или Remnawave вручную.

Откройте сохранённый файл:

```bash
cd /opt/server-deployment
sudo ls -l config/domains.env
sudoedit config/domains.env
```

Изменяйте значения непосредственно в существующих строках, сохраняя имена переменных и формат `KEY="value"`. Основные поля:

```bash
PANEL_DOMAIN="panel.YOUR_DOMAIN"
SUBSCRIPTION_DOMAIN="sub.YOUR_DOMAIN"
SELFSTEAL_DOMAIN="node.YOUR_DOMAIN"
WEB_DOMAIN="web.YOUR_DOMAIN"
```

Дополнительные поля необязательны:

```bash
# Дополнительные SNI-имена, направляемые HAProxy на Xray.
# Не дублируйте PANEL_DOMAIN, SUBSCRIPTION_DOMAIN, SELFSTEAL_DOMAIN или WEB_DOMAIN.
REMNAWAVE_SNI_DOMAINS="sni1.YOUR_DOMAIN,sni2.YOUR_DOMAIN"

# Пустое значение — не менять политику HTTP redirect.
# "all" — перенаправлять все HTTP Host на HTTPS.
# Либо перечислите конкретные домены через запятую.
HTTP_REDIRECT_DOMAINS=""
```

После редактирования проверьте, что файл читается как shell-конфигурация, содержит обязательный WEB_DOMAIN и имеет закрытые права:

```bash
sudo bash -n config/domains.env
sudo grep -nE '^(PANEL_DOMAIN|SUBSCRIPTION_DOMAIN|SELFSTEAL_DOMAIN|WEB_DOMAIN|REMNAWAVE_SNI_DOMAINS|HTTP_REDIRECT_DOMAINS)=' config/domains.env
sudo chown root:root config/domains.env
sudo chmod 0600 config/domains.env
```

Команда `grep` показывает доменные имена. Не используйте её для файлов с секретами; в `domains.env` секретов быть не должно.

Если файл содержит старые или ошибочные значения, не создавайте второй файл и не редактируйте `domains.env.example`: исправьте именно `config/domains.env`. Шаблон `domains.env.example` нужен только для первоначального создания файла.

Проверьте DNS уже для новых доменов:

```bash
for d in "panel.YOUR_DOMAIN" "sub.YOUR_DOMAIN" "node.YOUR_DOMAIN" "web.YOUR_DOMAIN"; do
  echo "===== $d ====="
  getent ahosts "$d" || true
done
```

Замените примеры на реальные FQDN. Все обязательные имена должны разрешаться в ожидаемый публичный IP этого VPS. Если меняете домен после того, как Panel/eGamesAPI уже установлены, изменение `domains.env` само по себе **не** переименовывает существующие URL, сертификаты, reverse proxy или ссылки подписок; это отдельная миграция, не часть предварительной настройки.


## 2. Проверки репозитория до установки

Установите инструменты для полного локального CI-набора:

```bash
sudo apt-get install -y shellcheck python3-yaml
```

Запустите тесты от обычного пользователя из каталога репозитория:

```bash
cd /opt/server-deployment
sudo bash tests/ci-fast.sh
sudo bash tests/ci-integration.sh
```

Оба набора должны завершиться строкой об успешном прохождении. Первый проверяет ShellCheck, Bash-синтаксис, компиляцию Python и быстрые регрессии. Второй запускает интеграционные и filesystem-тесты в локальных тестовых окружениях.

Проверьте конфигурацию и доступность портов:

```bash
sudo ./install.sh --help
sudo ./install.sh --check
sudo ss -lntup
```

На preflight не должно быть ошибок доменов, DNS, неподдерживаемой ОС или занятых обязательных портов. Не освобождайте порт вслепую: сначала установите, какой сервис его слушает.

Перед установкой сохраните текущий nftables ruleset, чтобы после применения можно было сравнить изменения:

```bash
sudo sh -c 'nft -s list ruleset > /root/nftables-before-extended-plus.txt'
sudo chmod 0600 /root/nftables-before-extended-plus.txt
```

## 3. Запустить Extended+

Откройте интерактивный установщик:

```bash
cd /opt/server-deployment
sudo ./install.sh
```

Выберите:

1. Язык интерфейса.
2. **Install**.
3. **Extended+ — защита и whitelist** (пункт 3).
4. Посмотрите список стадий и подтвердите запуск пунктом 1.

До подтверждения профиль показывает стадии:

```text
preflight
backup
system
remnawave
api
adapter
mtproxyl        # optional
haproxy         # optional
validate
routing-protection
warp-masque     # optional
```

Во время установки:

- На System подтвердите установку базовых пакетов.
- В eGamesAPI для этого однохостового профиля выберите **1 → 1**: Install Remnawave Components → Install panel and node on one server. Подтвердите установку после изучения предупреждения о combined Panel + Node.
- Дождитесь post-install audit контейнеров и Nginx hardening.
- На API-стадии Extended+ создайте/проверьте три отдельных least-privilege token через один Panel administrator sign-in: Config Profiles, Subscription Templates и Client Host Inspector. Третий token имеет только read-only scope `hosts:list` и нужен для проверки Host, назначенного Xray Subscription Template.
- Если часть token уже настроена и проходит проверку, установщик переиспользует их. При отсутствии одного или нескольких token потребуется один ввод логина и пароля администратора; пароль не сохраняется.
- MTProxyL, HAProxy и WARP/MASQUE на первом acceptance пропустите, если их установка отдельно не запланирована.
- На Routing & Protection подтвердите понимание host-wide области действия nftables.
- Дождитесь списка Config Profiles, полученного из локального Remnawave Panel API. Выберите номер профиля, активного на RemnaNode этого VPS, и подтвердите выбор вводом `YES`. Не выбирайте профиль, принадлежащий только другому VPS.
- В профиле **Foreign Single** установщик не требует outbound до VPS-A: это не каскадная схема. Server RU Guard проверяет `DIRECT`/`BLOCK` и добавляет свои RU-правила, сохраняя остальную маршрутизацию профиля.
- Опциональная команда `select-vps-a` и флаг `--require-vps-a` предназначены только для отдельной cascade-топологии; не используйте их для обычного single-server acceptance.
- Изучите preview всех трёх компонентов до применения.
- Для каждого из трёх компонентов отдельно введите `APPLY` только после проверки preview.
- Для первого теста автообновление источников в конце лучше оставить выключенным (`N`). Его проверим отдельно после базовой приёмки.

Если обязательная стадия завершилась ошибкой, остановитесь и устраните её перед повторным запуском. Не запускайте повторно весь профиль вслепую, особенно после частичного успешного APPLY.

## 4. Приёмка Panel, контейнеров и API

Проверка контейнеров и health:

```bash
cd /opt/server-deployment
sudo bash checks/remnawave-container-audit.sh
```

Должны быть запущены контейнеры:

- `remnawave-db`
- `remnawave-redis`
- `remnawave`
- `remnawave-nginx`
- `remnawave-subscription-page`
- `remnanode`

Для БД, Redis и Panel audit ожидает Docker health status `healthy`.

Проверка Nginx:

```bash
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo docker exec remnawave-nginx nginx -t
```

Статус API tokens — команды не выводят сами секреты:

```bash
sudo python3 lib/remnawave_api.py status
sudo python3 lib/remnawave_api.py status-client-whitelist
sudo python3 lib/remnawave_api.py list-config-profiles
```

Повторная пакетная настройка Extended+ из интерактивного терминала (если API-стадия ранее не завершилась):

```bash
sudo python3 lib/remnawave_api.py configure-extended-plus
```

Команда переиспользует валидные token, при необходимости запрашивает один admin sign-in и создаёт недостающие token отдельно. Административный пароль и короткоживущий JWT не сохраняются.

Ожидается, что оба token store настроены. Пути хранения по умолчанию:

- `/var/lib/server-deployment/remnawave/api.json`
- `/var/lib/server-deployment/remnawave/client-whitelist-api.json`

Проверьте только владельца и права, не выводя содержимое файлов:

```bash
sudo stat -c '%a %U:%G %n' \\
  /var/lib/server-deployment/remnawave \\
  /var/lib/server-deployment/remnawave/api.json \\
  /var/lib/server-deployment/remnawave/client-whitelist-api.json
```

Ожидаемые права каталога и файлов — `700` и `600`.

Дополнительно:

```bash
sudo docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Image}}'
sudo docker logs --tail 100 remnawave
sudo docker logs --tail 100 remnanode
```

В логах не должно быть постоянных рестартов, ошибок подключения к Panel или ошибок загрузки конфигурации.

## 5. Приёмка Routing & Protection

Базовый статус и активный provider:

```bash
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/protection_manager.py sources-show
```

Проверьте, что ru.zone и generated Client Whitelist существуют и не пустые:

```bash
sudo test -s /etc/nftables.d/ru.zone
sudo test -s /var/lib/server-deployment/routing/generated/client-whitelist.txt
sudo test -s /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
sudo sha256sum \\
  /etc/nftables.d/ru.zone \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
```

Read-only диагностика двух разных Xray-конфигураций и preview компонентов:

```bash
# Client Subscription Template: direct/block, proxy tag и Remnawave Host binding
sudo python3 lib/routing/whitelist/api.py inspect-client-xray

# Server Node Config Profile: DIRECT/BLOCK и реальные серверные outbound-кандидаты
sudo python3 lib/routing/server_guard.py inspect --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"

# Только для cascade-схемы: выбрать upstream outbound до VPS-A
# Для Foreign Single эта команда не нужна
sudo python3 lib/routing/server_guard.py select-vps-a --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"

# Preview всех трёх компонентов
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Вместо `ИМЯ_ВАШЕГО_CONFIG_PROFILE` укажите точное имя из Panel. Клиентский Subscription Template и серверный Config Profile не взаимозаменяемы: у клиента используются `direct`/`block` и `proxy` в подписке; на сервере — `DIRECT`/`BLOCK` и его собственные правила маршрутизации. Отсутствие `proxy` в сохранённом клиентском шаблоне допустимо, если Panel добавляет outbound из назначенного Host через `remnawave.addVirtualHostAsOutbound`. Эта директива не создаёт балансировщик, второй сервер или каскад.

В `host_binding_check.status: PANEL_READY` ожидается хотя бы один Host, связанный с выбранным Xray Template, включённый, видимый и имеющий inbound binding; `excludeFromSubscriptionTypes` должен быть получен и не содержать `XRAY_JSON`. Поле `nodes[]` у Host — только визуальная связь для администратора и не является обязательным условием. При dynamic proxy и провале этого теста Client Whitelist preview должен завершиться ошибкой. `dynamic_proxy_panel_ready: true` подтверждает только состояние Host в Panel, но не соответствие адреса Host целевому Node и не активность inbound на Node. Проверка не подтверждает, что inbound разрешён конкретному пользователю через Squad, и не читает итоговый JSON его подписки: отдельно проверь, что выданная подписка содержит outbound `proxy` и пользователь имеет доступ к Host через Squad. Preview также должен блокировать сочетание динамического и статического outbound с одинаковым тегом `proxy`.

Команда `select-vps-a` и флаг `--require-vps-a` — необязательные инструменты только для каскадной схемы: selector записывает локальную привязку к UUID/имени профиля и тегу outbound с правами `0600`; он не изменяет Config Profile или Panel. При включённом `--require-vps-a` Preview проверяет, что выбранный outbound существует и используется прямым `outboundTag`, через `balancerTag`/префиксный selector либо как первый outbound по умолчанию. Ссылка должна быть достижима до универсального catch-all; при заданном `routing.script` статические правила не считаются подтверждением egress. Для **Foreign Single** это условие отключено. Все три preview должны завершиться без ошибки. Preview не применяет изменения.

Проверка nftables после APPLY:

```bash
sudo nft list table inet rw-guard
sudo nft -a list table inet rw-guard
sudo ls -l \\
  /etc/nftables.d/ru.zone \\
  /etc/nftables.d/ru-guard.nft \\
  /etc/network/if-up.d/ru-guard
sudo sh -c 'nft -s list ruleset > /root/nftables-after-extended-plus.txt'
sudo diff -u /root/nftables-before-extended-plus.txt /root/nftables-after-extended-plus.txt || true
```

В ruleset ожидается принадлежащая проекту таблица `inet rw-guard`. При сравнении убедитесь, что прочие таблицы и ранее существовавшие правила не были неожиданно изменены. Guard управляет только своей таблицей; при обнаружении чужой таблицы с тем же именем он должен отказаться от её перезаписи.

После успешного изменения Xray Config Profile нужно перезапустить локальную Node в согласованное окно обслуживания:

```bash
sudo docker restart remnanode
sudo docker logs --since 10m remnanode
```

Затем проверьте connected/status Node в Panel и протестируйте реальные клиентские подключения. Используйте тестовый профиль и контролируемые endpoint'ы в RU и вне RU; проверяйте фактический egress IP. Проверка `curl` на самом VPS не заменяет клиентский тест через Xray.

Проверка host IPv4/IPv6 egress:

```bash
curl -4 -sS https://api.ipify.org; echo
curl -6 -sS https://api64.ipify.org; echo
```

Отсутствие IPv6-связности может дать ошибку второй команды. Это не означает, что IPv6 защищён: данный nftables Guard IPv6 не фильтрует. IPv6-политику нужно проверять и проектировать отдельно.

Также проверьте подписки всеми пятью форматами, которые обслуживает Client Whitelist: Xray JSON, sing-box, Mihomo, Stash и Clash. Убедитесь, что нужные домены и IP попали в ожидаемые правила, а обычный трафик не сломан.

## 6. Проверить автообновление источников

Сначала оставьте таймер выключенным и запустите ручную проверку:

```bash
sudo python3 lib/routing/source_auto_update.py status
sudo python3 lib/routing/source_auto_update.py run-now
sudo python3 lib/routing/source_auto_update.py report
sudo python3 lib/routing/source_auto_update.py status
```

Ручной `run-now` разрешён и при отключённом timer. Он скачивает актуальный upstream DLC commit и IPdeny ru.zone, валидирует источники, собирает Client Whitelist и сравнивает наборы правил.

Интерпретация результата:

- `NO_CHANGE` — исходные данные уже совпадают. Новый backup point не создаётся.
- `PREPARED` — изменения проверены и автоматически продвинуты локально; должна быть создана резервная копия.
- `REVIEW_REQUIRED` — крупный diff или отсутствующий baseline; ничего не продвигается, кандидат ждёт явного подтверждения.
- `REVIEW_ALREADY_PENDING` — уже существует кандидат на проверку; изучите report прежде чем что-либо делать.
- `FAILED` — остановитесь и изучите текст ошибки; не повторяйте команду многократно без диагностики.

Для `REVIEW_REQUIRED`:

```bash
sudo python3 lib/routing/source_auto_update.py report
sudo python3 lib/routing/source_auto_update.py approve-pending
```

Команда approval интерактивная и требует точного ввода `PROMOTE`. Она меняет только локальные pin/source/generated файлы, не Panel и не firewall. Подтверждайте только после ручной проверки diff.

После `PREPARED` или успешного `approve-pending` снова выполните:

```bash
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Автообновление **не** обновляет Subscription Templates, Xray Config Profiles и nftables. После продвижения локальных источников эти preview нужно изучить отдельно; live APPLY остаётся самостоятельным действием.

## 7. Проверить ручной rollback

Проверяйте rollback только на тестовом VPS и только сразу после результата `PREPARED` или успешного `approve-pending`, когда отчёт содержит путь к новому backup point.

**Не запускайте rollback, если последний запуск вернул `NO_CHANGE`**: в этом случае новая резервная копия не создавалась, и `rollback-latest` может выбрать более старое обновление.

Команда интерактивная, требует root и точного ввода `ROLLBACK`:

```bash
sudo python3 lib/routing/source_auto_update.py rollback-latest
```

После подтверждения проверьте:

```bash
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo sha256sum \\
  /etc/nftables.d/ru.zone \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Rollback возвращает предыдущий provider pin, ru.zone, generated Client Whitelist + sidecar и предыдущий DLC checkout. Он не возвращает Panel Subscription Templates, Xray Config Profile, nftables или фактический runtime Node. Он отказывается работать при pending candidate, изменённых после promotion файлах или некорректной резервной копии.

## 8. Проверить systemd timer

Для отдельного теста установки timer включите weekly schedule:

```bash
sudo python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
sudo systemctl is-enabled server-deployment-routing-sources.timer
sudo systemctl is-active server-deployment-routing-sources.timer
sudo systemctl list-timers --all | grep server-deployment-routing-sources
sudo systemctl cat server-deployment-routing-sources.service
```

Ожидается enabled/active. Weekly расписание: понедельник 04:23 UTC с рандомизированной задержкой до 30 минут. Чтобы проверить фактический service run не дожидаясь расписания:

```bash
sudo systemctl start server-deployment-routing-sources.service
sudo systemctl status server-deployment-routing-sources.service --no-pager
sudo journalctl -u server-deployment-routing-sources.service -n 100 --no-pager
```

Отключите timer после проверки или оставьте включённым только по осознанному решению:

```bash
sudo python3 lib/routing/source_auto_update.py configure --disable
sudo systemctl is-enabled server-deployment-routing-sources.timer || true
sudo systemctl is-active server-deployment-routing-sources.timer || true
sudo python3 lib/routing/source_auto_update.py status
```

После `--disable` status должен показывать `enabled: false`, timer — inactive. Если настройка systemd завершается ошибкой, конфигурация должна остаться fail-closed (`enabled: false`).

## 9. Проверка после перезагрузки

На отдельном VPS, после snapshot и только в согласованное окно:

```bash
sudo reboot
```

После повторного подключения:

```bash
cd /opt/server-deployment
sudo bash checks/remnawave-container-audit.sh
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo docker ps --format 'table {{.Names}}\\t{{.Status}}'
sudo nft list table inet rw-guard
sudo systemctl status server-deployment-routing-sources.timer --no-pager
sudo python3 lib/routing/source_auto_update.py status
```

Проверьте, что контейнеры восстановились, таблица Guard присутствует, timer в ожидаемом состоянии, Panel и локальная Node доступны, а реальные клиентские тесты проходят.

## 10. Финальный acceptance

- [ ] VPS — отдельный чистый Debian/Ubuntu test host, snapshot сделан.
- [ ] Клонирована ветка PR #70 `reconcile/ownership-whitelist-lifecycle-2026-12-22`; code/workflow baselines `6663daf` / `32a5116` и source/test baseline `f5bed8c` с tree `b9d99b30...` являются предками `HEAD`. Workflow action SHA проверены. `tests/test-manifest.json` имеет точный pinned blob SHA `3263794c78af6a84066f1bbce9bf16f0501e7220`; после baseline `f5bed8c` изменены только этот checklist и manifest. Рабочее дерево чистое. Live acceptance выполняется только на отдельном disposable test VPS после отдельного согласования.
- [ ] `tests/ci-fast.sh` завершился успешно.
- [ ] `tests/ci-integration.sh` завершился успешно.
- [ ] Все четыре домена разрешаются в ожидаемый адрес.
- [ ] `install.sh --check` завершился без ошибок.
- [ ] eGamesAPI Panel + Node установлены; все шесть ожидаемых контейнеров запущены; health БД/Redis/Panel — healthy.
- [ ] Nginx `server_tokens off;` присутствует, `nginx -t` проходит.
- [ ] Config Profile и Client Whitelist API tokens настроены/проверены через один admin sign-in при необходимости; scopes разделены, права файлов 0600.
- [ ] Config Profile выбран по номеру из локального Panel API; подтверждено, что он активен на этой Node.
- [ ] Все три preview прошли; каждый APPLY применён отдельно и успешно.
- [ ] Node перезапущена; в Panel она connected; проверены клиентские подписки и реальные egress.
- [ ] Таблица `inet rw-guard` присутствует; прочие nftables таблицы не изменились неожиданно.
- [ ] Проверено восстановление контейнеров и Guard после reboot.
- [ ] Auto-update проверен через `run-now`; mode и diff изучены.
- [ ] На тестовом VPS проверен rollback после свежего `PREPARED`.
- [ ] Weekly timer активен только если его включение действительно требуется.
- [ ] Независимый VPS snapshot и все результаты приёмки сохранены.

## 11. Диагностика

Быстрый набор команд для сбора состояния без вывода секретов:

```bash
cd /opt/server-deployment
git status --short
git branch --show-current
git rev-parse HEAD
sudo ./install.sh --check
sudo bash checks/remnawave-container-audit.sh
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo python3 lib/remnawave_api.py status
sudo python3 lib/remnawave_api.py status-client-whitelist
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/source_auto_update.py status
sudo systemctl status server-deployment-routing-sources.timer --no-pager
sudo journalctl -u server-deployment-routing-sources.service -n 100 --no-pager
sudo nft list table inet rw-guard
sudo ss -lntup
```

Перед отправкой диагностического вывода кому-либо проверьте его на публичные/частные IP, домены и другие сведения об инфраструктуре. Никогда не прикладывайте содержимое API token JSON, admin пароль, subscription UUID, приватные ключи или полный Docker environment.
