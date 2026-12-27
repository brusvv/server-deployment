#!/usr/bin/env bash
# Import user accounts through the target Remnawave API; never overwrite target DB.

_users_msg() {
    local en="$1" ru="$2"
    if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}

_users_line() {
    _users_msg "$1" "$2"
    printf '\n'
}
remnawave_users_reconcile_target() {
    local target_url="$1" auth_config="$2" payloads="$3" response="$4" target_matches="$5"
        # Reconcile existing target users before writing. Exact protocol identifiers
        # are required; username-only matches are never treated as migrated users.
        info "$(_users_msg "Checking target users and reconciling ID mappings..." "Проверяем пользователей на целевой панели и восстанавливаем ID-сопоставления...")"
        : > "$target_matches"
        local value check_code line source_id target_id
        while IFS= read -r line; do
            value=$(printf '%s' "$line" | jq -r '.username | @uri')
            check_code=$(curl -sS --connect-timeout 8 --max-time 20 -o "$response" -w '%{http_code}' \
                -K "$auth_config" "$target_url/api/users/by-username/$value") || check_code="000"
            if [ "$check_code" = "200" ]; then
                # A username/protocol match is not enough for reconciliation: a
                # prior partial/manual import may have different limits, expiry,
                # status or squad membership. Compare every field sent to CreateUser.
                local source_expire_ms target_expire_ms source_created_ms target_created_ms
                local source_reset_ms target_reset_ms
                source_expire_ms=$(date -u -d "$(printf '%s' "$line" | jq -r '.expireAt')" '+%s%3N') || {
                    err "$(_users_msg "Could not parse source expireAt for $value." "Не удалось разобрать исходный expireAt для $value.")"; return 1;
                }
                target_expire_ms=$(date -u -d "$(jq -r '.response.expireAt // empty' "$response")" '+%s%3N') || {
                    err "$(_users_msg "The target API returned an invalid expireAt for $value." "Целевой API вернул некорректный expireAt для $value.")"; return 1;
                }
                source_created_ms=""; target_created_ms=""
                if printf '%s' "$line" | jq -e 'has("createdAt")' >/dev/null; then
                    source_created_ms=$(date -u -d "$(printf '%s' "$line" | jq -r '.createdAt')" '+%s%3N') || {
                        err "$(_users_msg "Could not parse source createdAt for $value." "Не удалось разобрать исходный createdAt для $value.")"; return 1;
                    }
                    target_created_ms=$(date -u -d "$(jq -r '.response.createdAt // empty' "$response")" '+%s%3N') || {
                        err "$(_users_msg "The target API returned an invalid createdAt for $value." "Целевой API вернул некорректный createdAt для $value.")"; return 1;
                    }
                fi
                source_reset_ms=""; target_reset_ms=""
                if printf '%s' "$line" | jq -e 'has("lastTrafficResetAt")' >/dev/null; then
                    source_reset_ms=$(date -u -d "$(printf '%s' "$line" | jq -r '.lastTrafficResetAt')" '+%s%3N') || {
                        err "$(_users_msg "Could not parse source lastTrafficResetAt for $value." "Не удалось разобрать исходный lastTrafficResetAt для $value.")"; return 1;
                    }
                    target_reset_ms=$(date -u -d "$(jq -r '.response.lastTrafficResetAt // empty' "$response")" '+%s%3N') || {
                        err "$(_users_msg "The target API returned an invalid lastTrafficResetAt for $value." "Целевой API вернул некорректный lastTrafficResetAt для $value.")"; return 1;
                    }
                fi
                if ! jq -e --argjson source "$line" \
                    --arg source_expire_ms "$source_expire_ms" --arg target_expire_ms "$target_expire_ms" \
                    --arg source_created_ms "$source_created_ms" --arg target_created_ms "$target_created_ms" \
                    --arg source_reset_ms "$source_reset_ms" --arg target_reset_ms "$target_reset_ms" '
                    def same_if_sent($key; $source; $target):
                        (($source | has($key)) | not) or ($target[$key] == $source[$key]);
                    .response as $target |
                    same_if_sent("username"; $source; $target) and
                    same_if_sent("shortUuid"; $source; $target) and
                    same_if_sent("vlessUuid"; $source; $target) and
                    same_if_sent("trojanPassword"; $source; $target) and
                    same_if_sent("ssPassword"; $source; $target) and
                    same_if_sent("status"; $source; $target) and
                    same_if_sent("trafficLimitBytes"; $source; $target) and
                    same_if_sent("trafficLimitStrategy"; $source; $target) and
                    same_if_sent("telegramId"; $source; $target) and
                    same_if_sent("email"; $source; $target) and
                    same_if_sent("description"; $source; $target) and
                    same_if_sent("tag"; $source; $target) and
                    same_if_sent("hwidDeviceLimit"; $source; $target) and
                    ($source_expire_ms == $target_expire_ms) and
                    ($source_created_ms == "" or $source_created_ms == $target_created_ms) and
                    ($source_reset_ms == "" or $source_reset_ms == $target_reset_ms) and
                    (($target.activeInternalSquads // [] | map(.uuid) | sort) ==
                     ($source.activeInternalSquads // [] | sort))
                ' "$response" >/dev/null 2>&1; then
                    err "$(_users_msg "A target record matching $value was found, but its user data differs from the source. Automatic continuation is blocked." "На целевой панели найден $value, но данные пользователя отличаются от исходных. Автоматическое продолжение запрещено.")"
                    return 1
                fi
                source_id=$(printf '%s' "$line" | jq -r '.sourceUserId')
                target_id=$(jq -er '.response.id | select(type == "number" and . <= 9007199254740991)' "$response" 2>/dev/null) || {
                    err "$(_users_msg "The target API did not return a numeric ID for $value." "Целевой API не вернул числовой ID для $value.")"; return 1;
                }
                jq -cn --arg source_user_id "$source_id" --argjson target_user_id "$target_id" \
                    --arg username "$value" \
                    '{source_user_id:$source_user_id,target_user_id:$target_user_id,username:$username}' >> "$target_matches"
            elif [ "$check_code" = "404" ]; then
                value=$(printf '%s' "$line" | jq -r '.shortUuid | @uri')
                check_code=$(curl -sS --connect-timeout 8 --max-time 20 -o /dev/null -w '%{http_code}' \
                    -K "$auth_config" "$target_url/api/users/by-short-uuid/$value") || check_code="000"
                if [ "$check_code" != "404" ]; then
                    err "$(_users_msg "The source user Short UUID is already in use or the check is unavailable (HTTP $check_code). No write was attempted." "Short UUID исходного пользователя уже занят или проверка недоступна (HTTP $check_code). Запись не начата.")"
                    return 1
                fi
            else
                err "$(_users_msg "Could not check the user on the target Panel (HTTP $check_code). No write was attempted." "Не удалось проверить пользователя на целевой панели (HTTP $check_code). Запись не начата.")"
                return 1
            fi
        done < "$payloads"
}

remnawave_users_migrate() (
    header "$(_users_msg "Remnawave user migration" "Перенос пользователей Remnawave")"
    local panel_dir="${REMNAWAVE_DIR:-/opt/remnawave}"
    [ -f "$panel_dir/docker-compose.yml" ] || { err "$(_users_msg "Source Panel was not found." "Исходная панель не найдена.")"; return 1; }
    for cmd in docker jq curl; do command -v "$cmd" >/dev/null 2>&1 || { err "$(_users_msg "Missing dependency: $cmd" "Не найдена зависимость: $cmd")"; return 1; }; done

    local target_url token
    read -rp "$(_users_msg "  Target Panel URL (https://panel.example.com): " "  URL целевой панели (https://panel.example.com): ")" target_url < /dev/tty
    target_url="${target_url%/}"
    [[ "$target_url" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { err "$(_users_msg "Invalid URL." "Некорректный URL.")"; return 1; }
    read -rsp "$(_users_msg "  API token (scopes users:create, users:by-username, users:by-short-uuid and internal-squads:list): " "  API token (scopes users:create, users:by-username, users:by-short-uuid и internal-squads:list): ")" token < /dev/tty
    echo
    [ -n "$token" ] || { err "$(_users_msg "Empty API token." "Пустой API token.")"; return 1; }
    # The token is written into a curl config file. Restrict it to the
    # bearer-token alphabet so quotes/control characters cannot inject config.
    [[ "$token" =~ ^[A-Za-z0-9._~+/-]+=*$ ]] || {
        err "$(_users_msg "API token contains unsupported characters." "API token содержит недопустимые символы.")"; return 1;
    }

    local tmpdir
    tmpdir="$(mktemp -d /tmp/rw-user-migrate.XXXXXX)" || return 1
    chmod 700 "$tmpdir"
    local source_json="$tmpdir/source.json" target_squads="$tmpdir/target-squads.json"
    local response="$tmpdir/response.json" body="$tmpdir/body.json" payloads="$tmpdir/payloads.ndjson"
    local target_matches="$tmpdir/target-matches.ndjson"
    local auth_config="$tmpdir/curl-auth.conf"
    printf 'header = "Authorization: Bearer %s"\n' "$token" > "$auth_config"
    chmod 600 "$auth_config"
    unset token
    trap 'rm -rf "$tmpdir"' EXIT

    info "$(_users_msg "Checking the target Panel API..." "Проверяем API целевой панели...")"
    local http_code
    http_code=$(curl -sS --connect-timeout 8 --max-time 20 -o "$target_squads" -w '%{http_code}' \
        -K "$auth_config" -H 'Accept: application/json' "$target_url/api/internal-squads") || {
        err "$(_users_msg "Could not connect to the target Panel API." "Нет соединения с API целевой панели.")"; return 1;
    }
    [ "$http_code" = "200" ] || { err "$(_users_msg "API returned HTTP $http_code (check the URL and internal-squads:list scope)." "API вернул HTTP $http_code (проверьте URL и scopes internal-squads:list).")"; return 1; }
    jq -e '.response.internalSquads | type == "array"' "$target_squads" >/dev/null 2>&1 || {
        err "$(_users_msg "Unexpected response from the internal-squads API." "Неожиданный ответ API internal-squads.")"; return 1;
    }

    info "$(_users_msg "Exporting source accounts..." "Экспортируем исходные учётные записи...")"
    local sql pg_user pg_db
    pg_user=$(grep -m1 '^POSTGRES_USER=' "$panel_dir/.env" 2>/dev/null | cut -d= -f2- | tr -d "\"'\\r")
    pg_db=$(grep -m1 '^POSTGRES_DB=' "$panel_dir/.env" 2>/dev/null | cut -d= -f2- | tr -d "\"'\\r")
    pg_user="${pg_user:-postgres}"
    pg_db="${pg_db:-postgres}"
    sql="SELECT json_build_object('users', COALESCE((
      SELECT json_agg((to_jsonb(u) || jsonb_build_object('id',u.id::text,'traffic_limit_bytes',u.traffic_limit_bytes::text,'telegram_id',u.telegram_id::text,'hwid_device_limit',u.hwid_device_limit::text,'active_squad_names',
        COALESCE((SELECT json_agg(s.name ORDER BY s.name)
          FROM internal_squad_members m JOIN internal_squads s ON s.uuid=m.internal_squad_uuid
          WHERE m.user_id=u.id), '[]'::json))) ORDER BY u.id) FROM users u
    ), '[]'::json))::text;"
    if ! (cd "$panel_dir" && docker compose exec -T remnawave-db psql -X -U "$pg_user" -d "$pg_db" -Atqc "$sql") > "$source_json"; then
        err "$(_users_msg "Could not export users from the database." "Не удалось экспортировать пользователей из БД.")"; return 1;
    fi
    jq -e '.users | type == "array"' "$source_json" >/dev/null 2>&1 || { err "$(_users_msg "Invalid database export." "Некорректный экспорт БД.")"; return 1; }
    local user_count squad_count
    user_count=$(jq '.users | length' "$source_json")
    squad_count=$(jq '.response.internalSquads | length' "$target_squads" 2>/dev/null || echo 0)
    [ "$user_count" -gt 0 ] || { warn "$(_users_msg "The source Panel has no users." "В исходной панели нет пользователей.")"; return 0; }

    # Prepare and validate every request before the first write.
    : > "$payloads"
    local failed=0 username
    while IFS= read -r username; do
        if ! jq -c --arg username "$username" --slurpfile target "$target_squads" '
          .users[] | select(.username == $username) as $u |
          ($u.active_squad_names // []) as $names |
          [ $names[] as $n | ($target[0].response.internalSquads[] | select(.name == $n) | .uuid) ] as $mapped |
          if ($u.username|test("^[A-Za-z0-9_-]{3,36}$")|not) then error("invalid username")
          elif (($u.tag // "") != "" and (($u.tag|length)>16 or ($u.tag|test("^[A-Z0-9_]+$")|not))) then error("invalid tag")
          elif (($u.id|type) != "string") or (($u.id|test("^[0-9]+$")|not)) then error("invalid source user id")
          elif $u.expire_at == null then error("missing expiration")
          elif ($u.short_uuid == null or $u.short_uuid == "") then error("missing short UUID")
          elif ($u.traffic_limit_bytes != null and (($u.traffic_limit_bytes|test("^[0-9]+$")|not) or (($u.traffic_limit_bytes|tonumber) > 9007199254740991))) then error("invalid or unsafe traffic limit")
          elif ($u.telegram_id != null and (($u.telegram_id|test("^[0-9]+$")|not) or (($u.telegram_id|tonumber) > 9007199254740991))) then error("invalid or unsafe telegram id")
          elif ($u.hwid_device_limit != null and (($u.hwid_device_limit|test("^[0-9]+$")|not) or (($u.hwid_device_limit|tonumber) > 9007199254740991))) then error("invalid or unsafe HWID device limit")
          elif ($u.trojan_password != null and (($u.trojan_password|length)<8 or ($u.trojan_password|length)>32)) then error("invalid trojan password")
          elif ($u.ss_password != null and (($u.ss_password|length)<8 or ($u.ss_password|length)>32)) then error("invalid shadowsocks password")
          elif ($mapped|length) != ($names|length) then error("target squad missing") else
          {
            sourceUserId:$u.id,
            username:$u.username, status:$u.status, shortUuid:$u.short_uuid,
            trojanPassword:$u.trojan_password, vlessUuid:$u.vless_uuid, ssPassword:$u.ss_password,
            trafficLimitBytes:($u.traffic_limit_bytes|if . == null then null else tonumber end),
            trafficLimitStrategy:$u.traffic_limit_strategy, expireAt:$u.expire_at,
            createdAt:$u.created_at, lastTrafficResetAt:$u.last_traffic_reset_at,
            description:$u.description, tag:($u.tag | if . == "" then null else . end),
            telegramId:($u.telegram_id|if . == null then null else tonumber end),
            email:$u.email, hwidDeviceLimit:($u.hwid_device_limit|if . == null then null else tonumber end),
            activeInternalSquads:$mapped
          } | with_entries(select(.value != null)) end
        ' "$source_json" >> "$payloads" 2>/dev/null; then
            warn "$(_users_msg "Could not prepare $username: check squad mapping and API field constraints (username/tag/password)." "Не удалось подготовить $username: проверьте squad mapping и ограничения полей API (username/tag/password).")"
            failed=1
        fi
    done < <(jq -r '.users[].username' "$source_json")
    if [ "$failed" -ne 0 ]; then err "$(_users_msg "Preflight stopped before writing: not all squads are mapped." "Проверка прервана до записи: не все squad сопоставлены.")"; return 1; fi
    [ "$(wc -l < "$payloads" | tr -d ' ')" = "$user_count" ] || { err "$(_users_msg "The prepared record count does not match the source user count." "Число подготовленных записей не совпало.")"; return 1; }

    # Reject duplicate source identifiers before querying or writing to the target.
    local duplicate_key duplicates duplicate_count
    for duplicate_key in username shortUuid vlessUuid; do
        duplicates=$(jq -s -r --arg key "$duplicate_key" '
          [.[] | select(.[$key] != null and .[$key] != "")] |
          group_by(.[$key]) | map(select(length > 1) | .[0][$key]) | .[]
        ' "$payloads")
        if [ -n "$duplicates" ]; then
            duplicate_count=$(printf '%s\n' "$duplicates" | wc -l | tr -d ' ')
            err "$(_users_msg "Duplicate $duplicate_key values were found in source data (groups: $duplicate_count)." "В исходных данных найдены дубликаты $duplicate_key (групп: $duplicate_count).")"
            err "$(_users_msg "Identifier values are hidden to avoid exposing credentials." "Значения идентификаторов не выводятся, чтобы не раскрывать credentials.")"
            err "$(_users_msg "Migration stopped before writing to the target Panel." "Перенос остановлен до записи на целевую панель.")"
            return 1
        fi
    done

    if ! remnawave_users_reconcile_target "$target_url" "$auth_config" "$payloads" "$response" "$target_matches"; then
        return 1
    fi

    local target_host journal_dir journal
    target_host="${target_url#https://}"
    target_host="${target_host//[^A-Za-z0-9._-]/_}"
    journal_dir="${REMNAWAVE_MIGRATION_JOURNAL_DIR:-/var/lib/server-deployment/migrations}"
    journal="$journal_dir/remnawave-users-${target_host}.jsonl"

    echo ""
    _users_line "  Users to create: $user_count" "  Будет создано пользователей: $user_count"
    _users_line "  Internal squads on target Panel: $squad_count" "  Internal squad на целевой панели: $squad_count"
    _users_line "  Migrated fields: username, status, expiry, protocol UUIDs/passwords, limits, description, tags, email/Telegram, HWID limit and squad membership." "  Переносятся: username, статусы, сроки, UUID/пароли протоколов, лимиты, описание, теги, email/Telegram, HWID limit и squad membership."
    echo ""
    warn "$(_users_msg "Not migrated: accumulated traffic, HWID fingerprints, node/subscription history, external squads and node IDs." "Не переносятся: накопленный трафик, HWID fingerprints, node/subscription history, внешние squad и node IDs.")"
    info "$(_users_msg "Operation journal: $journal" "Журнал операций: $journal")"
    echo ""
    _users_line "  Operation mode:" "  Режим работы:"
    _users_line "    1) Dry-run — checks and report only; no users created" "    1) Dry-run — только проверки и отчёт, без создания пользователей"
    _users_line "    2) Apply   — create users on the target Panel" "    2) Apply   — создать пользователей на целевой панели"
    local mode
    read -rp "$(_users_msg "  Select mode [1/2]: " "  Выберите режим [1/2]: ")" mode < /dev/tty
    case "$mode" in
        1)
            ok "$(_users_msg "Dry-run complete: all $user_count users passed preflight." "Dry-run завершён: все $user_count пользователей прошли предварительную проверку.")"
            info "$(_users_msg "No changes were made to the target Panel; no new journal records were added." "Изменений на целевой панели не выполнено; новые записи в журнал не добавлялись.")"
            return 0
            ;;
        2) ;;
        *) warn "$(_users_msg "Unknown mode. No changes were made." "Неизвестный режим. Изменений нет.")"; return 1 ;;
    esac

    warn "$(_users_msg "Existing target users are never overwritten. The API rejects creation when unique fields conflict." "Целевые пользователи не перезаписываются. При совпадении уникальных полей API отклонит создание.")"
    read -rp "$(_users_msg "  Type yes to start: " "  Для запуска введите yes: ")" confirm < /dev/tty
    [ "$confirm" = "yes" ] || { info "$(_users_msg "Cancelled; no changes were made." "Отменено, изменений нет.")"; return 0; }

    # Do not create the journal directory/file during dry-run or cancellation.
    if ! install -d -m 700 "$journal_dir"; then
        err "$(_users_msg "Could not create the migration journal directory." "Не удалось создать каталог журнала миграции.")"; return 1
    fi
    local lock_file lock_fd
    lock_file="${journal}.lock"
    if ! command -v flock >/dev/null 2>&1; then
        err "$(_users_msg "The util-linux flock command is required for safe Apply." "Для безопасного Apply требуется команда flock из util-linux.")"; return 1
    fi
    if ! command -v sync >/dev/null 2>&1; then
        err "$(_users_msg "The coreutils sync command is required to confirm journal durability." "Для подтверждения надёжной записи журнала требуется команда sync из coreutils.")"; return 1
    fi
    if ! touch "$lock_file" || ! chmod 600 "$lock_file"; then
        err "$(_users_msg "Could not prepare the migration lock file." "Не удалось подготовить lock-файл миграции.")"; return 1
    fi
    exec {lock_fd}>>"$lock_file" || {
        err "$(_users_msg "Could not open the migration lock file." "Не удалось открыть lock-файл миграции.")"; return 1
    }
    if ! flock -n "$lock_fd"; then
        err "$(_users_msg "Another Apply is already running for this target Panel. Retry later; no changes were made." "Другой процесс Apply уже выполняет перенос для этой целевой панели. Повторите позже; изменений не выполнено.")"
        return 1
    fi
    info "$(_users_msg "Apply lock acquired; concurrent migrations for this target are serialized." "Блокировка Apply получена; параллельные переносы для этой цели сериализованы.")"
    # Refresh target state after confirmation while holding the lock.
    if ! remnawave_users_reconcile_target "$target_url" "$auth_config" "$payloads" "$response" "$target_matches"; then
        err "$(_users_msg "Target reconciliation under the Apply lock failed; no user creation was started." "Повторная сверка под блокировкой не пройдена; создание пользователей не начато.")"
        return 1
    fi

    if ! touch "$journal" || ! chmod 600 "$journal"; then
        err "$(_users_msg "Could not prepare the migration journal." "Не удалось подготовить журнал миграции.")"; return 1
    fi

    # Never append to a damaged JSONL journal. Require a terminating newline
    # and validate every existing record; never truncate or repair operator data.
    local journal_line journal_validation
    if [ -s "$journal" ]; then
        if [ "$(tail -c 1 "$journal" | wc -l | tr -d ' ')" != "1" ]; then
            err "$(_users_msg "The migration journal has an incomplete final record (missing newline). The file was not changed; manual inspection is required." "Журнал миграции повреждён: последняя запись неполная (нет завершающего перевода строки). Файл не изменён; требуется ручная проверка.")"
            return 1
        fi
        while IFS= read -r journal_line; do
            if [ -z "$journal_line" ]; then
                err "$(_users_msg "The migration journal contains an empty JSONL record. The file was not changed; manual inspection is required." "Журнал миграции повреждён: обнаружена пустая JSONL-запись. Файл не изменён; требуется ручная проверка.")"
                return 1
            fi
            if ! journal_validation=$(printf '%s\n' "$journal_line" | jq -e 'type == "object"' 2>/dev/null) || [ "$journal_validation" != "true" ]; then
                err "$(_users_msg "The migration journal contains an invalid JSONL record. The file was not changed; manual inspection is required." "Журнал миграции повреждён: обнаружена некорректная JSONL-запись. Файл не изменён; требуется ручная проверка.")"
                return 1
            fi
        done < "$journal"
    fi

    local created=0 skipped=0 errors=0 journal_errors=0 timestamp result_status
    while IFS= read -r line; do
        printf '%s\n' "$line" | jq 'del(.sourceUserId)' > "$body"
        username=$(jq -r '.username' "$body")
        local source_user_id target_user_id target_user_id_json matched
        source_user_id=$(printf '%s' "$line" | jq -r '.sourceUserId')
        timestamp=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
        matched=$(jq -s --arg source_id "$source_user_id" '[.[] | select(.source_user_id == $source_id)] | first // empty' "$target_matches")
        if [ -n "$matched" ]; then
            target_user_id=$(printf '%s' "$matched" | jq -r '.target_user_id')
            skipped=$((skipped+1)); result_status="RECONCILED"; http_code="200"
            ok "$(_users_msg "Already exists and verified: $username (source ID $source_user_id -> target ID $target_user_id)." "Уже существует и проверен: $username (source ID $source_user_id -> target ID $target_user_id).")"
            target_user_id_json="$target_user_id"
            if ! jq -cn --arg timestamp "$timestamp" --arg username "$username" \
                --arg status "$result_status" --arg http_code "$http_code" \
                --arg source_user_id "$source_user_id" --argjson target_user_id "$target_user_id_json" \
                '{timestamp:$timestamp,username:$username,source_user_id:$source_user_id,target_user_id:$target_user_id,status:$status,http_code:$http_code}' >> "$journal" || ! sync -d "$journal"; then
                journal_errors=$((journal_errors+1)); warn "$(_users_msg "Could not write the reconciled mapping to the journal; processing stopped." "Не удалось записать сверенное соответствие в журнал; дальнейшая обработка остановлена.")"; break
            fi
            continue
        fi
        http_code=$(curl -sS --connect-timeout 8 --max-time 30 -o "$response" -w '%{http_code}' \
            -X POST "$target_url/api/users" -K "$auth_config" \
            -H 'Content-Type: application/json' -H 'Accept: application/json' --data-binary "@$body") || http_code="000"
        target_user_id=""
        if [[ "$http_code" = "200" || "$http_code" = "201" ]]; then
            target_user_id=$(jq -er '.response.id | select(type == "number" and . <= 9007199254740991)' "$response" 2>/dev/null) || target_user_id=""
            if [ -n "$target_user_id" ]; then
                created=$((created+1)); result_status="CREATED"; ok "$(_users_msg "Created: $username (source ID $source_user_id -> target ID $target_user_id)." "Создан: $username (source ID $source_user_id -> target ID $target_user_id).")"
            else
                errors=$((errors+1)); result_status="CREATED_UNMAPPED"
                warn "$(_users_msg "The API reported successful creation of $username, but response.id is missing; stopped for manual reconciliation." "API сообщил об успешном создании $username, но response.id отсутствует; остановка для ручной сверки.")"
            fi
        elif [ "$http_code" = "000" ]; then
            errors=$((errors+1)); result_status="AMBIGUOUS"
            warn "$(_users_msg "No HTTP response was received for $username. The user may have been created on the target Panel; further POST requests are stopped until exact reconciliation." "Не получен HTTP-ответ при создании $username. Пользователь мог быть создан на целевой панели; дальнейшие POST остановлены до повторной точной сверки.")"
        else
            errors=$((errors+1)); result_status="FAILED"; warn "$(_users_msg "Failed to create $username (HTTP $http_code); response details are hidden." "Ошибка создания $username (HTTP $http_code); подробности ответа скрыты.")"
        fi
        target_user_id_json="${target_user_id:-null}"
        if ! jq -cn --arg timestamp "$timestamp" --arg username "$username" \
            --arg status "$result_status" --arg http_code "$http_code" \
            --arg source_user_id "$source_user_id" \
            --argjson target_user_id "$target_user_id_json" \
            '{timestamp:$timestamp,username:$username,source_user_id:$source_user_id,target_user_id:$target_user_id,status:$status,http_code:$http_code}' >> "$journal" || ! sync -d "$journal"; then
            journal_errors=$((journal_errors+1))
            if [ "$result_status" = "CREATED" ]; then
                warn "$(_users_msg "User $username was created on the target Panel, but local journal durability was not confirmed. Do not manually repeat creation; the next run must reconcile the exact target state." "Пользователь $username создан на целевой панели, но локальная запись журнала не подтверждена (надёжность записи не подтверждена). Не повторяйте создание вручную; следующий запуск должен выполнить точную сверку.")"
            else
                warn "$(_users_msg "Could not confirm the journal record for $username; further creation stopped." "Не удалось подтвердить запись журнала для $username; дальнейшее создание остановлено.")"
            fi
            break
        fi
        if [ "$result_status" = "CREATED_UNMAPPED" ]; then
            warn "$(_users_msg "Further requests stopped; the created target record must be reconciled manually." "Дальнейшие запросы остановлены: требуется сверить созданную запись на целевой панели.")"
            break
        fi
        if [ "$result_status" = "AMBIGUOUS" ]; then
            break
        fi
    done < "$payloads"

    echo ""
    _users_line "  Result: created $created; existing and reconciled $skipped; API errors $errors; journal errors $journal_errors" "  Результат: создано $created; уже существовало и сверено: $skipped; ошибок API: $errors; ошибок журнала: $journal_errors"
    info "$(_users_msg "Operation journal saved: $journal" "Журнал операций сохранён: $journal")"
    if [ "$errors" -gt 0 ] || [ "$journal_errors" -gt 0 ]; then warn "$(_users_msg "Partial migration. Successfully created records remain on the target Panel." "Частичный перенос. Успешно созданные записи оставлены на целевой панели.")"; return 1; fi
    ok "$(_users_msg "User migration completed." "Перенос учётных записей завершён.")"
    info "$(_users_msg "Review users and subscriptions on the target Panel." "Проверьте пользователей и подписки на целевой панели.")"
)

# Read-only preflight for the related Remnawave tables. No INSERT/UPDATE/DELETE
# is performed here; the target IDs are obtained from read-only API responses.
remnawave_users_related_audit() (
    umask 077
    header "$(_users_msg "Remnawave related-data audit (read-only)" "Аудит связанных данных Remnawave (только чтение)")"
    local panel_dir="${REMNAWAVE_DIR:-/opt/remnawave}"
    [ -f "$panel_dir/docker-compose.yml" ] || { err "$(_users_msg "Source Panel was not found." "Исходная панель не найдена.")"; return 1; }
    for cmd in docker jq curl; do command -v "$cmd" >/dev/null 2>&1 || { err "$(_users_msg "Missing dependency: $cmd" "Не найдена зависимость: $cmd")"; return 1; }; done

    local target_url token
    read -rp "$(_users_msg "  Target Panel URL (https://panel.example.com): " "  URL целевой панели (https://panel.example.com): ")" target_url < /dev/tty
    target_url="${target_url%/}"
    [[ "$target_url" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { err "$(_users_msg "Invalid URL." "Некорректный URL.")"; return 1; }
    read -rsp "$(_users_msg "  API token (scopes users:by-username and nodes:list): " "  API token (scopes users:by-username и nodes:list): ")" token < /dev/tty
    echo
    [ -n "$token" ] || { err "$(_users_msg "Empty API token." "Пустой API token.")"; return 1; }
    [[ "$token" =~ ^[A-Za-z0-9._~+/-]+=*$ ]] || { err "$(_users_msg "API token contains unsupported characters." "API token содержит недопустимые символы.")"; return 1; }

    local tmpdir auth_config source_json nodes_json response user_match
    tmpdir="$(mktemp -d /tmp/rw-related-audit.XXXXXX)" || return 1
    chmod 700 "$tmpdir"
    auth_config="$tmpdir/curl-auth.conf"
    source_json="$tmpdir/source-audit.json"
    nodes_json="$tmpdir/target-nodes.json"
    response="$tmpdir/target-user.json"
    user_match="$tmpdir/source-user.json"
    printf 'header = "Authorization: Bearer %s"\n' "$token" > "$auth_config"
    chmod 600 "$auth_config"
    unset token
    trap 'rm -rf "$tmpdir"' EXIT

    local pg_user pg_db table_check sql http_code
    pg_user=$(grep -m1 '^POSTGRES_USER=' "$panel_dir/.env" 2>/dev/null | cut -d= -f2- | tr -d "\"'\\r")
    pg_db=$(grep -m1 '^POSTGRES_DB=' "$panel_dir/.env" 2>/dev/null | cut -d= -f2- | tr -d "\"'\\r")
    pg_user="${pg_user:-postgres}"
    pg_db="${pg_db:-postgres}"

    info "$(_users_msg "Checking required tables in the source database..." "Проверяем наличие таблиц в исходной БД...")"
    sql="SELECT json_agg(t.table_name ORDER BY t.table_name)::text
         FROM information_schema.tables t
         WHERE t.table_schema='public'
           AND t.table_name IN ('users','nodes','user_traffic','hwid_user_devices','nodes_user_usage_history','user_subscription_request_history');"
    table_check="$(cd "$panel_dir" && docker compose exec -T remnawave-db psql -X -U "$pg_user" -d "$pg_db" -Atqc "$sql")" || {
        err "$(_users_msg "Could not inspect the source database schema." "Не удалось проверить схему исходной БД.")"; return 1;
    }
    local required_tables
    required_tables='["users","nodes","user_traffic","hwid_user_devices","nodes_user_usage_history","user_subscription_request_history"]'
    if ! jq -e --argjson required "$required_tables" 'type=="array" and ($required - $) == []' <<< "$table_check" >/dev/null 2>&1; then
        err "$(_users_msg "One or more required tables are missing from the source database." "В исходной БД отсутствует одна или несколько необходимых таблиц.")"
        info "$(_users_msg "Tables detected: ${table_check:-[]}" "Обнаружены таблицы: ${table_check:-[]}")"
        return 1
    fi

    info "$(_users_msg "Collecting aggregates and technical IDs from the source database (without IP or HWID values)..." "Собираем агрегаты и технические ID из исходной БД (без IP и HWID значений)...")"
    sql="SELECT json_build_object(
      'users', COALESCE((SELECT json_agg(json_build_object(
        'id',u.id::text,'username',u.username,'short_uuid',u.short_uuid,
        'vless_uuid',u.vless_uuid::text,'trojan_password',u.trojan_password,'ss_password',u.ss_password
      ) ORDER BY u.id) FROM users u), '[]'::json),
      'nodes', COALESCE((SELECT json_agg(json_build_object(
        'id',n.id::text,'uuid',n.uuid::text,'name',n.name,'address',n.address,'port',n.port
      ) ORDER BY n.id) FROM nodes n), '[]'::json),
      'node_usage_ids', COALESCE((SELECT json_agg(DISTINCT node_id::text ORDER BY node_id::text) FROM nodes_user_usage_history), '[]'::json),
      'last_connected_node_uuids', COALESCE((SELECT json_agg(DISTINCT last_connected_node_uuid ORDER BY last_connected_node_uuid)
        FROM user_traffic WHERE last_connected_node_uuid IS NOT NULL), '[]'::json),
      'stats', json_build_object(
        'user_traffic_rows',(SELECT count(*) FROM user_traffic),
        'user_traffic_used_bytes',(SELECT COALESCE(sum(used_traffic_bytes),0)::text FROM user_traffic),
        'user_traffic_lifetime_bytes',(SELECT COALESCE(sum(lifetime_used_traffic_bytes),0)::text FROM user_traffic),
        'user_traffic_with_last_node',(SELECT count(*) FROM user_traffic WHERE last_connected_node_uuid IS NOT NULL),
        'hwid_rows',(SELECT count(*) FROM hwid_user_devices),
        'hwid_users',(SELECT count(DISTINCT user_id) FROM hwid_user_devices),
        'hwid_rows_with_request_ip',(SELECT count(*) FROM hwid_user_devices WHERE request_ip IS NOT NULL),
        'node_usage_rows',(SELECT count(*) FROM nodes_user_usage_history),
        'node_usage_users',(SELECT count(DISTINCT user_id) FROM nodes_user_usage_history),
        'node_usage_nodes',(SELECT count(DISTINCT node_id) FROM nodes_user_usage_history),
        'node_usage_total_bytes',(SELECT COALESCE(sum(total_bytes),0)::text FROM nodes_user_usage_history),
        'subscription_history_rows',(SELECT count(*) FROM user_subscription_request_history),
        'subscription_history_users',(SELECT count(DISTINCT user_id) FROM user_subscription_request_history),
        'subscription_history_with_request_ip',(SELECT count(*) FROM user_subscription_request_history WHERE request_ip IS NOT NULL),
        'orphan_user_traffic',(SELECT count(*) FROM user_traffic t LEFT JOIN users u ON u.id=t.id WHERE u.id IS NULL),
        'orphan_hwid_users',(SELECT count(*) FROM hwid_user_devices h LEFT JOIN users u ON u.id=h.user_id WHERE u.id IS NULL),
        'orphan_node_usage_users',(SELECT count(*) FROM nodes_user_usage_history h LEFT JOIN users u ON u.id=h.user_id WHERE u.id IS NULL),
        'orphan_node_usage_nodes',(SELECT count(*) FROM nodes_user_usage_history h LEFT JOIN nodes n ON n.id=h.node_id WHERE n.id IS NULL),
        'orphan_last_connected_nodes',(SELECT count(*) FROM user_traffic t LEFT JOIN nodes n ON n.uuid=t.last_connected_node_uuid WHERE t.last_connected_node_uuid IS NOT NULL AND n.uuid IS NULL),
        'orphan_subscription_users',(SELECT count(*) FROM user_subscription_request_history h LEFT JOIN users u ON u.id=h.user_id WHERE u.id IS NULL)
      )
    )::text;"
    if ! (cd "$panel_dir" && docker compose exec -T remnawave-db psql -X -U "$pg_user" -d "$pg_db" -Atqc "$sql") > "$source_json"; then
        err "$(_users_msg "Could not read the related database tables." "Не удалось прочитать связанные таблицы.")"; return 1;
    fi
    jq -e '.users|type=="array"' "$source_json" >/dev/null 2>&1 || { err "$(_users_msg "Invalid database audit response." "Некорректный ответ аудита БД.")"; return 1; }

    info "$(_users_msg "Fetching the target Panel Node list (GET /api/nodes)..." "Получаем список нод целевой панели (GET /api/nodes)...")"
    http_code=$(curl -sS --connect-timeout 8 --max-time 25 -o "$nodes_json" -w '%{http_code}' \
        -K "$auth_config" -H 'Accept: application/json' "$target_url/api/nodes") || {
        err "$(_users_msg "Could not connect to the target Panel API." "Нет соединения с API целевой панели.")"; return 1;
    }
    [ "$http_code" = "200" ] || { err "$(_users_msg "The Nodes API returned HTTP $http_code (nodes:list scope required)." "API нод вернул HTTP $http_code (нужен scope nodes:list).")"; return 1; }
    jq -e '.response|type=="array"' "$nodes_json" >/dev/null 2>&1 || { err "$(_users_msg "Unexpected format in the Node list." "Неожиданный формат списка нод.")"; return 1; }

    local users_total users_mapped users_unmapped user_line username username_encoded node_total node_mapped node_unmapped node_line
    users_total=$(jq '.users|length' "$source_json")
    users_mapped=0; users_unmapped=0
    while IFS= read -r user_line; do
        username=$(printf '%s' "$user_line" | jq -r '.username')
        username_encoded=$(printf '%s' "$username" | jq -sRr @uri)
        printf '%s\n' "$user_line" > "$user_match"
        http_code=$(curl -sS --connect-timeout 8 --max-time 20 -o "$response" -w '%{http_code}' \
            -K "$auth_config" "$target_url/api/users/by-username/$username_encoded") || http_code="000"
        if [ "$http_code" = "200" ] && jq -e --arg username "$username" --slurpfile source "$user_match" '
            $source[0] as $source_user |
            .response as $target |
            ($target.id|type=="number" and . <= 9007199254740991) and
            ($target.username==$source_user.username) and
            ($target.shortUuid==$source_user.short_uuid) and
            ($target.vlessUuid==$source_user.vless_uuid) and
            ($target.trojanPassword==$source_user.trojan_password) and
            ($target.ssPassword==$source_user.ss_password)
        ' "$response" >/dev/null 2>&1; then
            users_mapped=$((users_mapped+1))
        else
            users_unmapped=$((users_unmapped+1))
        fi
    done < <(jq -c '.users[]' "$source_json")

    # Only nodes referenced by either user_traffic or nodes_user_usage_history
    # are required for the related-data phase.
    local referenced_nodes
    if ! referenced_nodes="$(jq -cn --slurpfile src "$source_json" '
      ((($src[0].node_usage_ids) as $ids |
        [$src[0].nodes[] as $node | select($ids | index($node.id)) | $node]) +
       (($src[0].last_connected_node_uuids // []) as $uuids |
        [$src[0].nodes[] as $node | select($uuids | index($node.uuid)) | $node]))
      | unique_by(.id)
    ')"; then
        err "$(_users_msg "Could not determine source Nodes for matching." "Не удалось вычислить список исходных нод для сопоставления.")"; return 1;
    fi
    node_total=$(jq 'length' <<< "$referenced_nodes")
    node_mapped=0; node_unmapped=0
    while IFS= read -r node_line; do
        local node_matches
        node_matches=$(jq --argjson source "$node_line" '
          [.response[] | select(.name==$source.name and .address==$source.address and .port==$source.port)]
        ' "$nodes_json")
        if [ "$(jq 'length' <<< "$node_matches")" = "1" ] && \
           [ "$(jq -r '.[0].id|type' <<< "$node_matches")" = "number" ] && \
           [ "$(jq -r '.[0].id <= 9007199254740991' <<< "$node_matches")" = "true" ] && \
           [ -n "$(jq -r '.[0].uuid // empty' <<< "$node_matches")" ]; then
            node_mapped=$((node_mapped+1))
        else
            node_unmapped=$((node_unmapped+1))
        fi
    done < <(jq -c '.[]' <<< "$referenced_nodes")

    echo ""
    _users_line "  Source users: $users_total; exact target API matches: $users_mapped; unmatched: $users_unmapped" "  Исходные пользователи: $users_total; точное сопоставление с целевой API: $users_mapped; не сопоставлено: $users_unmapped"
    _users_line "  Nodes referenced by related tables: $node_total; exact name+address+port matches: $node_mapped; unmatched: $node_unmapped" "  Ноды, используемые связанными таблицами: $node_total; точное сопоставление name+address+port: $node_mapped; не сопоставлено: $node_unmapped"
    echo ""
    _users_line "  Source database statistics:" "  Статистика исходной БД:"
    jq -r '.stats | to_entries[] | "    \(.key): \(.value)"' "$source_json"
    echo ""
    warn "$(_users_msg "IP addresses and HWID values were not printed; only row counts containing request_ip were counted." "IP-адреса и HWID не выводились; учитывались только количества строк с request_ip.")"
    warn "$(_users_msg "The target database was not changed. API reconciliation does not check existing HWID/history conflicts on the target side." "Целевая БД не изменялась. API-сверка не проверяет конфликты существующих HWID/истории на целевой стороне.")"
    warn "$(_users_msg "The current API audit does not verify whether accumulated counters match on the target Panel." "Текущий API-аудит не проверяет, совпадают ли накопленные счётчики на целевой панели.")"
    if [ "$users_unmapped" -gt 0 ] || [ "$node_unmapped" -gt 0 ] || \
       [ "$(jq '[.stats.orphan_user_traffic,.stats.orphan_hwid_users,.stats.orphan_node_usage_users,.stats.orphan_node_usage_nodes,.stats.orphan_last_connected_nodes,.stats.orphan_subscription_users] | add' "$source_json")" -gt 0 ]; then
        err "$(_users_msg "The audit found blocking mismatches. Related-data migration is not yet possible." "Аудит завершён с блокирующими несоответствиями. Перенос связанных данных пока невозможен.")"
        return 1
    fi
    ok "$(_users_msg "Basic user and referenced Node matching passed. This is not authorization to write." "Базовое сопоставление пользователей и используемых нод прошло. Это ещё не разрешение на запись.")"
)

