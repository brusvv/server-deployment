> **Current checkpoint — 2027-01-01.** The authoritative execution and acceptance status is now maintained in [VPS2_CURRENT_EXECUTION_PLAN.md](../01_project/VPS2_CURRENT_EXECUTION_PLAN.md). Working branch: `work/vps2-extendedplus-final-audit-20261229`; code/test baseline: `0bc3e87660fb2a17579d9faa22bfe424cae4d3da`; GitHub Actions #9594: Fast/static PASS and Integration/filesystem PASS. Subsequent checkpoint commits are documentation-only; verify the live branch ref before further work. Runtime acceptance remains NOT_RUN. The historical checkpoints below are not current branch or release-policy statements.

---

> **Historical snapshot — not the live branch/PR inventory.** This document was last refreshed on 2026-12-24 and contains appended Client Whitelist checkpoints through 2026-12-26. Its PR #70 OPEN status, older Canonical SHA, branch classifications and VM pins are superseded. Current integration direction as of 2026-12-27: PR #84 (`work/pr83-remediation-20261227`) → Canonical `d87d0604994d71f1f21bcc5ab03ce5015a40a248`; PR #70 is closed as superseded and not merged. Use the current PR #84 description and the repinned Ownership VM runbook for live disposition. Runtime acceptance remains NOT_RUN.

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

## Client Whitelist F-02 raw-byte recovery and branch consolidation — 2026-12-25

**Authoritative isolated branch:** `work/client-whitelist-recovery-audit-20261225`
**Code/test checkpoint:** `f7d306d1dbf6140cc0bc0d5e4fe3b7b28b040475`
**Manifest checkpoint:** `51d283d210a95e0a9b21589aebe79c8639508d62`
**Branch checkpoint:** `e5eea45ddc08e3d19f2ad85f26774aeeb51f5fa8`
**Current docs-only backlog commit:** `5f73e71ea19a3d6b46b8687fe7f8ece9d0fb07bb`

### F-02 delivery evidence

Push #8957 (`51784944058`) passed on exact source/test SHA `f7d306d1dbf6140cc0bc0d5e4fe3b7b28b040475`:
- Fast/static `160092826790`: SUCCESS.
- Integration/filesystem `160092826406`: SUCCESS.
- Fast logs include Client Whitelist API lifecycle tests and crash-recovery contract tests passed; the suite ran 23 unittest tests (OK).
- Integration logs include `Integration/local regression suite passed.`

The F-02 implementation now uses schema-v2 raw-byte sidecar identity and backups, binds APPLY and DISABLE backup path/hash before transaction mutations, verifies backup/template/sidecar images before recovery, performs raw-byte compare/exchange through Linux renameat2 with file/directory fsync and exact read-back, and rejects THIRD/UNKNOWN without automatic writes.

Subprocess/fault evidence includes:
- five independently SIGKILLed APPLY template PATCH ordinals;
- five independently SIGKILLed DISABLE template PATCH ordinals;
- UPDATE from an existing ACTIVE checkpoint;
- APPLY after PATCH before read-back and after read-back before PATCH_VERIFIED;
- APPLY sidecar publication crash and pre-ACTIVE checkpoint crash;
- DISABLE backup-before-journal, journal-before-first-PATCH, after sidecar restore, before COMMIT_INTENT and before OFF checkpoint;
- recovery compensation after a raw sidecar exchange in a separate process;
- raw same-JSON/different-byte THIRD classification, corrupt APPLY/DISABLE backup, repeat recovery, fsync/renameat2 failures and concurrent replacement.

**F-02 status: IMPLEMENTATION AND CI VERIFIED; INDEPENDENT REVIEW PENDING.** This does not claim independent Code Review or Security Review. Runtime Acceptance is separate and remains NOT_RUN.

### Separate release gates

- F-05 remains OPEN: the reviewed Remnawave backend PATCH path exposes no demonstrated server-side ETag/If-Match/revision predicate or transaction lock.
- Disposable Ubuntu Server 24.04 Runtime Acceptance: NOT_RUN.
- Live Panel acceptance: NOT_RUN and not authorized.
- Canonical Integration, PR #83, PR #70 and main were not changed. No branch was deleted, archived, force-pushed, reset or rebased.
- Integration completion for this recovery workstream: 0% (no merge authorized/performed).
- MUP: NOT READY.

### Branch consolidation disposition

