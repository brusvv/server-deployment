#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
TEMP="$(mktemp -d)"
trap 'rm -rf -- "$TEMP"' EXIT
mkdir -p "$TEMP/bin"

cat >"$TEMP/bin/systemctl" <<'STUB'
#!/usr/bin/env bash
set -eu
case "${1:-}" in
  is-active)
    case "${3:-}" in
      systemd-active) exit 0 ;;
      *) exit 3 ;;
    esac
    ;;
  list-unit-files)
    case "${2:-}" in
      systemd-inactive) printf '%s.service enabled\n' "$2" ;;
      *) : ;;
    esac
    exit 0
    ;;
  *) exit 1 ;;
esac
STUB
cat >"$TEMP/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -eu
[[ "${1:-}" == "inspect" ]] || exit 1
case "${4:-}" in
  container-active) printf 'true\n'; exit 0 ;;
  container-inactive) printf 'false\n'; exit 0 ;;
  *) exit 1 ;;
esac
STUB
cat >"$TEMP/bin/ss" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod 0755 "$TEMP/bin/systemctl" "$TEMP/bin/docker" "$TEMP/bin/ss"
export PATH="$TEMP/bin:$PATH"
export SD_ROOT="$ROOT"

SD_REQUIRED_SERVICES="systemd-active container-active" bash "$ROOT/checks/services.sh" --strict >/dev/null
if SD_REQUIRED_SERVICES="systemd-inactive" bash "$ROOT/checks/services.sh" --strict >"$TEMP/inactive.out" 2>&1; then
  echo "Strict service acceptance incorrectly passed an inactive systemd unit." >&2
  exit 1
fi
grep -Fq "Required service/container systemd-inactive is not active or running." "$TEMP/inactive.out"

if SD_REQUIRED_SERVICES="container-inactive" bash "$ROOT/checks/services.sh" --strict >"$TEMP/container.out" 2>&1; then
  echo "Strict service acceptance incorrectly passed a stopped Docker container." >&2
  exit 1
fi
grep -Fq "Required service/container container-inactive is not active or running." "$TEMP/container.out"

if SD_REQUIRED_SERVICES="missing-service" bash "$ROOT/checks/services.sh" --strict >"$TEMP/missing.out" 2>&1; then
  echo "Strict service acceptance incorrectly passed a missing service." >&2
  exit 1
fi
grep -Fq "Required service/container missing-service is not active or running." "$TEMP/missing.out"

if bash "$ROOT/checks/services.sh" --strict >"$TEMP/no-list.out" 2>&1; then
  echo "Strict service acceptance accepted an implicit empty service set." >&2
  exit 1
fi
grep -Fq "requires an explicit SD_REQUIRED_SERVICES list" "$TEMP/no-list.out"

if SD_REQUIRED_SERVICES=
XRAY_SERVICE_HINT=systemd-inactive PUBLIC_HTTP_PORT=38080 PUBLIC_HTTPS_PORT=38443 \
 SS_BRIDGE_ENABLED=0 bash "$ROOT/modules/06-validation.sh" >"$TEMP/diagnostic.out" 2>&1 || {
  echo "Diagnostic validation unexpectedly failed with a warning-only service hint." >&2
  cat "$TEMP/diagnostic.out" >&2
  exit 1
}
grep -Fq "Diagnostic checks completed. This is not strict service acceptance or runtime acceptance" "$TEMP/diagnostic.out"
grep -Fq "systemd-inactive installed but inactive" "$TEMP/diagnostic.out"

echo "Strict service acceptance regressions passed."
systemd-active\\nmissing-service' bash "$ROOT/checks/services.sh" --strict >"$TEMP/multiline.out" 2>&1; then
  echo "Strict service acceptance silently ignored a newline-separated required service." >&2
  exit 1
fi
grep -Fq "newline characters are rejected" "$TEMP/multiline.out"

XRAY_SERVICE_HINT=systemd-inactive PUBLIC_HTTP_PORT=38080 PUBLIC_HTTPS_PORT=38443 \
 SS_BRIDGE_ENABLED=0 bash "$ROOT/modules/06-validation.sh" >"$TEMP/diagnostic.out" 2>&1 || {
  echo "Diagnostic validation unexpectedly failed with a warning-only service hint." >&2
  cat "$TEMP/diagnostic.out" >&2
  exit 1
}
grep -Fq "Diagnostic checks completed. This is not strict service acceptance or runtime acceptance" "$TEMP/diagnostic.out"
grep -Fq "systemd-inactive installed but inactive" "$TEMP/diagnostic.out"

echo "Strict service acceptance regressions passed."
