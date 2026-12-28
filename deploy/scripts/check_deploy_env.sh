#!/bin/sh
# Pre-deploy check of the runtime env file for staging/production compose.
#
# Usage: DEPLOY_ENV_FILE_CONTENT="$ENV_FILE" check_deploy_env.sh <staging|production>
#
# The env file content is read from DEPLOY_ENV_FILE_CONTENT (KEY=VALUE lines;
# comments and blank lines ignored; the last occurrence of a key wins). Values
# are never printed, only key names.
#
# Checks:
#   - REDIS_PASSWORD is set and URL-safe ([A-Za-z0-9._~-]), because compose
#     embeds it in REDIS_URL without escaping.
#   - QDRANT_IMAGE, RABBITMQ_IMAGE are set and pinned (an explicit
#     tag other than "latest", or a digest).
#   - Object storage (ADR 0002, 0003): SEAWEEDFS_IMAGE is pinned when it is set (the compose
#     files pin a tested version). OBJECT_STORAGE_ROOT_PASSWORD, OBJECT_STORAGE_SECRET_KEY, and
#     OBJECT_STORAGE_READONLY_SECRET_KEY are not a development default. The names up to 1.9,
#     MINIO_*, count when the new name has no value. OBJECT_STORAGE_ENDPOINT does not name the
#     removed MinIO service; a leftover profile `minio` is a warning.
#   - CADDY_IMAGE (the edge proxy, 0.8.0) is set and pinned the same way.
#   - PGBOUNCER_IMAGE is pinned when it is set, and must be set when COMPOSE_PROFILES in the
#     env file (or the environment) includes `pooler`.
#   - MFA encryption key (1.0.0): when AUTH_MFA_ENABLED is not false (the default is true),
#     AUTH_MFA_ENCRYPTION_KEY or CONNECTOR_CREDENTIAL_ENCRYPTION_KEY must be set, because the
#     API refuses to start in staging and production without one (account_security.py
#     validator). Production: always an error (DEPLOY_ALLOW_UNPINNED_IMAGES does not apply);
#     staging: a warning. Only key names are printed.
#   - docproc (1.5.0, R15-02): when COMPOSE_PROFILES includes `docproc`,
#     DOCPROC_SHARED_SECRET (32+ characters), DOCPROC_S3_ACCESS_KEY, and
#     DOCPROC_S3_SECRET_KEY are set, and the access key is not OBJECT_STORAGE_ROOT_USER. R15-08: the
#     docproc image (RUDIX_DOCPROC_IMAGE; process environment wins over the env file, see
#     the loop below) is set and pinned like the other images.
# Production: failures exit 1; image checks become warnings when
# DEPLOY_ALLOW_UNPINNED_IMAGES=true. Staging: every finding is a warning.
set -eu

target="${1:-}"
case "$target" in
  staging | production) ;;
  *)
    echo "Usage: $0 <staging|production>" >&2
    exit 2
    ;;
esac

if [ -z "${DEPLOY_ENV_FILE_CONTENT:-}" ]; then
  if [ "$target" = "staging" ]; then
    echo "WARNING: DEPLOY_ENV_FILE_CONTENT is empty; skipping the staging env check." >&2
    exit 0
  fi
  echo "ERROR: DEPLOY_ENV_FILE_CONTENT is empty; cannot check the production env file." >&2
  exit 1
fi

allow_unpinned="${DEPLOY_ALLOW_UNPINNED_IMAGES:-false}"
errors=0
warnings=0

# Prints the value of the last KEY=... line (export prefix and surrounding
# quotes stripped). Prints nothing when the key is absent.
env_value() {
  printf '%s\n' "$DEPLOY_ENV_FILE_CONTENT" | awk -v key="$1" '
    {
      sub(/\r$/, "")
      line = $0
      sub(/^[ \t]+/, "", line)
      if (line == "" || substr(line, 1, 1) == "#") next
      sub(/^export[ \t]+/, "", line)
      eq = index(line, "=")
      if (eq == 0) next
      k = substr(line, 1, eq - 1)
      sub(/[ \t]+$/, "", k)
      if (k != key) next
      v = substr(line, eq + 1)
      if (v ~ /^".*"$/ || v ~ /^\047.*\047$/) v = substr(v, 2, length(v) - 2)
      found = 1
      value = v
    }
    END { if (found) printf "%s", value }
  '
}

# report <error|warning> <message>
report() {
  if [ "$1" = "error" ]; then
    echo "ERROR: $2" >&2
    errors=$((errors + 1))
  else
    echo "WARNING: $2" >&2
    warnings=$((warnings + 1))
  fi
}

severity_for() {
  if [ "$target" = "staging" ]; then
    echo warning
  elif [ "$1" = "image" ] && [ "$allow_unpinned" = "true" ]; then
    echo warning
  else
    echo error
  fi
}

redis_password="$(env_value REDIS_PASSWORD)"
if [ -z "$redis_password" ]; then
  report "$(severity_for redis)" "REDIS_PASSWORD is not set in the ${target} env file"
elif ! printf '%s' "$redis_password" | grep -Eq '^[A-Za-z0-9._~-]+$'; then
  report "$(severity_for redis)" "REDIS_PASSWORD must contain only URL-safe characters [A-Za-z0-9._~-]"
fi
unset redis_password

