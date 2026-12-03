#!/bin/sh
# Rewrites a host .env for a rollback (run on the host by rollback_compose_remote.sh).
#
# Usage: rollback_env_rewrite.sh <env-file> <images-env-file>
#
# Drops every RUDIX_*_IMAGE= line and appends the images file. When the images file
# carries no RUDIX_DOCPROC_IMAGE (the target release has no docproc image), `docproc` is
# also removed from COMPOSE_PROFILES, so compose does not try to pull the unset image
# (registry.invalid/rudix/docproc:unset) after .env has been rewritten (R15-08).
set -eu

env_file="${1:?env file}"
images_file="${2:?images file}"

tmp_file="${env_file}.rewrite.tmp"
grep -v '^RUDIX_.*_IMAGE=' "$env_file" > "$tmp_file" || true

if ! grep -q '^RUDIX_DOCPROC_IMAGE=' "$images_file"; then
  # Handles COMPOSE_PROFILES=a,docproc,b, optional quotes, and spaces around commas.
  awk '
    /^[ \t]*(export[ \t]+)?COMPOSE_PROFILES=/ {
      prefix = $0
      sub(/COMPOSE_PROFILES=.*/, "", prefix)
      value = substr($0, index($0, "=") + 1)
      gsub(/["\047]/, "", value)
      n = split(value, parts, /[ ,]+/)
      kept = ""
      for (i = 1; i <= n; i++) {
        if (parts[i] == "" || parts[i] == "docproc") continue
        kept = kept == "" ? parts[i] : kept "," parts[i]
      }
      print prefix "COMPOSE_PROFILES=" kept
      next
    }
    { print }
  ' "$tmp_file" > "${tmp_file}.2"
  mv "${tmp_file}.2" "$tmp_file"
fi

cat "$images_file" >> "$tmp_file"
mv "$tmp_file" "$env_file"
