#!/bin/sh
# 备份 PostgreSQL 与两类文件对象；不包含 .env、密钥或 Redis 临时队列。
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
output_dir=${1:-"$repo_root/.forgeagent-data/backups"}
mkdir -p "$output_dir"
work_dir=$(mktemp -d "$output_dir/.backup.XXXXXX")
cleanup() { rm -rf "$work_dir"; }
trap cleanup EXIT INT TERM

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
archive="$output_dir/forgeagent-backup-$timestamp.tar.gz"

cd "$repo_root"
docker compose exec -T postgres pg_dump -U forgeagent -d forgeagent --format=custom \
  > "$work_dir/postgres.dump"
mkdir -p "$work_dir/objects"
docker compose cp api:/var/lib/forgeagent/knowledge "$work_dir/objects/knowledge" >/dev/null
docker compose cp api:/var/lib/forgeagent/reports "$work_dir/objects/reports" >/dev/null
tar -C "$work_dir/objects" -czf "$work_dir/knowledge.tar.gz" knowledge
tar -C "$work_dir/objects" -czf "$work_dir/reports.tar.gz" reports
rm -rf "$work_dir/objects"

schema_revision=$(docker compose exec -T postgres psql -U forgeagent -d forgeagent -Atc \
  "SELECT version_num FROM alembic_version LIMIT 1")
git_commit=$(git rev-parse HEAD)
export FORGEAGENT_BACKUP_WORK_DIR="$work_dir"
export FORGEAGENT_BACKUP_TIMESTAMP="$timestamp"
export FORGEAGENT_BACKUP_SCHEMA="$schema_revision"
export FORGEAGENT_BACKUP_COMMIT="$git_commit"
python3 - <<'PY'
import hashlib
import json
import os
from pathlib import Path

root = Path(os.environ["FORGEAGENT_BACKUP_WORK_DIR"])
files = ["postgres.dump", "knowledge.tar.gz", "reports.tar.gz"]
manifest = {
    "format_version": 1,
    "created_at_utc": os.environ["FORGEAGENT_BACKUP_TIMESTAMP"],
    "schema_revision": os.environ["FORGEAGENT_BACKUP_SCHEMA"],
    "git_commit": os.environ["FORGEAGENT_BACKUP_COMMIT"],
    "files": {
        name: {
            "size_bytes": (root / name).stat().st_size,
            "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(),
        }
        for name in files
    },
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
PY

tar -C "$work_dir" -czf "$archive.tmp" manifest.json postgres.dump knowledge.tar.gz reports.tar.gz
mv "$archive.tmp" "$archive"
printf '%s\n' "$archive"
