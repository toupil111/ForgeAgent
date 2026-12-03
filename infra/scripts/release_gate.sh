#!/bin/sh
# 发布前只读门禁：配置、模板、健康、就绪与已有演练证据必须同时通过。
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
evidence_dir=${1:-"$repo_root/.forgeagent-data/release-evidence"}
mkdir -p "$evidence_dir"
cd "$repo_root"

python3 infra/scripts/check_deployment.py --output "$evidence_dir/deployment-check.json"
docker compose --profile app config --quiet
git diff --check
curl --fail --silent --show-error http://127.0.0.1:18000/health >/dev/null
curl --fail --silent --show-error http://127.0.0.1:18000/ready >/dev/null

python3 - "$evidence_dir" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
required = {
    "deployment": root / "deployment-check.json",
    "restore": root / "restore.json",
    "capacity": root / "capacity.json",
    "recovery": root / "recovery.json",
}
failures = []
for name, path in required.items():
    if not path.is_file():
        failures.append(f"missing {name} evidence: {path}")
        continue
    try:
        if json.loads(path.read_text()).get("status") != "passed":
            failures.append(f"{name} evidence did not pass")
    except (OSError, ValueError) as exc:
        failures.append(f"invalid {name} evidence: {type(exc).__name__}")
result = {"status": "failed" if failures else "passed", "failures": failures}
(root / "release-gate.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result, indent=2))
if failures:
    raise SystemExit(1)
PY
