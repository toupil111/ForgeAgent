#!/bin/sh
# 将备份恢复到一次性隔离数据库并验证；绝不覆盖主 forgeagent 数据库或对象卷。
set -eu

if [ "$#" -lt 1 ]; then
  echo "usage: $0 BACKUP_ARCHIVE [REPORT_DIR]" >&2
  exit 2
fi
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
archive=$1
report_dir=${2:-"$repo_root/.forgeagent-data/recovery"}
mkdir -p "$report_dir"
work_dir=$(mktemp -d "$report_dir/.restore.XXXXXX")
db_name="forgeagent_restore_$(date -u +%Y%m%d%H%M%S)_$$"
db_created=0
cleanup() {
  if [ "$db_created" -eq 1 ]; then
    cd "$repo_root"
    docker compose exec -T postgres dropdb -U forgeagent --if-exists "$db_name" >/dev/null 2>&1 || true
  fi
  rm -rf "$work_dir"
}
trap cleanup EXIT INT TERM

tar -C "$work_dir" -xzf "$archive"
export FORGEAGENT_RESTORE_WORK_DIR="$work_dir"
python3 - <<'PY'
import hashlib
import json
import os
from pathlib import Path

root = Path(os.environ["FORGEAGENT_RESTORE_WORK_DIR"])
manifest = json.loads((root / "manifest.json").read_text())
for name, expected in manifest["files"].items():
    path = root / name
    if not path.is_file():
        raise SystemExit(f"missing backup member: {name}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected["sha256"]:
        raise SystemExit(f"digest mismatch: {name}")
PY
tar -tzf "$work_dir/knowledge.tar.gz" >/dev/null
tar -tzf "$work_dir/reports.tar.gz" >/dev/null

cd "$repo_root"
docker compose exec -T postgres createdb -U forgeagent "$db_name"
db_created=1
docker compose exec -T postgres pg_restore -U forgeagent -d "$db_name" --no-owner --no-privileges \
  < "$work_dir/postgres.dump"
revision=$(docker compose exec -T postgres psql -U forgeagent -d "$db_name" -Atc \
  "SELECT version_num FROM alembic_version LIMIT 1")
table_count=$(docker compose exec -T postgres psql -U forgeagent -d "$db_name" -Atc \
  "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
run_count=$(docker compose exec -T postgres psql -U forgeagent -d "$db_name" -Atc \
  "SELECT count(*) FROM runs")
invalid_audit_count=$(docker compose exec -T postgres psql -U forgeagent -d "$db_name" -Atc \
  "WITH chain AS (
     SELECT tenant_id, event_hash, previous_hash,
            lag(event_hash) OVER (PARTITION BY tenant_id ORDER BY id) AS expected_previous,
            encode(digest(coalesce(previous_hash, '') || '|' || tenant_id || '|' || action ||
              '|' || coalesce(actor, '') || '|' || resource_type || '|' || resource_id ||
              '|' || details::text || '|' || created_at::text, 'sha256'), 'hex') AS expected_hash
     FROM governance_audit_events
   ) SELECT count(*) FROM chain
     WHERE event_hash <> expected_hash OR previous_hash IS DISTINCT FROM expected_previous")
manifest_revision=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["schema_revision"])' \
  "$work_dir/manifest.json")
if [ "$revision" != "$manifest_revision" ] || [ "$table_count" -lt 1 ] || \
   [ "$invalid_audit_count" -ne 0 ]; then
  echo "restored database validation failed" >&2
  exit 1
fi

report="$report_dir/restore-$db_name.json"
export FORGEAGENT_RESTORE_REPORT="$report"
export FORGEAGENT_RESTORE_DB="$db_name"
export FORGEAGENT_RESTORE_REVISION="$revision"
export FORGEAGENT_RESTORE_TABLES="$table_count"
export FORGEAGENT_RESTORE_RUNS="$run_count"
export FORGEAGENT_RESTORE_INVALID_AUDIT="$invalid_audit_count"
python3 - <<'PY'
import json
import os
from pathlib import Path

report = {
    "status": "passed",
    "isolated_database": os.environ["FORGEAGENT_RESTORE_DB"],
    "schema_revision": os.environ["FORGEAGENT_RESTORE_REVISION"],
    "public_table_count": int(os.environ["FORGEAGENT_RESTORE_TABLES"]),
    "run_count": int(os.environ["FORGEAGENT_RESTORE_RUNS"]),
    "governance_audit_chain_valid": int(os.environ["FORGEAGENT_RESTORE_INVALID_AUDIT"]) == 0,
    "object_archives": "digest-and-listing-verified-without-overwrite",
}
Path(os.environ["FORGEAGENT_RESTORE_REPORT"]).write_text(json.dumps(report, indent=2) + "\n")
PY
printf '%s\n' "$report"
