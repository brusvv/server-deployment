# Delivery Control — Extended Runtime Acceptance / MUP

**Обновлено:** 2026-12-24  
**Verdict:** `MUP_NOT_READY`  
**Canonical после merge PR #74:** `d799f70f1af9f3d68efa643f0f8531b7919990fa`  
**Product code baseline для runtime acceptance:** `7d7437e125b1a4237ce8324de2dbc156eaa5c531`  
**Acceptance harness commit:** `c196b6119fec66c3295feeba8dcdd7b561e0d660`  
**PR #73:** MERGED, merge commit `8c9319acabff7b618c28b774bd93c25a170fbcd8`.  
**PR #74:** MERGED, merge commit `d799f70f1af9f3d68efa643f0f8531b7919990fa`.  
**main:** `1d32629310802c770547aa352c16e7908cff7378` — не изменён.  
**PR #70:** OPEN / Draft / `mergeable=false`; интеграция не начиналась.

## 1. Live snapshot and CI

- Canonical branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- PR #74 был открыт относительно Canonical `7d7437e...`, 5 файлов / 25 коммитов, обычный merge commit без squash/rebase.
- Exact-head PR checks на `21721024aa2c4c2c6db662a4de89412ddfd5d79f`: Fast/static PASS и Integration/filesystem PASS. Workflow: https://github.com/brusvv/server-deployment/actions/runs/51479454306.
- Post-merge checks на `d799f70f1af9f3d68efa643f0f8531b7919990fa`: Fast/static PASS и Integration/filesystem PASS. Workflow: https://github.com/brusvv/server-deployment/actions/runs/51479938087.
- Integration CI установил HAProxy, скачал официальный Xray и проверил опубликованный SHA-256. Это CI, не Ubuntu 24.04 runtime acceptance.
- PR #73 merge commit `8c9319a...` остаётся предком Canonical.
- Единственный открытый PR — #70. `main` остался на исходном SHA.

## 2. Infrastructure blocker — DigitalOcean

Read-only snapshot подключённого DigitalOcean account на 2026-12-24:
- Account status: `warning`.
- Droplet limit: 3.
- Provider message: maximum allowed Droplets reached.
- Droplet listing вернул пустой список — это не отменяет account-level warning.
- Balance: USD 0.00; SSH keys и Cloud Firewalls не перечислены.

**Результат:** отдельная VM не создана; Droplet, firewall, tag, snapshot и расходы отсутствуют. Provisioner fail-closed: до любых provider mutations требует account status `active` и доступную квоту. Обходить warning или пробовать создать Droplet напрямую запрещено.

Owner prerequisites:
1. Устранить account warning / Droplet limit в DigitalOcean control panel.
2. Создать отдельный test ed25519 keypair; private key хранить только локально, mode 0600. Загрузить passphrase-protected key в `ssh-agent`.
3. Указать собственный текущий IPv4 как `/32`.
4. Проверить доступ к provider console и restore workflow.
5. Запустить `bash scripts/provision-runtime-acceptance-do.sh --plan`; `--execute` потребует `CONSOLE_VERIFIED` и typed `CREATE <name>`.

## 3. VM sizing and network boundaries

Remnawave Panel upstream: минимум 2 CPU / 2 GB RAM / 20 GB storage; рекомендация — 4 CPU / 4 GB. Node минимум 1 CPU / 1 GB. Эти значения не покрывают полный combined eGamesAPI Panel + Node + DB + Valkey + subscription + Docker + Xray + proxy stack. См. https://docs.rw/install/requirements/.

| Profile | Resources | Use |
|---|---:|---|
| Minimum floor | 2 vCPU / 4 GB RAM / 40 GB SSD | Только ранние install/preflight checks; не рекомендуемый полный acceptance size. |
| Recommended single-host runtime test | **4 vCPU / 8 GB RAM / 160 GB SSD** | Рекомендуется для полного Extended combined-mode rehearsal. DigitalOcean Basic size `s-4vcpu-8gb`. |

Провайдерская цена на момент проверки: 4 vCPU / 8 GiB / 160 GiB — около USD 48/month; snapshot storage billed separately. Перепроверить цену в provider console перед созданием: https://www.digitalocean.com/pricing/droplets.

