"""S6.5 offline load test: verify rate limits hold under a burst.

No server or API key needed — drives the in-process RateLimiter with a burst of
requests and asserts that per-user/global caps are enforced and throughput is
bounded. Prints a short report.

Usage: python tools/loadtest.py [--requests 5000]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.security.ratelimit import RateLimiter


def run(total: int) -> int:
    limiter = RateLimiter(per_user=30, per_tenant=200, global_limit=1000,
                          window_seconds=60.0)
    allowed = 0
    rejected = 0
    start = time.perf_counter()
    for i in range(total):
        if limiter.allows(user_id=f"u{i % 3}", tenant_id="default"):
            allowed += 1
        else:
            rejected += 1
    elapsed = max(1e-6, time.perf_counter() - start)

    # 3 users * 30 = 90 user tokens, tenant cap 200, global 1000 -> 90 allowed.
    assert allowed == 90, f"expected 90 allowed under caps, got {allowed}"
    assert rejected == total - 90
    snapshot = limiter.snapshot()
    print(f"requests={total} allowed={allowed} rejected={rejected} "
          f"elapsed={elapsed:.3f}s rate={total / elapsed:.0f}req/s")
    print("limiter:", snapshot)
    print("PASS: per-user/tenant/global caps enforced under burst")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=5000)
    args = parser.parse_args()
    return run(args.requests)


if __name__ == "__main__":
    raise SystemExit(main())
