#!/usr/bin/env python3
"""离线检查部署模板的关键安全边界；不会连接或修改目标环境。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def check(root: Path) -> dict[str, object]:
    compose = (root / "infra/deploy/compose.production.yml").read_text()
    nginx = (root / "infra/deploy/nginx-tls.conf.template").read_text()
    checks = {
        "api_has_no_host_port": "api:\n    ports: !reset []" in compose,
        "data_services_have_no_host_ports": compose.count("ports: !reset []") == 3,
        "web_ports_replace_local_mapping": "ports: !override" in compose,
        "database_uses_secret_file": "DATABASE_URL_FILE: /run/secrets/database_url"
        in compose,
        "explicit_trusted_host": "TRUSTED_HOSTS:" in compose
        and "PUBLIC_HOST" in compose,
        "https_required": 'REQUIRE_HTTPS: "true"' in compose,
        "tls12_or_newer": "ssl_protocols TLSv1.2 TLSv1.3" in nginx,
        "hsts_enabled": "Strict-Transport-Security" in nginx,
        "proxy_scheme_fixed": "X-Forwarded-Proto https" in nginx,
        "private_key_is_secret": "/run/secrets/tls_private_key" in nginx,
    }
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = check(args.root.resolve())
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
