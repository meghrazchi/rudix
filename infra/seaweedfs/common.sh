# Shared by start.sh, init.sh and healthcheck.sh (POSIX sh, sourced).

BUNDLED_ENDPOINT="http://seaweedfs:8333"

fail() {
  echo "seaweedfs: $*" >&2
  exit 1
}

# True when OBJECT_STORAGE_ENDPOINT names other storage (AWS S3, a kept MinIO): the bundled
# SeaweedFS then stays idle, so nothing listens and no credentials are needed.
storage_is_external() {
  configured="${OBJECT_STORAGE_ENDPOINT:-}"
  configured="${configured%/}"
  [ -n "$configured" ] && [ "$configured" != "$BUNDLED_ENDPOINT" ]
}

# Escapes a value for a double-quoted string in JSON or in a curl configuration.
quote_safe() {
  printf '%s' "$1" | sed 's/[\\"]/\\&/g'
}