Thirteen refs were re-enumerated against Canonical `feature/mtproxyl-haproxy-nginx-inspector` at `d87d0604994d71f1f21bcc5ab03ce5015a40a248`. At the branch-consolidation snapshot, authoritative Working HEAD was `d7634097ec3fde6058bf5a98d5a07fe676ba8cbf`, 140 ahead / 0 behind. The branch map is recorded in `BRANCH_CONSOLIDATION_CHECKPOINT_2026-12-25.md`, committed as `e5eea45ddc08e3d19f2ad85f26774aeeb51f5fa8`; the subsequent backlog-only commit is `5f73e71ea19a3d6b46b8687fe7f8ece9d0fb07bb`. Agent 2 and Long recovery are ARCHIVE CANDIDATE only; their requirements/implementation are represented in Working. All active, protected, default, candidate-PR and unrelated workstream/harness branches remain KEEP. No deletion candidates were approved or executed. No archive or delete action was performed.


## Agent 7 — Sidecar TOCTOU remediation checkpoint (2026-12-26)

Candidate branch: `work/client-whitelist-sidecar-toctou-20261226`, created from
authoritative Working HEAD `06c1097234f1bf99844ca49312d8eaadc5b4d687`.
Canonical remains `feature/mtproxyl-haproxy-nginx-inspector` at the previously
verified `d87d0604994d71f1f21bcc5ab03ce5015a40a248`; no merge was performed.

Source/test changes:
- `lib/routing/whitelist/api.py`: descriptor-backed Sidecar snapshot reader.
- `lib/routing/client_whitelist_lifecycle.py`: single-snapshot classification and
  fresh full-participant inventory before COMMIT_INTENT terminalization.
- `tests/client-whitelist-crash-recovery.py`: deterministic pathname replacement,
  in-place mutation and post-preview same-JSON/different-raw-byte drift tests.

P1 status: PARTIALLY MITIGATED. Exact-head fast/static and integration/filesystem
CI remains pending. Runtime acceptance remains NOT_RUN. The lifecycle lock excludes
cooperating project writers only; a privileged independent writer can still race
after final revalidation and before terminal state publication. P1 must remain open
until independent review accepts the concurrency boundary and CI proves this tree.
Canonical merge remains prohibited without explicit user authorization.

## Agent 8 — F-02 final adversarial verification checkpoint (2026-12-26)

Remediation branch: work/client-whitelist-sidecar-toctou-20261226. Current source/test candidate after Agent 8 test additions: 4557e78eb4c7a8c59e8691ab0dd7c4ed2cf7d63d; no Canonical or main merge was performed.

- Agent 8 found and fixed an absent-Sidecar parent-permission gap and a pathname replacement window during JSON parsing.
- Test commit 173cf8d708d3e3069187a730adac47648034008c reproduced the first gap in Run #8974 (Fast/static FAIL on the missing Sidecar under mode 0755).
- Fix commit 6dd619417dd33cf5107a502da6fea693e8089081 passed Run #8975: Fast/static job 160372651124 SUCCESS; Integration/filesystem job 160372650875 SUCCESS. Fast log contains both the crash-recovery and Agent 8 adversarial pass markers.
- Commit 4557e78eb4c7a8c59e8691ab0dd7c4ed2cf7d63d adds the missing-expected-PRESENT Sidecar case. Its exact-head Run #8976 must be checked independently before accepting the final source/test gate.

**Concurrency result:** P1 remains PARTIALLY MITIGATED. Both COMMIT_INTENT recovery paths take fresh Panel and Sidecar snapshots, but a deterministic writer injected immediately after the final Sidecar classifier can replace the pathname before journal archival/state publication. The code can still publish ACTIVE/OFF against stale Sidecar evidence. The same lock protects only cooperating lifecycle writers; root/manual writers that bypass it are not blocked. Sidecar renameat2 CAS protects its own publication/removal operation, not terminal journal/state publication as one atomic transaction.

The normal APPLY/UPDATE/DISABLE and compensation code still contains separate raw-byte and semantic reads in several locations. Existing exact raw-byte publication preconditions make these fail closed on detected drift; the reads are not described as an atomic snapshot. No extra refactor is justified without a separate destructive repro.

**Runtime Acceptance:** NOT_RUN (no disposable Ubuntu Server 24.04 VM evidence). **F-05:** OPEN. **Integration diff:** BLOCKED until the F-02 dependency slice is isolated from Ownership/Updater/Installer/Backup workstreams. **Canonical merge:** NOT_EXECUTED.

## Agent 8 final exact source/test CI — 2026-12-26

Final remediation source/test SHA: 6289ce7ead0fe42a95efe4973bab751f6ba6150f.

