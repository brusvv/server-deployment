# Дополнение к аудиту веток и плану консолидации

**Дата:** 04.12.2026  
**Репозиторий:** `brusvv/server-deployment`  
**Рабочая ветка:** `test/ci-suite-separation`

Это дополнение фиксирует последнюю проверку PTY orchestration, новый поведенческий тест обязательной системной стадии и актуальное состояние candidate branch на момент подготовки документа.

## 1. Что исправлено в PTY-тестах

При повторном чтении тестов обнаружено, что `language_selector.py` и `management_menu.py` передавали буквальные последовательности обратный слеш + n вместо реальных символов перевода строки. Ввод в PTY и строки тестовых конфигурационных файлов исправлены.

Это устраняет дефект тестового ввода, но само по себе не является доказательством успешного прогона сценариев.

## 2. Новый поведенческий тест обязательной системной стадии

Добавлен `tests/installer-system-guard.py`. Он копирует реальные `modules/01-system.sh` и `lib/common.sh` во временный каталог, запускает модуль в PTY в режиме run и отвечает `n` на подтверждение установки обязательных системных пакетов.

Команды `apt-get` и `install` подменяются тестовыми исполняемыми файлами, которые фиксируют факт вызова.

**Ожидаемый результат:**
- код завершения 1;
- явное сообщение об отказе от обязательной системной подготовки;
- ни `apt-get`, ни `install` не запускались.

Таким образом, отказ проверяется исполнением реального модуля, а не поиском строки в исходнике. Это покрывает только негативный путь. Успешная установка пакетов, изменения Ubuntu и полная установка по-прежнему требуют отдельной disposable-VM приёмки.

Тест включён в `tests/ci-integration.sh`; его синтаксис включён в `py_compile` в `tests/ci-fast.sh`. Статическая проверка соответствующей строки удалена из `tests/installer-contracts.py`. Остальные source-text assertions пока остаются и по-прежнему классифицируются как static/source-level evidence.

## 3. Обновлённый манифест

| Показатель | Значение |
|---|---:|
| Тестовых записей | 21 |
| Недостающих acceptance-требований | 11 |
| Active | 10 |
| Completed | 8 |
| Needs update | 3 |
| Fast suite | 8 |
| Integration suite | 13 |

Новый evidence level: `pseudo_terminal_and_fake_commands`.

Lifecycle не равен результату запуска. Общий статус манифеста остаётся **NOT_RUN**.

## 4. Текущее состояние ветки

Последний проверенный кодовый/test HEAD перед добавлением этого документа и основного плана в репозиторий:

`482b76af4ec06fa1bf1444328829c29632f84db6`

Сравнение с `docs/structured-documentation` на этой точке:
- 58 commits ahead;
- 0 commits behind;
- 23 изменённых файла.

Это отдельная ветка тестовой инфраструктуры, не утверждённая release/integration цель. Никакие feature-ветки не сливались, refs не перемещались, ветки не удалялись.

## 5. CI и ограничения проверки

Для точного SHA `482b76af4ec06fa1bf1444328829c29632f84db6` GitHub API не вернул workflow run или commit status check. Найденные более ранние runs для этой ветки завершились `cancelled`; они не подтверждают успешность текущего кандидата.

Локальный git clone не состоялся: среда выполнения не смогла разрешить `github.com` через DNS. Поэтому полный локальный запуск fast и integration suite не выполнялся. Отдельно выполнялась только проверка синтаксиса нового Python-теста через `compile()`; она не заменяет запуск теста.

Нельзя ставить PASS для указанного SHA. Статус остаётся **NOT_RUN**. После документальных коммитов SHA изменится; CI нужно проверять повторно на новом точном HEAD.

## 6. Следующие шаги

1. Получить завершённый CI run на актуальном HEAD и проверить логи обоих jobs, а не только общий conclusion.
2. Исправить все реальные ошибки, обнаруженные CI.
3. Заменять оставшиеся хрупкие source-text assertions поведенческими тестами с fake-командами, fixtures и PTY.
4. Провести Standard и Extended install на disposable Ubuntu.
5. Провести Backup/Restore fault-injection на временной файловой системе или VM.
6. Провести Cascade A → B с проверкой реального клиентского трафика.
7. Только после CI и acceptance review утверждать integration target.
8. Слияние и удаление веток выполнять отдельно и только после проверки unique commits и PR state, а удаление — после явного подтверждения владельца.

---

Связанные документы:
- [Основной план аудита и консолидации](BRANCH_AUDIT_AND_CONSOLIDATION_PLAN.md)
- [Аудит документации](DOCUMENTATION_AUDIT.md)
- [Журнал решений](DECISION_LOG.md)
- [Каталог тестов](../05_quality/TEST_CATALOG.md)


## 7. Первый успешный CI run и исправленные причины падения

