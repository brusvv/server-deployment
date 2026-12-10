#!/usr/bin/env bash
# Validate comma- or whitespace-separated DNS hostnames and reject case-insensitive duplicates.
validate_domain_list() {
  local label="$1" raw="$2" allow_all="${3:-0}" domain normalized
  local -a domains=()
  local -A seen=()
  # Accept comma-separated wizard input and normalize it to the internal whitespace list.
  raw="${raw//,/ }"
  read -r -a domains <<< "$raw"
  if [[ "$allow_all" == 1 && "${#domains[@]}" -eq 1 && "${domains[0],,}" == "all" ]]; then
    return 0
  fi
  for domain in "${domains[@]}"; do
    [[ "$domain" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]] ||
      die "Invalid domain in $label: $domain"
    normalized="${domain,,}"
    [[ -z "${seen[$normalized]:-}" ]] || die "Duplicate domain in $label (DNS names are case-insensitive): $domain"
    seen["$normalized"]=1
  done
}
