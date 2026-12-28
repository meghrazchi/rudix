#!/bin/sh
set -eu

environment_name="${1:-}"
if [ -z "$environment_name" ]; then
  echo "Usage: $0 <staging|production>" >&2
  exit 1
fi

required_vars="DEPLOY_SSH_HOST DEPLOY_SSH_USER DEPLOY_SSH_PRIVATE_KEY DEPLOY_APP_PATH DEPLOY_ENV_FILE_CONTENT DEPLOY_REGISTRY DEPLOY_REGISTRY_USER DEPLOY_REGISTRY_PASSWORD DEPLOY_API_IMAGE DEPLOY_WORKER_IMAGE DEPLOY_FRONTEND_IMAGE"
for var_name in $required_vars; do
  eval "value=\${$var_name:-}"
  if [ -z "$value" ]; then
    echo "Missing required variable: $var_name" >&2
    exit 1
  fi
done

compose_file="docker-compose.${environment_name}.yml"
compose_source="deploy/compose/${compose_file}"
if [ ! -f "$compose_source" ]; then
  echo "Compose template not found: $compose_source" >&2
  exit 1
fi

# Pinned host key (<ENV>_SSH_KNOWN_HOSTS or DEPLOY_SSH_KNOWN_HOSTS); see ssh_common.sh.
. "$(dirname "$0")/ssh_common.sh"
rudix_ssh_setup "$environment_name"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"; rudix_ssh_cleanup' EXIT

cp "$compose_source" "$tmp_dir/$compose_file"
printf '%s\n' "$DEPLOY_ENV_FILE_CONTENT" > "$tmp_dir/.env"
cat >> "$tmp_dir/.env" <<EOF
RUDIX_API_IMAGE=$DEPLOY_API_IMAGE
RUDIX_WORKER_IMAGE=$DEPLOY_WORKER_IMAGE
RUDIX_FRONTEND_IMAGE=$DEPLOY_FRONTEND_IMAGE
EOF
# docproc image (1.5.0, R15-08): optional, only the docproc profile uses it.
if [ -n "${DEPLOY_DOCPROC_IMAGE:-}" ]; then
  printf 'RUDIX_DOCPROC_IMAGE=%s\n' "$DEPLOY_DOCPROC_IMAGE" >> "$tmp_dir/.env"
fi
# Compose profiles (R08-12): DEPLOY_COMPOSE_PROFILES wins when set (even empty); otherwise a
# COMPOSE_PROFILES line in the env file is kept; otherwise the release defaults (staging runs
# Neo4j, production runs Matomo). docker compose reads COMPOSE_PROFILES from .env.
if [ -n "${DEPLOY_COMPOSE_PROFILES+x}" ]; then
  printf 'COMPOSE_PROFILES=%s\n' "$DEPLOY_COMPOSE_PROFILES" >> "$tmp_dir/.env"
elif ! printf '%s\n' "$DEPLOY_ENV_FILE_CONTENT" | grep -qE '^[[:space:]]*(export[[:space:]]+)?COMPOSE_PROFILES='; then
  case "$environment_name" in
    staging) printf 'COMPOSE_PROFILES=graph\n' >> "$tmp_dir/.env" ;;
    production) printf 'COMPOSE_PROFILES=analytics\n' >> "$tmp_dir/.env" ;;
  esac
fi

# shellcheck disable=SC2086
ssh $ssh_opts "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST" "mkdir -p '$DEPLOY_APP_PATH'"
# shellcheck disable=SC2086
scp $scp_opts "$tmp_dir/$compose_file" "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST:$DEPLOY_APP_PATH/$compose_file"
# shellcheck disable=SC2086
scp $scp_opts "$tmp_dir/.env" "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST:$DEPLOY_APP_PATH/.env"
# RabbitMQ configuration mounted by the compose file from ./rabbitmq (R06-03). Without it
# Docker would create empty directories at the mount paths and RabbitMQ would not start.
for rabbitmq_file in infra/rabbitmq/rabbitmq.conf infra/rabbitmq/enabled_plugins; do
  if [ ! -f "$rabbitmq_file" ]; then
    echo "RabbitMQ configuration not found: $rabbitmq_file" >&2
    exit 1
  fi
done
# shellcheck disable=SC2086
ssh $ssh_opts "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST" "mkdir -p '$DEPLOY_APP_PATH/rabbitmq'"
# shellcheck disable=SC2086
scp $scp_opts infra/rabbitmq/rabbitmq.conf infra/rabbitmq/enabled_plugins "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST:$DEPLOY_APP_PATH/rabbitmq/"
# SeaweedFS start, setup, and health scripts, mounted read-only from ./seaweedfs (ADR 0002).
seaweedfs_sources=""
for seaweedfs_file in common.sh start.sh init.sh healthcheck.sh; do
  if [ ! -f "infra/seaweedfs/$seaweedfs_file" ]; then
    echo "SeaweedFS script not found: infra/seaweedfs/$seaweedfs_file" >&2
    exit 1
  fi
  seaweedfs_sources="$seaweedfs_sources infra/seaweedfs/$seaweedfs_file"
done
# shellcheck disable=SC2086
ssh $ssh_opts "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST" "mkdir -p '$DEPLOY_APP_PATH/seaweedfs'"
# shellcheck disable=SC2086
scp $scp_opts $seaweedfs_sources "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST:$DEPLOY_APP_PATH/seaweedfs/"
# Edge proxy configuration (R08-01), mounted read-only from ./edge. Operator TLS files
# (EDGE_TLS_MODE=files) live in ./edge/certs on the host and are not copied from here.
edge_files="Caddyfile tls_acme tls_files tls_internal noindex_true noindex_false matomo_on matomo_off"
edge_sources=""
for edge_file in $edge_files; do
  if [ ! -f "deploy/compose/edge/$edge_file" ]; then
    echo "Edge configuration not found: deploy/compose/edge/$edge_file" >&2
    exit 1
  fi
  edge_sources="$edge_sources deploy/compose/edge/$edge_file"
done
# shellcheck disable=SC2086
ssh $ssh_opts "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST" "mkdir -p '$DEPLOY_APP_PATH/edge'"
# shellcheck disable=SC2086
scp $scp_opts $edge_sources "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST:$DEPLOY_APP_PATH/edge/"

# shellcheck disable=SC2086
ssh $ssh_opts "$DEPLOY_SSH_USER@$DEPLOY_SSH_HOST" "
  set -eu
  cd '$DEPLOY_APP_PATH'
  echo '$DEPLOY_REGISTRY_PASSWORD' | docker login -u '$DEPLOY_REGISTRY_USER' --password-stdin '$DEPLOY_REGISTRY'
  docker compose -f '$compose_file' pull
  docker compose -f '$compose_file' run --rm api alembic upgrade head
  docker compose -f '$compose_file' run --rm api python -m app.clients.qdrant_bootstrap
  if grep -qE '^ENTERPRISE_GRAPH_ENABLED=true' .env; then
    docker compose -f '$compose_file' run --rm api python scripts/run_graph_migrations.py
  fi
  # --remove-orphans stops services the compose file no longer defines, such as the single
  # 0.5.0 worker that the 0.6.0 pools replace (R06-04).
  # --wait: the checks below run once every started service is running or healthy.
  docker compose -f '$compose_file' up -d --wait --remove-orphans
  # Port 8000 is no longer published on the host (R08-01): check inside the api container.
  docker compose -f '$compose_file' exec -T api python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=5)\"
  docker compose -f '$compose_file' exec -T api python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready', timeout=5)\"
"

echo "Remote deployment completed for ${environment_name}."