GitHub Actions Run #8984 / 51872939164 completed SUCCESS on that exact SHA:
- Fast/static job 160374553305: SUCCESS; logs contain Client Whitelist crash-recovery contract and Agent 8 deterministic adversarial pass markers.
- Integration/filesystem job 160374553842: SUCCESS; log confirms Integration/local regression suite passed.

Final source/test changes after the Agent 7 checkpoint include parent-private validation for ABSENT, post-parse pathname identity validation, expected-PRESENT missing-Sidecar regression, O_NONBLOCK FIFO handling and FIFO test. Run #8974 recorded the first new gap as a failing reproduction; #8975/#8976 passed intermediate fixes; #8984 is the final exact-head run.

Current Branch compare: remediation is 163 ahead / 0 behind Canonical (merge base Canonical), and 19 ahead / 0 behind Authoritative Working. Do not merge the branch wholesale. A minimal F-02 integration slice has not been proven; Integration Diff remains BLOCKED.

Concurrency: fresh Sidecar revalidation exists for both COMMIT_INTENT terminal transitions, but the post-final-check race is reproducible. P1 remains PARTIALLY MITIGATED; Runtime Acceptance NOT_RUN; F-05 OPEN; MUP NOT_READY.

## Agent 9 — Terminal-state Sidecar concurrency gate (2026-12-26)

**Working branch:** work/client-whitelist-terminal-state-race-20261226

**Starting base:** Agent 8 remediation HEAD 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1

**Source/test SHA:** 88c13a6165a36eb19ffbbd3010416ff88ffa77d4

**Exact GitHub Actions:** Run #9004 / 51876618467
- Fast/static job 160386317917: SUCCESS
- Integration/filesystem job 160386317643: SUCCESS
- Fast/static markers: Client Whitelist API/lifecycle tests; crash-recovery contract; Agent 8 Sidecar adversarial tests; Agent 9 directory-inode concurrency; Agent 9 multi-directory lock ordering and SIGKILL lock-release; immutable candidate regression.

### Implementation

ordered_directory_lease now locks opened service-owned 0700 directory inodes with flock(LOCK_EX), not a replaceable lock-file path. It opens all participating directories first with no-follow flags, validates fstat ownership/mode/type, deduplicates matching inodes, acquires locks in (st_dev, st_ino) order, and revalidates the pathnames after acquisition. Lifecycle mutators, recovery and reconciliation hold this lease until terminal journal and state writes are durable. No second lock was introduced; the existing artifact candidate resource lock is separate and is released before active Panel lifecycle synchronization.

The post-final-check test now starts a second process that tries to publish Sidecar during both APPLY recovery and DISABLE recovery. It cannot acquire the directory lock until ACTIVE/OFF persistence finishes. Additional tests prove lock-file replacement does not replace the directory lock identity, reverse-path multi-directory calls serialize without deadlock, directory symlink/replacement is rejected, and SIGKILL releases the kernel lock. The Agent 8 root-bypass tests remain as explicit evidence of the excluded adversary.

### Trust boundary and residuals

The guarantee applies to supported writers using the same canonical lifecycle state path, service UID, private 0700 state/Sidecar directories and lifecycle API. Unrelated UIDs cannot access the directories. Arbitrary host root, DAC-bypass capabilities and same-service-UID code that intentionally bypasses the protocol can still alter the files; advisory flock does not stop them. Root is the trusted host administrator in this model. A mixed-version deployment is unsupported because older binaries lock the old pathname and do not coordinate with the new directory lock; drain old invocations before rollout.

**P1 disposition:** terminal race closed within this declared trust model; not absolute protection from host root. If arbitrary root is in scope, retain P1 OPEN.

**Runtime Acceptance:** NOT_RUN (no disposable Ubuntu Server 24.04 VM with isolated filesystem and mock Panel). **F-05:** OPEN (separate Panel GET/PATCH conditional-write issue). **Canonical merge:** NOT_EXECUTED. **main merge:** NOT_EXECUTED. **PR #70/#83:** unchanged.

## Agent 9 final exact source/test gate — 2026-12-26

Working branch: work/client-whitelist-terminal-state-race-20261226
Starting base: 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1
Exact source/test SHA: 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58

GitHub Actions Run #9013 / 51877730608 completed SUCCESS on that SHA:
- Fast/static job 160389601301 SUCCESS.
- Integration/filesystem job 160389601554 SUCCESS.

Fast/static log markers: Client Whitelist API/lifecycle, crash-recovery, Agent 8 adversarial, Agent 9 directory-inode lease, multi-directory ordering/SIGKILL release, terminal-state persistence SIGKILL, Sidecar in-place/rename/unlink/symlink matrix, same-UID bypass trust boundary, and immutable candidate tests. Integration log confirms Integration/local regression suite passed.

