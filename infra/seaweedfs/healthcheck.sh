#!/bin/sh
# Container health: the S3 gateway answers and the volume server has joined the master. After
# a restart the gateway is up about ten seconds earlier, and reads would hang until then.
# Idle (other storage configured) counts as healthy.
set -eu
. "$(dirname "$0")/common.sh"
if storage_is_external; then exit 0; fi
curl -fsS --max-time 2 -o /dev/null http://127.0.0.1:8333/healthz
curl -fsS --max-time 2 http://127.0.0.1:9333/dir/status | grep -Eq '"DataCenters": *\['
