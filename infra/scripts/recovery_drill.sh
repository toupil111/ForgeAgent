#!/bin/sh
# 本地故障演练：丢失 Redis 队列消息后由 PostgreSQL 扫描恢复 Run，并验证数据库就绪降级。
set -eu

if [ -z "${FORGEAGENT_DRILL_EMAIL:-}" ] || [ -z "${FORGEAGENT_DRILL_PASSWORD:-}" ]; then
  echo "FORGEAGENT_DRILL_EMAIL and FORGEAGENT_DRILL_PASSWORD are required" >&2
  exit 2
fi
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
report_dir=${1:-"$repo_root/.forgeagent-data/recovery"}
mkdir -p "$report_dir"
work_dir=$(mktemp -d "$report_dir/.failure.XXXXXX")
worker_stopped=0
postgres_paused=0
cleanup() {
  cd "$repo_root"
  if [ "$postgres_paused" -eq 1 ]; then docker compose unpause postgres >/dev/null 2>&1 || true; fi
  if [ "$worker_stopped" -eq 1 ]; then docker compose --profile app start worker >/dev/null 2>&1 || true; fi
  rm -rf "$work_dir"
}
trap cleanup EXIT INT TERM

cd "$repo_root"
export FORGEAGENT_DRILL_LOGIN_FILE="$work_dir/login.json"
python3 - <<'PY'
import json
import os
from pathlib import Path

Path(os.environ["FORGEAGENT_DRILL_LOGIN_FILE"]).write_text(json.dumps({
    "email": os.environ["FORGEAGENT_DRILL_EMAIL"],
    "password": os.environ["FORGEAGENT_DRILL_PASSWORD"],
}))
PY
chmod 600 "$work_dir/login.json"
curl --fail --silent --show-error -c "$work_dir/cookies" \
  -H "Content-Type: application/json" --data-binary "@$work_dir/login.json" \
  http://127.0.0.1:18000/auth/login > "$work_dir/identity.json"
csrf=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["csrf_token"])' \
  "$work_dir/identity.json")

docker compose stop worker >/dev/null
worker_stopped=1
printf '%s' '{"prompt":"M9 recovery drill","model":"demo"}' > "$work_dir/run-request.json"
curl --fail --silent --show-error -b "$work_dir/cookies" \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" \
  --data-binary "@$work_dir/run-request.json" http://127.0.0.1:18000/runs \
  > "$work_dir/run.json"
run_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$work_dir/run.json")

# 重启 Redis 丢弃尚未落盘的临时消息；Run 本身仍在 PostgreSQL。
docker compose restart redis >/dev/null
docker compose --profile app start worker >/dev/null
worker_stopped=0

status=queued
attempt=0
while [ "$attempt" -lt 30 ]; do
  status=$(curl --fail --silent --show-error -b "$work_dir/cookies" \
    "http://127.0.0.1:18000/runs/$run_id" | \
    python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  case "$status" in completed|failed|cancelled) break ;; esac
  attempt=$((attempt + 1))
  sleep 2
done
if [ "$status" != "completed" ]; then
  echo "queued Run was not recovered: $status" >&2
  exit 1
fi

docker compose pause postgres >/dev/null
postgres_paused=1
ready_during_outage=$(curl --silent --output /dev/null --write-out '%{http_code}' \
  http://127.0.0.1:18000/ready || true)
docker compose unpause postgres >/dev/null
postgres_paused=0
ready_after_recovery=000
attempt=0
while [ "$attempt" -lt 20 ]; do
  ready_after_recovery=$(curl --silent --output /dev/null --write-out '%{http_code}' \
    http://127.0.0.1:18000/ready || true)
  [ "$ready_after_recovery" = "200" ] && break
  attempt=$((attempt + 1))
  sleep 1
done
if [ "$ready_during_outage" != "503" ] || [ "$ready_after_recovery" != "200" ]; then
  echo "database readiness transition failed: $ready_during_outage -> $ready_after_recovery" >&2
  exit 1
fi

report="$report_dir/recovery-$(date -u +%Y%m%dT%H%M%SZ).json"
export FORGEAGENT_RECOVERY_REPORT="$report"
export FORGEAGENT_RECOVERY_RUN_ID="$run_id"
export FORGEAGENT_RECOVERY_OUTAGE="$ready_during_outage"
export FORGEAGENT_RECOVERY_READY="$ready_after_recovery"
python3 - <<'PY'
import json
import os
from pathlib import Path

report = {
    "status": "passed",
    "run_id": os.environ["FORGEAGENT_RECOVERY_RUN_ID"],
    "queue_recovery": "completed-after-worker-stop-and-redis-restart",
    "ready_during_database_outage": int(os.environ["FORGEAGENT_RECOVERY_OUTAGE"]),
    "ready_after_database_recovery": int(os.environ["FORGEAGENT_RECOVERY_READY"]),
}
Path(os.environ["FORGEAGENT_RECOVERY_REPORT"]).write_text(json.dumps(report, indent=2) + "\n")
PY
printf '%s\n' "$report"
