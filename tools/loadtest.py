"""Measures ingestion: python tools/loadtest.py --admin-key KEY --devices 50 --seconds 30"""
import argparse
import asyncio
import random
import time
import uuid

import httpx

from simulate import sample


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--server", default="http://localhost:8000")
    p.add_argument("--admin-key", required=True)
    p.add_argument("--devices", type=int, default=50)
    p.add_argument("--seconds", type=int, default=30)
    a = p.parse_args()
    rng = random.Random(1)
    latencies: list[float] = []
    codes: dict[int, int] = {}

    async with httpx.AsyncClient(base_url=a.server, timeout=30,
                                 limits=httpx.Limits(max_connections=a.devices)) as http:
        async def device(n: int, deadline: float) -> None:
            r = await http.post("/v1/devices", json={"name": f"load-{n}"}, headers={"x-api-key": a.admin_key})
            r.raise_for_status()
            auth = {"authorization": f"Bearer {r.json()['token']}"}
            ts = int(time.time() * 1000) - 3_600_000
            while time.monotonic() < deadline:
                samples = [{"ts_ms": ts + i * 5000, **sample("normal", i, 10**9, rng)} for i in range(6)]
                ts += 30_000
                started = time.perf_counter()
                r = await http.post("/v1/metrics", headers=auth,
                                    json={"batch_id": str(uuid.uuid4()), "samples": samples})
                latencies.append((time.perf_counter() - started) * 1000)
                codes[r.status_code] = codes.get(r.status_code, 0) + 1
                if r.status_code == 429:
                    await asyncio.sleep(1)

        started = time.monotonic()
        await asyncio.gather(*(device(n, started + a.seconds) for n in range(a.devices)))
        elapsed = time.monotonic() - started

    latencies.sort()
    pct = lambda q: latencies[int(q * (len(latencies) - 1))]
    print(f"requests {len(latencies)}  ({len(latencies) / elapsed:.0f}/s)  status codes {codes}")
    print(f"accepted samples/s {codes.get(202, 0) * 6 / elapsed:.0f}")
    print(f"latency ms  p50 {pct(.5):.0f}  p95 {pct(.95):.0f}  p99 {pct(.99):.0f}")


if __name__ == "__main__":
    asyncio.run(main())
