#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT

run_validation() {
  local sni="$1" web="$2" redirects="$3" allow_all="${4:-0}"
  SD_ROOT="$ROOT" SNI="$sni" WEB="$web" REDIRECTS="$redirects" ALLOW_ALL="$allow_all" bash -c '
    set -Eeuo pipefail
    source "$SD_ROOT/lib/common.sh"
    source "$SD_ROOT/lib/domain-validation.sh"
    validate_domain_list "Remnawave SNI/WEB" "$SNI $WEB"
    validate_domain_list "HTTP redirect allowlist" "$REDIRECTS" "$ALLOW_ALL"
  '
}

run_validation "edge.example.com" "web.example.net" "edge.example.com web.example.net redirect.example.org"
run_validation "edge.example.com,api.example.com" "web.example.net" "redirect.example.org,other.example.net"
run_validation "" "web.example.net" "ALL" 1
run_validation "" "web.example.net" ""

if run_validation "edge.example.com,EDGE.EXAMPLE.COM" "web.example.net" ""; then
  echo "Case-insensitive duplicate in SNI list unexpectedly passed" >&2
  exit 1
fi
if run_validation "edge.example.com" "EDGE.EXAMPLE.COM" ""; then
  echo "Case-insensitive duplicate between SNI and WEB unexpectedly passed" >&2
  exit 1
fi
if run_validation "edge.example.com" "web.example.net" "redirect.example.org REDIRECT.EXAMPLE.ORG"; then
  echo "Case-insensitive duplicate in redirect allowlist unexpectedly passed" >&2
  exit 1
fi
if run_validation "edge..example.com" "web.example.net" ""; then
  echo "Malformed domain unexpectedly passed" >&2
  exit 1
fi
if run_validation "edge.example.com" "web.example.net" "https://redirect.example.org"; then
  echo "URL rather than hostname unexpectedly passed" >&2
  exit 1
fi
if run_validation "edge.example.com" "web.example.net" "all redirect.example.org" 1; then
  echo "'all' mixed with hostnames unexpectedly passed" >&2
  exit 1
fi
if run_validation "all" "web.example.net" ""; then
  echo "'all' unexpectedly passed as a Remnawave SNI hostname" >&2
  exit 1
fi

# The all-host redirect sentinel is a policy token, not a DNS hostname.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/getent" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$GETENT_CALLS"
exit 0
SH
chmod +x "$tmp/bin/getent"
GETENT_CALLS="$tmp/getent.calls" SD_ROOT="$ROOT" REMNAWAVE_SNI_DOMAINS="edge.example.com,api.example.com" WEB_DOMAIN="web.example.net" HTTP_REDIRECT_DOMAINS="ALL" PATH="$tmp/bin:$PATH" bash "$ROOT/checks/domains.sh" >/dev/null
if grep -qi '^ahosts all
  echo "DNS checker attempted to resolve the all sentinel" >&2
  exit 1
fi
if grep -q '^ahostsv4\? edge.example.com,api.example.com
echo "Optional SNI, domain syntax, redirect sentinel and DNS validation tests passed."
 "$tmp/getent.calls"; then
  echo "DNS checker attempted to resolve the all sentinel" >&2
  exit 1
fi

echo "Optional SNI, domain syntax, redirect sentinel and DNS validation tests passed."
 "$tmp/getent.calls"; then
  echo "DNS checker passed a comma-joined hostname instead of parsing the list" >&2
  exit 1
fi

echo "Optional SNI, domain syntax, redirect sentinel and DNS validation tests passed."
 "$tmp/getent.calls"; then
  echo "DNS checker attempted to resolve the all sentinel" >&2
  exit 1
fi

echo "Optional SNI, domain syntax, redirect sentinel and DNS validation tests passed."
