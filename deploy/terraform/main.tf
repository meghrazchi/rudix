locals {
  compose_filename = "docker-compose.${var.environment_name}.yml"
  # seaweedfs-init is deliberately excluded: it's a one-shot container (bucket
  # setup) that exits 0 on success, but `docker compose up --wait` treats any
  # explicitly-targeted service transitioning to "exited" as a wait failure,
  # regardless of exit code (observed directly in a staging deploy run). It
  # still runs correctly on its own: api/worker declare
  # `depends_on: seaweedfs-init: condition: service_completed_successfully`,
  # which Compose enforces via normal dependency resolution (unrelated to
  # `--wait`) the moment the migration step below starts the api container.
  # Per environment: neo4j sits behind the `graph` profile in both compose files
  # (R08-12) and only staging runs it, so the default omits it; staging appends
  # neo4j through TF_VAR_infra_services (naming a service also enables its profile).
  infra_services = var.infra_services
  # RabbitMQ configuration (R06-03) that the staging and production compose files mount
  # read-only from ./rabbitmq next to them. Without these files Docker creates empty
  # directories at the mount paths and RabbitMQ does not start.
  rabbitmq_config_dir = "${path.module}/../../infra/rabbitmq"
  # SeaweedFS start, setup, and health scripts (ADR 0002), mounted read-only from
  # ./seaweedfs next to the compose file.
  seaweedfs_config_dir = "${path.module}/../../infra/seaweedfs"
  seaweedfs_files      = ["common.sh", "start.sh", "init.sh", "healthcheck.sh"]
  # Edge proxy (R08-01): the Caddyfile and its snippets, mounted read-only from ./edge next to
  # the compose file. Operator TLS files (EDGE_TLS_MODE=files) stay on the host in ./edge/certs.
  edge_config_dir = "${path.module}/../compose/edge"
  edge_files = [
    "Caddyfile", "tls_acme", "tls_files", "tls_internal",
    "noindex_true", "noindex_false", "matomo_on", "matomo_off",
  ]
  # The remote backup gate runs in the release workflow
  # (deploy/scripts/check_remote_backups.sh) before Terraform starts, so it is
  # no longer repeated here.
  deploy_env_content = <<-EOT
${var.env_file_content}
RUDIX_API_IMAGE=${var.api_image}
RUDIX_WORKER_IMAGE=${var.worker_image}
RUDIX_FRONTEND_IMAGE=${var.frontend_image}
%{if var.docproc_image != ""~}
RUDIX_DOCPROC_IMAGE=${var.docproc_image}
%{endif~}
NEO4J_USERNAME=${var.neo4j_username}
NEO4J_PASSWORD=${var.neo4j_password}
%{if var.compose_profiles != ""~}
COMPOSE_PROFILES=${var.compose_profiles}
%{endif~}
EOT
  # Kept out of deploy_env_content deliberately: that file is written
  # persistently to the host and consumed by every service on every
  # container start, but the bootstrap credentials are only needed once, for
  # the single one-off `docker compose run` below. Written to its own file
  # (never shell-interpolated) so an admin password containing quotes or
  # other shell-special characters can't break the remote script, then
  # removed immediately after use.
  bootstrap_env_content = <<-EOT
BOOTSTRAP_ADMIN_EMAIL=${var.bootstrap_admin_email}
BOOTSTRAP_ADMIN_PASSWORD=${var.bootstrap_admin_password}
EOT
}