# PGBOUNCER_IMAGE runs only with the `pooler` profile: required then, otherwise checked
# only when set.
compose_profiles="$(env_value COMPOSE_PROFILES)"
compose_profiles="${compose_profiles:-${COMPOSE_PROFILES:-}}"
image_keys="QDRANT_IMAGE RABBITMQ_IMAGE CADDY_IMAGE"
profile_enabled() {
  printf '%s' "$compose_profiles" | tr ', ' '\n\n' | grep -qx "$1"
}
if [ -n "$(env_value PGBOUNCER_IMAGE)" ] ||
  printf '%s' "$compose_profiles" | tr ', ' '\n\n' | grep -qx pooler; then
  image_keys="$image_keys PGBOUNCER_IMAGE"
fi

if profile_enabled docproc; then
  image_keys="$image_keys RUDIX_DOCPROC_IMAGE"
fi
if [ -n "$(env_value SEAWEEDFS_IMAGE)" ]; then
  image_keys="$image_keys SEAWEEDFS_IMAGE"
fi

# storage_key <name>: the setting that counts, OBJECT_STORAGE_<name> or, when that has no
# value, its name up to 1.9 (MINIO_<name>). The compose files choose the same way.
storage_key() {
  if [ -z "$(env_value "OBJECT_STORAGE_$1")" ] && [ -n "$(env_value "MINIO_$1")" ]; then
    echo "MINIO_$1"
  else
    echo "OBJECT_STORAGE_$1"
  fi
}

for name in ROOT_PASSWORD SECRET_KEY READONLY_SECRET_KEY; do
  key="$(storage_key "$name")"
  case "$(env_value "$key")" in
    storageadmin | minioadmin)
      report "$(severity_for storage)" "${key} is the development default; set a random value"
      ;;
  esac
done
case "$(env_value OBJECT_STORAGE_ENDPOINT)" in
  http://minio | http://minio[:/]*)
    report "$(severity_for storage)" "OBJECT_STORAGE_ENDPOINT names the MinIO service that Rudix no longer runs; see docs/runbooks/MINIO_TO_SEAWEEDFS.md"
    ;;
esac
if profile_enabled minio; then
  report warning "COMPOSE_PROFILES includes minio, which no longer exists; remove it"
fi

for key in $image_keys; do
  image="$(env_value "$key")"
  # The release workflow passes the signed docproc digest in the process environment, and
  # Terraform writes it after the env file, so it wins over an env-file value.
  if [ "$key" = "RUDIX_DOCPROC_IMAGE" ] && [ -n "${RUDIX_DOCPROC_IMAGE:-}" ]; then
    image="$RUDIX_DOCPROC_IMAGE"
  fi
  # Last path segment, so a registry port (host:5000/repo) is not read as a tag.
  last_segment="${image##*/}"
  if [ -z "$image" ]; then
    report "$(severity_for image)" "${key} is not set; pin the running version (tag or digest)"
  elif printf '%s' "$image" | grep -q '@sha256:'; then
    :
  elif [ "${last_segment#*:}" = "$last_segment" ]; then
    report "$(severity_for image)" "${key} has no tag or digest; pin an exact version"
  elif [ "${last_segment##*:}" = "latest" ]; then
    report "$(severity_for image)" "${key} uses :latest; pin an exact version"
  fi
done

# The API refuses to start in staging and production with MFA on and no encryption key.
mfa_enabled="$(env_value AUTH_MFA_ENABLED | tr '[:upper:]' '[:lower:]')"
case "$mfa_enabled" in
  false | 0 | no | off | n | f) ;;
  *)
    if [ -z "$(env_value AUTH_MFA_ENCRYPTION_KEY)" ] &&
      [ -z "$(env_value CONNECTOR_CREDENTIAL_ENCRYPTION_KEY)" ]; then
      report "$(severity_for mfa)" "AUTH_MFA_ENABLED is true but neither AUTH_MFA_ENCRYPTION_KEY nor CONNECTOR_CREDENTIAL_ENCRYPTION_KEY is set; the API refuses to start in staging and production"
    fi
    ;;
esac
unset mfa_enabled

# The docproc service (R15-02) runs only with the `docproc` profile: it then needs its token
# secret (at least 32 characters) and its own storage credentials, never the administrator.
if profile_enabled docproc; then
  docproc_secret="$(env_value DOCPROC_SHARED_SECRET)"
  if [ "${#docproc_secret}" -lt 32 ]; then
    report "$(severity_for docproc)" "DOCPROC_SHARED_SECRET must be set to at least 32 characters when the docproc profile is enabled"
  fi
  unset docproc_secret
  docproc_access="$(env_value DOCPROC_S3_ACCESS_KEY)"
  if [ -z "$docproc_access" ] || [ -z "$(env_value DOCPROC_S3_SECRET_KEY)" ]; then
    report "$(severity_for docproc)" "DOCPROC_S3_ACCESS_KEY and DOCPROC_S3_SECRET_KEY must be set when the docproc profile is enabled"
  elif [ "$docproc_access" = "$(env_value "$(storage_key ROOT_USER)")" ]; then
    report "$(severity_for docproc)" "DOCPROC_S3_ACCESS_KEY must be a bucket-limited key, not OBJECT_STORAGE_ROOT_USER"
  fi
  unset docproc_access
fi

echo "Deploy env check (${target}): ${errors} error(s), ${warnings} warning(s)."
if [ "$errors" -gt 0 ]; then
  exit 1
fi
