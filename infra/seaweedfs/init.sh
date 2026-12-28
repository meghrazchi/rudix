#!/bin/sh
# One-shot setup of the bundled SeaweedFS: creates the bucket, keeps it private, and turns
# versioning on when OBJECT_STORAGE_BUCKET_VERSIONING=true. Safe to run again.
#
# It first refuses to go on when the old MinIO volume (mounted read-only at /legacy) still
# holds this bucket's files and nobody confirmed that they were copied: the application would
# otherwise start with an empty store (docs/runbooks/MINIO_TO_SEAWEEDFS.md).
set -eu
umask 077

. "$(dirname "$0")/common.sh"

if storage_is_external; then
  case "$OBJECT_STORAGE_ENDPOINT" in http://minio | http://minio[:/]*)
    fail "OBJECT_STORAGE_ENDPOINT names the MinIO service that Rudix no longer runs. Remove the" \
      "setting and copy the files: docs/runbooks/MINIO_TO_SEAWEEDFS.md" ;;
  esac
  echo "seaweedfs-init: OBJECT_STORAGE_ENDPOINT names other storage; nothing to set up"
  exit 0
fi

bucket="${OBJECT_STORAGE_BUCKET:-}"
[ -n "$bucket" ] || fail "OBJECT_STORAGE_BUCKET is not set"
legacy="${LEGACY_MINIO_DIR:-/legacy}"

if [ "${MINIO_DATA_MIGRATED:-false}" != "true" ] && [ -e "$legacy/$bucket" ]; then
  # An unreadable directory fails here too: never guess that it is empty.
  entries="$(ls -A "$legacy/$bucket")" || fail "cannot read the old MinIO volume"
  if [ -n "$entries" ]; then
    cat >&2 <<EOF
seaweedfs-init: STOPPED. The MinIO volume of this installation still holds files of the
bucket "$bucket", and Rudix now stores files in SeaweedFS. Nothing was changed or deleted.
Choose one:
  1. Copy the files, then set MINIO_DATA_MIGRATED=true in .env.
     Steps: docs/runbooks/MINIO_TO_SEAWEEDFS.md
  2. The old files are not needed (a test installation): set MINIO_DATA_MIGRATED=true.
EOF
    exit 1
  fi
fi

endpoint="${SEAWEEDFS_INIT_ENDPOINT:-$BUNDLED_ENDPOINT}"

# signed <curl arguments>: one request as the administrator, prints the HTTP status. The
# credentials go through standard input, never the command line.
signed() {
  printf 'user = "%s:%s"\n' "$OBJECT_STORAGE_ROOT_USER" "$(quote_safe "$OBJECT_STORAGE_ROOT_PASSWORD")" |
    curl -sS --config - --max-time 20 --aws-sigv4 "aws:amz:us-east-1:s3" -o /dev/null \
      -w '%{http_code}' "$@"
}

anonymous_status() {
  curl -sS --max-time 20 -o /dev/null -w '%{http_code}' "$endpoint/$1"
}

exists="$(signed --head "$endpoint/$bucket")"
case "$exists" in
  200) echo "seaweedfs-init: the bucket exists" ;;
  404)
    created="$(signed -X PUT "$endpoint/$bucket")"
    [ "$created" = "200" ] || fail "creating the bucket answered HTTP $created"
    echo "seaweedfs-init: the bucket was created"
    ;;
  *) fail "checking the bucket answered HTTP $exists" ;;
esac

if [ "${OBJECT_STORAGE_BUCKET_VERSIONING:-false}" = "true" ]; then
  body='<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Status>Enabled</Status></VersioningConfiguration>'
  enabled="$(signed -X PUT -H "Content-Type: application/xml" --data-binary "$body" \
    "$endpoint/$bucket?versioning=")"
  [ "$enabled" = "200" ] || fail "turning versioning on answered HTTP $enabled"
  echo "seaweedfs-init: versioning is on"
fi

# Proof that the store is private: a request without a signature must be refused.
for path in "" "$bucket" "$bucket?list-type=2"; do
  status="$(anonymous_status "$path")"
  [ "$status" = "403" ] || fail "an unsigned request answered HTTP $status instead of 403"
done
echo "seaweedfs-init: ready, unsigned requests are refused"