resource "null_resource" "compose_rollout" {
  triggers = {
    environment_name = var.environment_name
    ssh_host         = var.ssh_host
    app_path         = var.app_path
    compose_sha      = filesha256(var.compose_file_path)
    rabbitmq_conf    = filesha256("${local.rabbitmq_config_dir}/rabbitmq.conf")
    rabbitmq_plugins = filesha256("${local.rabbitmq_config_dir}/enabled_plugins")
    edge_config      = sha256(join(",", [for name in local.edge_files : filesha256("${local.edge_config_dir}/${name}")]))
    seaweedfs_config = sha256(join(",", [for name in local.seaweedfs_files : filesha256("${local.seaweedfs_config_dir}/${name}")]))
    compose_profiles = var.compose_profiles
    env_sha          = sha256(var.env_file_content)
    api_image        = var.api_image
    worker_image     = var.worker_image
    frontend_image   = var.frontend_image
    docproc_image    = var.docproc_image
    migration_cmd    = var.migration_command
    # Kept (now informational only) so existing state does not churn.
    backup_check = tostring(var.backup_check_enabled)
  }

  # Host key pinned: var.ssh_host_key is "<type> <base64>" (fields 2 and 3 of the
  # host's known_hosts line). With remote state an unchanged redeploy is a no-op;
  # `terraform apply -replace=null_resource.compose_rollout` forces a rollout.
  connection {
    type        = "ssh"
    host        = var.ssh_host
    port        = var.ssh_port
    user        = var.ssh_user
    private_key = var.ssh_private_key
    host_key    = var.ssh_host_key
    timeout     = "3m"
  }

  provisioner "remote-exec" {
    inline = [
      "mkdir -p '${var.app_path}/rabbitmq'",
      "mkdir -p '${var.app_path}/seaweedfs'",
      "mkdir -p '${var.app_path}/edge'",
    ]
  }

  provisioner "file" {
    source      = var.compose_file_path
    destination = "${var.app_path}/${local.compose_filename}"
  }

  provisioner "file" {
    source      = "${local.rabbitmq_config_dir}/rabbitmq.conf"
    destination = "${var.app_path}/rabbitmq/rabbitmq.conf"
  }

  provisioner "file" {
    source      = "${local.rabbitmq_config_dir}/enabled_plugins"
    destination = "${var.app_path}/rabbitmq/enabled_plugins"
  }

  provisioner "file" {
    source      = "${local.seaweedfs_config_dir}/"
    destination = "${var.app_path}/seaweedfs"
  }

  # The whole edge directory in one upload (the trailing slash copies its contents): one
  # SSH connection instead of one per file, which keeps the rollout under host SSH
  # rate limits (ufw limit, fail2ban, MaxStartups). Files already on the host, such as
  # ./edge/certs for EDGE_TLS_MODE=files, are left in place.
  provisioner "file" {
    source      = "${local.edge_config_dir}/"
    destination = "${var.app_path}/edge"
  }

  provisioner "file" {
    content     = local.deploy_env_content
    destination = "${var.app_path}/.env"
  }

  provisioner "file" {
    content     = var.registry_password
    destination = "${var.app_path}/.registry_password"
  }

  provisioner "file" {
    content     = local.bootstrap_env_content
    destination = "${var.app_path}/.bootstrap_admin_env"
  }

  provisioner "remote-exec" {
    inline = [
      "set -eu",
      "cd '${var.app_path}'",
      "cat .registry_password | docker login -u '${var.registry_user}' --password-stdin '${var.registry}'",
      "rm -f .registry_password",
      "docker image prune -f",
      "docker compose -f '${local.compose_filename}' pull",
      "docker compose -f '${local.compose_filename}' up -d --wait ${local.infra_services}",
      "docker compose -f '${local.compose_filename}' run --rm api ${var.migration_command}",
      # Neo4j graph migrations (R04-12): the API no longer runs them at startup in
      # staging/production. The script exits 0 without touching Neo4j unless
      # ENTERPRISE_GRAPH_ENABLED=true, and non-zero on failure.
      "docker compose -f '${local.compose_filename}' run --rm api python scripts/run_graph_migrations.py",
      # Idempotent: bootstrap_admin.py no-ops unless the database has zero
      # organizations, so this is safe to run on every deploy. `docker compose
      # run`'s file-based env flag isn't universally available across Compose
      # versions (--env-file vs --env-from-file, and older CLIs have neither),
      # so instead parse the file as plain KEY=value data (never as shell
      # code — `.`/source would mis-parse a password containing quotes or
      # other shell-special characters) and forward each var by name only
      # (`-e VAR`, no `=value`) so Compose reads it from the shell rather than
      # the command line.
      "while IFS='=' read -r key value; do [ -n \"$key\" ] && export \"$key=$value\"; done < .bootstrap_admin_env",
      "docker compose -f '${local.compose_filename}' run --rm -e BOOTSTRAP_ADMIN_EMAIL -e BOOTSTRAP_ADMIN_PASSWORD api python scripts/bootstrap_admin.py",
      "rm -f .bootstrap_admin_env",
      # --remove-orphans stops services the compose file no longer defines, such as the
      # single 0.5.0 `worker` that the 0.6.0 pools replace (R06-04); left running it would
      # keep consuming every queue with the previous image.
      "docker compose -f '${local.compose_filename}' up -d --wait --remove-orphans",
      "docker image prune -f",
      "docker compose -f '${local.compose_filename}' exec -T api python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=5)\"",
      "docker compose -f '${local.compose_filename}' exec -T api python -c \"import urllib.request, sys; r=urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready', timeout=5); print(r.read().decode())\" || true",
    ]
  }
}

output "deployment_target" {
  value = {
    environment = var.environment_name
    host        = var.ssh_host
    app_path    = var.app_path
    compose     = local.compose_filename
  }
}