Terminal concurrency is closed for supported writers using the canonical state path and shared private directory lease. Root/same-UID code deliberately bypassing flock remains outside the declared trust model. Runtime Acceptance NOT_RUN. F-05 OPEN. Independent acceptance pending. No Canonical/main merge; PR #70/#83 unchanged.

## Agent 9 pre-publication temp-stage SIGKILL exact-head evidence

Commit 466a2d4ea0a616a94bae8d500454ac5c35b5127b adds a real child-process crash after the Sidecar candidate temp file is fully written/fsynced but before renameat2 publication. A fresh interpreter recovers from the durable APPLY journal, restores the file-backed Panel before-images, preserves the live Sidecar ABSENT state, retains the backup and orphan stage evidence, and completes OFF only after verification.

Run #9027 / 51878923841 completed SUCCESS on that SHA:
- Fast/static job 160393873205 SUCCESS, explicit marker “Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed.”
- Integration/filesystem job 160393872897 SUCCESS, explicit marker “Integration/local regression suite passed.”

The Agent 9 supported-writer terminal-state model and root/same-UID residual trust boundary are unchanged. Runtime Acceptance remains NOT_RUN; F-05 OPEN.


## Agent 11 F-02 remediation delivery — 2026-12-26

- Remediation branch: `work/f02-state-identity-fork-safe-remediation`
- Agent 9 base: `2f9486ae57bd919b7af9be4b04500896d7de1d4d`
- Exact source/test HEAD: `197427741621008d0458e21a98da153989c51dc2`
- Exact Push CI: Run #9066 (`51899825228`), Fast/static job `160460540404` SUCCESS, Integration/filesystem job `160460540516` SUCCESS.
- Scope: A10-01 stable Sidecar resource identity/state-path enforcement; A10-02 enforced fork child prohibition/no-LOCK_UN cleanup; A10-03 C-01…C-14 subprocess concurrency matrix; A10-04 synchronized metadata.
- Diff versus Agent 9 base: 29 commits ahead / 0 behind, 5 changed source/test files (before this documentation checkpoint): `client_whitelist_candidate.py` +71/-16; `client_whitelist_lifecycle.py` +303/-33; `tests/ci-fast.sh` +10/-0; `tests/client-whitelist-crash-recovery.py` +1271/-23; `tests/client-whitelist-transaction.py` +1/-0.
- `RUNTIME_ACCEPTANCE = NOT_RUN`; no disposable Ubuntu Server 24.04 VM was run and no production VPS was used.
- `F-05 = OPEN`; no Panel-side conditional update/CAS is claimed.
- Independent Agent 12 re-audit pending. No merge or PR retarget was performed.

## Final Claude F-02 remediation delivery — 2026-12-26

- Remediation branch: work/f02-state-identity-fork-safe-remediation
- Exact source/test HEAD: 662fe050d98c3ea7c5f445baae428bf3f18e302a
- Agent 9 base: 2f9486ae57bd919b7af9be4b04500896d7de1d4d
- Agent 9 compare: 44 commits ahead / 0 behind; 15 changed paths relative to Agent 9 base. These comprise 7 source/test paths and the 8 documentation/manifest paths in the prior checkpoint.
- Exact source/test Push Run #9081 (51905195675): Fast/static 160477793002 SUCCESS; Integration/filesystem 160477792532 SUCCESS.
- Claude N-1…N-7: executed/pass as described in the Acceptance Report; N-7 retains the same-UID bypass trust boundary.
- A10-01/A10-02/A10-03 and PID-owner refinement: executed/pass.
- C-01…C-14: EXECUTED / PASS.
- F-01/F-03/F-04: existing regression suites passed.
- F-05: OPEN. Runtime Acceptance: NOT_RUN.
- Uploaded archive scripts were inspected; original scripts were not directly run on Agent 9 source. Their historical captured output was reviewed and current equivalent regressions were run on the remediation branch.
- Branch inventory contains 17 branches. No branch was deleted. One duplicate F-02 state-path branch is proposed for deletion only after explicit user approval; all unique branches and open-PR branches remain preserved.
- No merge, force-push, reset, rebase or production operation was performed.

## GitHub branch-protection setting clarification — 2026-12-26

The GitHub branches API reported protected=false for main, Canonical Integration and the F-02 remediation branch at final audit. Their immutable status in this task follows the explicit repository-scope restrictions and release policy, not an enabled GitHub branch-protection rule. No protection settings were changed.