Provisioning:
- `scripts/provision-runtime-acceptance-do.sh` — plan-by-default, явный `--execute`.
- Использует public Ubuntu 24.04 amd64 image `ubuntu-24-04-x64`, регион `fra1`, рекомендуемый size `s-4vcpu-8gb`.
- Создаёт Cloud Firewall до Droplet; initial inbound — только TCP/22 от одного operator IPv4 `/32`; outbound TCP/UDP/ICMP.
- Проверяет account status/quota, image/region/size, clean Git checkout и соответствие SSH public/private key до provider mutations.
- Проверяет Ubuntu `24.04`, `amd64`, CPU/RAM/disk, SSH и listener baseline; делает graceful shutdown, baseline provider snapshot, power-on и повторный SSH test.
- Записывает image ID, Droplet ID, IP, firewall ID, key fingerprint, snapshot ID и checkout SHA локально с ограниченными правами. Не сохраняет DO API token, private key или application secrets.
- Provisioner не устанавливает Docker/Panel/Node/MTProxyL/Xray/HAProxy и не открывает :80/:443/:24443/:24444.

Pinned eGamesAPI commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` включает host UFW: allow SSH port и local TCP/443, затем UFW enable. Это не внешняя доступность: provider Cloud Firewall остаётся SSH-only. Для Panel UI во время ручной настройки нужен временный TCP/443 только от operator `/32`, после Panel/Node read-back правило удаляется.

Сертификаты: предпочтителен DNS-01 с отдельным test-zone token. Если выбран HTTP-01, TCP/80 открывается временно только на время challenge и закрывается после issuance. Для Stage G TCP/24443 и TCP/24444 открываются временно только от test-client `/32`; после проверки закрываются. Port 1443 всегда остаётся loopback-only. Public :443 не передаётся HAProxy в этом acceptance.

## 4. Runtime acceptance status

Выполнение на disposable Ubuntu Server 24.04 VM не началось. Все стадии — `NOT_RUN`; source inspection и CI не повышают их до PASS.

| Stage | Status | Missing evidence |
|---|---|---|
| A — Clean Install | NOT_RUN | Нет VM/image ID/snapshot/real installer log. |
| B — Network Adapter | NOT_RUN | Нет live Panel Config Profile / Node / listener read-back. |
| C — MTProxyL | NOT_RUN | Нет установленного pinned release, process, systemd и :24443 owner evidence. |
| D — Xray | NOT_RUN | Нет фактического Xray version/process и loopback :1443 owner. |
| E — HAProxy | NOT_RUN | Нет живого binary/config/unit, syntax/read-back на Ubuntu VM. |
| F — SNI READY/activation | NOT_RUN | Нет typed READY, manager apply/read-back и rollback evidence. |
| G — Real client traffic | NOT_RUN | Нет VLESS/REALITY, direct MTProto и SNI-fallback client sessions с server-side correlation. |
| H — Restart/reboot | NOT_RUN | Нет service restart, reboot, listener ownership и post-reboot traffic. |
| I — Repeat install | NOT_RUN | Нет TUI rerun/guard side-effect comparison на snapshot clone. |
| J — Controlled failure/recovery | NOT_RUN | Нет fault injection, restore clone и verified recovery. Неподдерживаемые deterministic injections остаются DEFERRED. |

### Prepared artifacts

- `docs/05_quality/EXTENDED_RUNTIME_ACCEPTANCE_RUNBOOK.md` — A–J, точные project commands, expected exits, evidence, temporary firewall exceptions, rollback, topology limits.
- `docs/05_quality/DIGITALOCEAN_RUNTIME_VM_PROVISIONING.md` — owner prerequisites, resource selection, provisioning, snapshot and cleanup.
- `scripts/provision-runtime-acceptance-do.sh` — guarded DigitalOcean provisioning.
- `scripts/extended-runtime-evidence.sh` — read-only evidence collector.

Evidence collector:
- создает root-owned evidence directory mode 0700, файлы 0600 и SHA256 manifest;
- пишет per-command exit codes, фиксирует пропущенные утилиты как ненулевой exit (например 127), не превращает их в PASS;
- собирает OS, kernel, architecture, resources, routes, DNS, sockets/listeners, package versions, service/container state, firewall rules and config file hashes;
- не читает Docker environment, systemd Environment, секретные файлы или содержимое `domains.env`/`services.env`; не раскрывает Panel tokens, passwords, UUIDs или private keys;
- не содержит install/restart/stop/firewall apply/Panel mutation. Единственные writes — локальный evidence bundle и его hash manifest.

Статический/ShellCheck и GitHub CI PASS не являются runtime доказательством.

## 5. Product topology and remaining release gates

- `remnawave-extended` сейчас использует pinned eGamesAPI combined Panel + local Node flow. Upstream README называет этот проект educational/not-for-production; eGamesAPI и Remnawave предупреждают, что combined same-host topology не является рекомендуемой production topology.
- Current Extended profile не оркестрирует split Panel-only + Node-only deployment. Минимальный production-supported путь требует отдельного Panel host и Node host, Node secret/connection, heartbeat, assigned Config Profile, inbound read-back, restart и реальный client traffic. Это отдельный конкретный gate; не выдавать combined-mode acceptance за production readiness.
- Network Adapter — `MANUAL_REQUIRED`, не автоматическое изменение Config Profile/Node.
- SNI manager exclusively owns typed READY, paired PROXY flags, preflight, apply, post-readback and rollback. Не выставлять flags/markers вручную; не включать PROXY автоматически.
- Resume after reboot must revalidate live Xray listener/process, not trust stale ACTIVE.
- eGamesAPI install-state guard — fresh-install-only; существующие/частичные Panel/Node paths/containers/volumes вызывают `RECOVERY_REQUIRED` exit 20. Automatic resume не реализован; повторный TUI install ещё не принят.
- Backup/Restore Apply остаётся DISABLED до отдельной transaction/recovery acceptance.
- PR #70 remains OPEN/Draft/mergeable=false; ownership/client-whitelist drift and rollback safety work must not be integrated by this runtime-gate task.

## 6. MUP verdict and blockers

**MUP_NOT_READY.**

P1:
1. DigitalOcean account warning/quota блокирует создание disposable VM.
2. Нет Clean Install / runtime traffic / reboot / repeat install / fault-recovery evidence.
3. Production-supported split Panel/Node flow не реализован и не проверен.
4. Repeat-install recovery остаётся fresh-install guard; автоматического resume нет.

No production server, credentials, Panel, Node, firewall, SNI flags or public ingress were touched.

## 7. Branch disposition

Сравнение веток относительно Canonical merge commit `d799f70f1af9f3d68efa643f0f8531b7919990fa`:

### SAFE_TO_DELETE (не удалены)

- `work/extended-runtime-acceptance-20261224` — 0 ahead / 1 behind; PR #74 merged.
- `work/aud06-final-security-hardening-20261223` — 0 ahead / 107 behind.
- `work/aud06-readback-hardening-20261223` — 0 ahead / 134 behind.

GitHub connector не предоставляет branch-delete action; ветки не удалялись.

### MUST_KEEP

- `feature/mtproxyl-haproxy-nginx-inspector` — Canonical Integration.
- `main` — default branch, SHA unchanged.
- `reconcile/ownership-whitelist-lifecycle-2026-12-22` — 589 ahead / 181 behind; открытый PR #70.
- `feature/ownership-provenance-lifecycle` — 278 ahead / 434 behind; уникальная ownership реализация.
- `feature/client-whitelist-transaction-lifecycle` — 243 ahead / 434 behind; уникальная Client Whitelist реализация.

### NEEDS_AUDIT

- `feature/remnawave-user-migration` — 88 ahead / 2893 behind; уникальные migration changes.
- `fix/warp-local-panel-api` — 22 ahead / 4150 behind; unique changes требуют отдельного решения.

`fix/proxy-stack-deferred-sni-resume-2026-12-23` отсутствует в текущем live branch listing. Уникальные ветки не удалять автоматически.

## 8. Single next action

**Owner action:** разрешить DigitalOcean account warning/Droplet quota и выполнить `bash scripts/provision-runtime-acceptance-do.sh --execute` с отдельным test SSH keypair, operator IPv4 `/32` и подтверждённым provider console. После создания baseline snapshot начинать Stage A на продуктовой базе `7d7437e...`.



---

## 7. Client Whitelist Crash Recovery checkpoint — 2026-12-25

This addendum supersedes older branch/PR status statements above for the Client Whitelist recovery workstream only. It does not revise the broader MUP/runtime scope.

### Current GitHub snapshot

- Default branch `main`: `1d32629310802c770547aa352c16e7908cff7378`.
- Canonical Integration `feature/mtproxyl-haproxy-nginx-inspector`: `d87d0604994d71f1f21bcc5ab03ce5015a40a248`.
- PR #83: OPEN / Draft / mergeable; head `27c70a1a71adfc961e5f8f02a79163c7557883c2`. Do not merge before independent review gates.
- PR #70: OPEN / Draft / mergeable=false; no merge.
- Self-review base: `audit/pr83-self-review-20261225` @ `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba`.
- Agent 2 recovery branch: `feature/client-whitelist-crash-recovery-agent2-20261225` @ `19fd7d4c43628955a9ff9f920913155274706c35`.
- Authoritative recovery working branch: `feature/client-whitelist-crash-recovery-20261225`. The tested source/test baseline is `649eba5916b7878fc5a703fb9ac2860f63820aec`; subsequent commits on this branch are documentation/manifest checkpoints only. Resolve the live branch tip before any further operation.
- The working branch and Agent 2 are diverged from common base `c605f66a...`; compare counts are intentionally not pinned in this document because each documentation checkpoint changes them. Agent 2 branch is retained; no branch deletion, force push or merge was performed.

### Verified recovery-branch CI

The source/test HEAD `649eba5916b7878fc5a703fb9ac2860f63820aec` passed Push workflow [51758025985](https://github.com/brusvv/server-deployment/actions/runs/51758025985):
- Fast/static: SUCCESS.
- Integration/filesystem: SUCCESS.
- Fast logs explicitly show `Client Whitelist API discovery, preview, apply, rollback and lifecycle tests passed` and `Client Whitelist crash-recovery contract tests passed`.

The following documentation/manifest-only commit updates this checkpoint and the recorded test status. It does not change the tested source/test tree.

### F-02 status — OPEN

Implemented and fixture/CI-tested:
- durable transaction journal and explicit recovery preview/action;
- APPLY/DISABLE compensation and COMMIT_INTENT handling;
- BEFORE/AFTER/BOTH/THIRD/UNKNOWN classification;
- malformed journal is read-only: original lifecycle/journal bytes are preserved and only adjacent diagnostic evidence is written;
- DISABLE final all-resource read-back before COMMIT_INTENT;
- sidecar private-file owner/mode, symlink and hardlink checks;
- subprocess SIGKILL with a disk-backed fake Panel after recovery compensation PATCH and after the public DISABLE PATCH;
- regression preservation of the prior F-01/F-03/F-04 rollback protections.

Still blocking closure:
1. Sidecar journal uses canonical JSON fingerprints, not exact raw-byte fingerprints. Whitespace/key-order-only byte changes with identical JSON are not distinguished. Exact raw-byte before-image capture/restore is not implemented.
2. The full requested fault-injection matrix is incomplete: multiple-template APPLY/DISABLE interruption at every PATCH boundary, timeout-after-commit, SIGKILL after read-back before journal update, during sidecar publication, and immediately before ACTIVE/OFF state write still need explicit evidence.
3. Disposable Ubuntu 24.04 VM and live Panel acceptance remain NOT_RUN.

### F-05 status — OPEN

The project client uses GET/compare/PATCH and local lifecycle locking. No deployed-Panel server-side ETag/If-Match, revision predicate, conditional PATCH or server-enforced mutation lock has been proven. Do not call this CAS.

### Runtime and release gates

- Disposable Ubuntu 24.04 VM acceptance: NOT_RUN.
- Live Panel acceptance: NOT_RUN; no live Panel operation was attempted.
- Independent Code Review: NOT_RUN / unavailable in the previous review-service attempt; self-review is not independent review.
- Separate Security Review: NOT_RUN.
- No merge into Canonical, PR #83 or `main`.
- No production VPS, Docker, Xray, Nginx, Remnawave, HAProxy, firewall, SSH, nftables, routes or `config/domains.env` was changed.

### Decision

Keep the recovery branch isolated and authoritative for the next implementation pass. Do not close F-02/F-05, do not integrate into PR #83 or Canonical, and do not claim Runtime Acceptance or MUP. Next work is exact raw-byte sidecar provenance followed by the remaining fault-injection matrix and exact-head CI.
