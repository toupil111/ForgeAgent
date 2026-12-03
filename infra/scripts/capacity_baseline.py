#!/usr/bin/env python3
"""对本地只读端点采集轻量延迟基线，不代表生产容量承诺。"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import statistics
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path


def percentile(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * ratio) - 1)
    return ordered[index]


def request_once(url: str, cookie: str | None) -> tuple[bool, float, int]:
    headers = {"Cookie": cookie} if cookie else {}
    request = urllib.request.Request(url, headers=headers)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
            response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
    except OSError:
        return False, (time.perf_counter() - started) * 1000, 0
    return 200 <= status < 400, (time.perf_counter() - started) * 1000, status


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:18000")
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--path", action="append", default=[])
    parser.add_argument("--cookie")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.requests < 1 or args.concurrency < 1:
        parser.error("requests and concurrency must be positive")
    paths = args.path or ["/health", "/ready"]
    urls = [
        args.base_url.rstrip("/") + paths[index % len(paths)]
        for index in range(args.requests)
    ]
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        samples = list(pool.map(lambda url: request_once(url, args.cookie), urls))
    elapsed = time.perf_counter() - started
    latencies = [sample[1] for sample in samples]
    successes = sum(sample[0] for sample in samples)
    result = {
        "status": "passed" if successes == len(samples) else "failed",
        "scope": "local-read-only-baseline-not-a-production-capacity-claim",
        "recorded_at": datetime.now(UTC).isoformat(),
        "base_url": args.base_url,
        "paths": paths,
        "requests": len(samples),
        "concurrency": args.concurrency,
        "successes": successes,
        "error_rate": round((len(samples) - successes) / len(samples), 6),
        "throughput_rps": round(len(samples) / elapsed, 3),
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 3),
            "p50": round(percentile(latencies, 0.50), 3),
            "p95": round(percentile(latencies, 0.95), 3),
            "p99": round(percentile(latencies, 0.99), 3),
        },
        "statuses": {
            str(code): sum(1 for item in samples if item[2] == code)
            for code in sorted({item[2] for item in samples})
        },
    }
    output = (
        args.output
        or Path(".forgeagent-data/benchmarks") / f"baseline-{int(time.time())}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