Run [#47247647323](https://github.com/brusvv/server-deployment/actions/runs/47247647323) на SHA `7a78fd701966f1ac17081c8564abd65b6789c156` завершился failure в обоих jobs по двум независимым причинам:

1. Fast suite: `require_order()` в `installer-contracts.py` искал первое вхождение каждого фрагмента во всём файле. В HAProxy-модуле более ранний `exit 10` относится к отсутствующим prerequisites, а не к ветке `READY == 0`. Проверка ошибочно считала исходник нарушающим порядок. Исправлено последовательным поиском каждого следующего фрагмента после предыдущего.
2. Integration suite: после restore тест пытался обычным пользователем перезаписать `fixture/config/services.env`, хотя restore корректно восстановил архивный файл и каталог с root ownership. Исправлено записью тестовой конфигурации через `as_root install`. Права восстановления не ослаблялись.

После этих исправлений run [#47247894476](https://github.com/brusvv/server-deployment/actions/runs/47247894476) на exact SHA `4b26a1fcc07bf49058160f557dad8a18fa6fe50a` завершился **success** по обоим jobs:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.

В успешных логах явно подтверждены:
- PTY menu/profile/language/bridge wizard;
- mandatory system-stage decline guard;
- eGamesAPI local Exit и bridge adapters/integration;
- Nginx hardening и container health/image audit;
- common/stage logging и MTProxyL installer guard;
- Backup dry-run, archive validation, create/list/restore safety;
- bootstrap refresh;
- ShellCheck, Python compile, manifest validation, port/domain/cascade checks, installer contracts и WARP/MASQUE unit tests.

Manifest обновлён: `run_status.result = PASS`, `last_verified_sha = 4b26a1fcc07bf49058160f557dad8a18fa6fe50a`. Это доказательство относится только к указанному SHA и этим двум CI jobs. Оно не подтверждает VM/two-node/live acceptance. Более поздние commits требуют собственной CI проверки.


## 8. Повторная проверка после публикации документов

После добавления основного плана и этого дополнения в репозиторий, а также после добавления ссылок на них в `docs/06_history/README.md`, выполнен повторный workflow:

[GitHub Actions run #47248040304](https://github.com/brusvv/server-deployment/actions/runs/47248040304)  
Exact SHA: `c63ff3c95f2406ba8d2d544458315b3427866b90`

Оба jobs завершились успешно:
- Fast and static regressions — success.
- Integration and filesystem regressions — success.

Следовательно, CI прошёл и на документально обновлённой точке кандидата. Manifest обновлён, чтобы `run_status.last_verified_sha` указывал на этот exact SHA. Это подтверждает только два CI jobs; disposable Ubuntu install, Backup/Restore fault-injection, Cascade A → B, live Panel/API, Cloudflare egress и production acceptance ещё не выполнены.


## External installer failure propagation — 04.12.2026

Поведенческие PTY-тесты eGamesAPI и MTProxyL расширены:

- eGamesAPI: отказ оператора останавливает обязательную стадию до Git-загрузки; успешный hand-off запускает post-install container/Nginx checks; ненулевой exit code внешнего installer передаётся без изменения, а post-install checks после его ошибки не выполняются.
- MTProxyL: успешный hand-off сохраняет TTY; ненулевой exit code внешнего installer передаётся без изменения и не маскируется сообщением об успешном завершении.
- Для обоих hand-off сохраняется отдельная проверка отказа в headless-режиме до запуска внешнего installer.

Тесты используют только fake installers и fake Git/Docker/check commands. Реальные upstream installers, сеть и сервисы VPS не запускаются.

CI:
- Run [#47264762518](https://github.com/brusvv/server-deployment/actions/runs/47264762518), exact SHA `bac2f46bd428251067bd44aca09c28776458cbae`: оба job завершились success; integration log подтверждает оба PTY hand-off tests.
- Run [#47264818147](https://github.com/brusvv/server-deployment/actions/runs/47264818147), exact SHA `a0aa9645a672125b6c38d84d99c4e936de3629f8`: оба job завершились success после обновления каталога тестов.

Manifest фиксирует PASS для последнего exact HEAD из этих запусков. Последующий коммит обновления manifest — документационный; он не меняет исходники или тесты. Это не заменяет disposable Ubuntu acceptance, live eGamesAPI compatibility или полный MTProxyL installer acceptance.


## User Migration API fixtures — отдельная feature-ветка

На `feature/remnawave-user-migration` добавлен изолированный mock API fixture suite и workflow. Проверяется реальная Bash migration function в PTY; Docker и HTTP API заменены fake commands, внешние панели и сеть не используются.

Сценарии: dry-run без POST/journal; partial Apply с одним успешным и одним неуспешным POST; повторный Apply с reconciliation уже созданного пользователя и retry только неуспешной записи; target conflict; missing Internal Squad; journal 0700/0600 и очистка временного curl config.

Во время этих тестов выявлен и исправлен дефект exact reconciliation: jq helper ссылался на `$target` из внешнего scope без передачи аргументом. Теперь `$source` и `$target` передаются явно. Это позволяет корректно распознать уже созданную совпадающую запись после partial Apply, не ослабляя conflict checks.

Подтверждение:
- Fixture workflow [#47265781173](https://github.com/brusvv/server-deployment/actions/runs/47265781173) — success на migration HEAD `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2`.
- Shell checks [#47265781335](https://github.com/brusvv/server-deployment/actions/runs/47265781335) — success на том же SHA.

Migration branch остаётся отдельно: 34 commits ahead / 408 behind относительно candidate. Нет live Panel API/schema acceptance, concurrency guard, manager integration и автоматического rollback частичного Apply. Переносить legacy `manage.sh` нельзя; интеграция должна быть отдельным пунктом современного multilingual manager.
