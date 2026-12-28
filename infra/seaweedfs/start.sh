#!/bin/sh
# Starts the bundled single-node SeaweedFS with its S3 gateway (ADR 0002).
#
# Master, volume server, and filer have no login of their own, so they listen on the
# container's loopback only. Other containers reach two ports: S3 (8333), where every request
# needs a signature, and Prometheus metrics (9327).
#
# Credentials come from the environment and are written to a file on a memory file system:
#   OBJECT_STORAGE_ROOT_USER /
#   OBJECT_STORAGE_ROOT_PASSWORD               administrator (required)
#   OBJECT_STORAGE_ACCESS_KEY /
#   OBJECT_STORAGE_SECRET_KEY                  the application: one bucket; skipped when it is
#                                              the administrator's key
#   DOCPROC_S3_ACCESS_KEY / _SECRET_KEY        document-processing service: one bucket (optional)
#   OBJECT_STORAGE_READONLY_ACCESS_KEY /
#   OBJECT_STORAGE_READONLY_SECRET_KEY         backup jobs: read one bucket (optional)
# Without credentials SeaweedFS would serve everyone, so a missing one stops the start.
set -eu
umask 077

. "$(dirname "$0")/common.sh"

if storage_is_external; then
  echo "seaweedfs: OBJECT_STORAGE_ENDPOINT names other storage; the bundled SeaweedFS stays idle"
  exec sleep 2147483647
fi

config_file="${SEAWEEDFS_S3_CONFIG_FILE:-/run/seaweedfs/s3.json}"
bucket="${OBJECT_STORAGE_BUCKET:-}"
[ -n "$bucket" ] || fail "OBJECT_STORAGE_BUCKET is not set"

identities=""
known_keys=" "

# add_identity <name> <access key> <secret key> <actions as JSON list items>
add_identity() {
  [ -n "$2" ] || fail "the $1 access key is empty"
  [ -n "$3" ] || fail "the $1 secret key is empty"
  # An access key travels inside a signature header, so its characters are limited.
  case "$2" in *[!A-Za-z0-9._@+=-]*) fail "the $1 access key has unsupported characters" ;; esac
  case "$3" in *[![:print:]]*) fail "the $1 secret key has unsupported characters" ;; esac
  [ "${#3}" -ge 8 ] || fail "the $1 secret key is shorter than 8 characters"
  if [ "${SEAWEEDFS_ALLOW_DEFAULT_CREDENTIALS:-false}" != "true" ]; then
    # The development defaults of this version and of the versions up to 1.9.
    case "$3" in storageadmin | minioadmin)
      fail "the $1 secret key is the development default; set a random one" ;;
    esac
  fi
  case "$known_keys" in *" $2 "*) fail "the $1 access key is already used by another identity" ;; esac
  known_keys="$known_keys$2 "
  identities="$identities${identities:+,}
    {\"name\": \"$1\", \"credentials\": [{\"accessKey\": \"$2\", \"secretKey\": \"$(quote_safe "$3")\"}],
     \"actions\": [$4]}"
}

read_write="\"Read:$bucket\", \"Write:$bucket\", \"List:$bucket\", \"Tagging:$bucket\""

root_user="${OBJECT_STORAGE_ROOT_USER:-}"
add_identity administrator "$root_user" "${OBJECT_STORAGE_ROOT_PASSWORD:-}" '"Admin"'

if [ -n "${OBJECT_STORAGE_ACCESS_KEY:-}" ] && [ "$OBJECT_STORAGE_ACCESS_KEY" = "$root_user" ]; then
  [ "${OBJECT_STORAGE_SECRET_KEY:-}" = "$OBJECT_STORAGE_ROOT_PASSWORD" ] ||
    fail "OBJECT_STORAGE_ACCESS_KEY equals OBJECT_STORAGE_ROOT_USER but the two secret keys differ"
elif [ -n "${OBJECT_STORAGE_ACCESS_KEY:-}" ]; then
  add_identity application "$OBJECT_STORAGE_ACCESS_KEY" "${OBJECT_STORAGE_SECRET_KEY:-}" "$read_write"
fi
# The service may share the administrator's (development) or the application's key.
if [ -n "${DOCPROC_S3_ACCESS_KEY:-}" ] && [ "$DOCPROC_S3_ACCESS_KEY" != "$root_user" ] &&
  [ "$DOCPROC_S3_ACCESS_KEY:${DOCPROC_S3_SECRET_KEY:-}" != "${OBJECT_STORAGE_ACCESS_KEY:-}:${OBJECT_STORAGE_SECRET_KEY:-}" ]; then
  add_identity docproc "$DOCPROC_S3_ACCESS_KEY" "${DOCPROC_S3_SECRET_KEY:-}" "$read_write"
fi
if [ -n "${OBJECT_STORAGE_READONLY_ACCESS_KEY:-}" ]; then
  add_identity readonly "$OBJECT_STORAGE_READONLY_ACCESS_KEY" \
    "${OBJECT_STORAGE_READONLY_SECRET_KEY:-}" "\"Read:$bucket\", \"List:$bucket\""
fi

printf '{"identities": [%s\n]}\n' "$identities" > "$config_file"
unset identities known_keys OBJECT_STORAGE_ROOT_PASSWORD OBJECT_STORAGE_SECRET_KEY \
  OBJECT_STORAGE_READONLY_SECRET_KEY DOCPROC_S3_SECRET_KEY MINIO_ROOT_PASSWORD MINIO_SECRET_KEY

# SeaweedFS answers an upload before the disk has it unless the bucket asks for fsync. Rudix
# records a file as stored after that answer, so it asks, once the server is up. The rule is
# kept in the filer; setting it again on every start changes nothing.
write_uploads_through() {
  attempts=0
  until sh "$(dirname "$0")/healthcheck.sh" 2>/dev/null; do
    attempts=$((attempts + 1))
    [ "$attempts" -lt 120 ] || break
    sleep 1
  done
  if printf 'fs.configure -locationPrefix=/buckets/%s/ -fsync -apply\n' "$bucket" |
    weed shell -master 127.0.0.1:9333 2>&1 | grep -q '"fsync": *true'; then
    echo "seaweedfs: uploads are written through to the disk"
  else
    echo "seaweedfs: WARNING: could not turn on fsync for the bucket" >&2
  fi
}
write_uploads_through &

# -volume.max=0: as many volumes as the disk holds. Volumes are files of up to
# SEAWEEDFS_VOLUME_SIZE_MB; they grow as they fill and are not preallocated.
exec /entrypoint.sh server \
  -dir=/data \
  -ip=127.0.0.1 -ip.bind=127.0.0.1 \
  -master.volumeSizeLimitMB="${SEAWEEDFS_VOLUME_SIZE_MB:-1024}" \
  -master.defaultReplication=000 \
  -volume.max=0 -volume.minFreeSpace="${SEAWEEDFS_MIN_FREE_SPACE:-1GiB}" \
  -filer -filer.disableDirListing \
  -s3 -s3.port=8333 -s3.ip.bind=0.0.0.0 -s3.config="$config_file" \
  -s3.iam=false -s3.autoCreateBucket=false -s3.port.iceberg=0 -s3.port.lance=0 \
  -metricsIp=0.0.0.0 -metricsPort=9327
