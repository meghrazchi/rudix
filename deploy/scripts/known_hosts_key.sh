#!/usr/bin/env bash
# Print the pinned host key "<type> <base64>" from known_hosts content on stdin.
#
# Used by release.yml for Terraform's var.ssh_host_key. Takes the first key whose
# type is a known SSH host key type, wherever it sits on the line, so both
# "host ssh-ed25519 AAAA..." (ssh-keyscan) and "ssh-ed25519 AAAA..." work. Comment
# lines, blank lines and Windows line endings are ignored. Put the ed25519 line
# first to pin that key.
#
# On failure it exits 1 and describes the content's shape (line and field counts)
# without printing it.
set -euo pipefail

content="$(cat)"
key="$(
  printf '%s\n' "$content" | awk '
    { sub(/\r$/, "") }
    /^[[:space:]]*(#|$)/ { next }
    {
      for (i = 1; i < NF; i++) {
        if ($i ~ /^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com)$/ \
            && $(i + 1) ~ /^[A-Za-z0-9+\/]+=*$/) {
          print $i " " $(i + 1)
          exit
        }
      }
    }
  '
)"

if [ -n "$key" ]; then
  printf '%s\n' "$key"
  exit 0
fi

shape="$(
  printf '%s\n' "$content" | awk '
    { sub(/\r$/, "") }
    /^[[:space:]]*(#|$)/ { comments++; next }
    { lines++; fields = fields (fields ? "," : "") NF }
    END { printf "%d key line(s) with field counts [%s], %d comment/blank line(s)", lines, fields, comments }
  '
)"
echo "No SSH host key found in the known_hosts content: ${shape}." >&2
echo "Expected lines like 'host ssh-ed25519 AAAA...' from: ssh-keyscan -p <port> <host>" >&2
echo "Set multi-line values from a file: gh secret set <NAME> < known_hosts_file" >&2
exit 1
