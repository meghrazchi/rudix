# Shared by start.sh, init.sh and healthcheck.sh (POSIX sh, sourced).

BUNDLED_ENDPOINT="http://seaweedfs:8333"

# Names up to 1.9: MINIO_<name> still counts when OBJECT_STORAGE_<name> has no value.
# MINIO_ENDPOINT is not among them: it may still name the removed MinIO, and only
# OBJECT_STORAGE_ENDPOINT decides whether other storage is used.
for name in ROOT_USER ROOT_PASSWORD ACCESS_KEY SECRET_KEY BUCKET BUCKET_VERSIONING; do
  eval "OBJECT_STORAGE_$name=\"\${OBJECT_STORAGE_$name:-\${MINIO_$name:-}}\""
done
unset name

fail() {
  echo "seaweedfs: $*" >&2
  exit 1
}

# True when OBJECT_STORAGE_ENDPOINT names other storage (AWS S3, a store of your own): the
# bundled SeaweedFS then stays idle, so nothing listens and no credentials are needed.
storage_is_external() {
  configured="${OBJECT_STORAGE_ENDPOINT:-}"
  configured="${configured%/}"
  [ -n "$configured" ] && [ "$configured" != "$BUNDLED_ENDPOINT" ]
}

# Escapes a value for a double-quoted string in JSON or in a curl configuration.
quote_safe() {
  printf '%s' "$1" | sed 's/[\\"]/\\&/g'
}
