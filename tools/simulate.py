"""Fake devices for demos, fault injection and end-to-end checks.

  python tools/simulate.py --admin-key KEY --fault memory_leak
"""
import argparse
import random
import time
import uuid

import httpx

FAULTS = ("normal", "cpu_hog", "cpu_step", "memory_leak", "disk_full", "battery_drain", "cpu_spike")


def sample(fault: str, t: float, fault_at: float, rng: random.Random) -> dict:
    """One reading t seconds into a run. The fault starts at fault_at."""
    on = t >= fault_at
    since = max(0.0, t - fault_at)
    cpu = rng.gauss(20, 5)
    mem = rng.gauss(45, 0.6)
    disk, battery, on_ac = 60.0, 80.0, True
    procs = [{"pid": 100, "name": "browser.exe", "cpu_pct": rng.uniform(3, 9), "mem_mb": rng.gauss(900, 15)},
             {"pid": 200, "name": "editor.exe", "cpu_pct": rng.uniform(1, 4), "mem_mb": rng.gauss(400, 8)}]
    if on and fault == "cpu_hog":
        cpu = rng.gauss(97, 2)
        procs.append({"pid": 666, "name": "miner.exe", "cpu_pct": rng.gauss(75, 3), "mem_mb": 150})
    if on and fault == "cpu_step":
        cpu = rng.gauss(65, 4)
        procs.append({"pid": 667, "name": "indexer.exe", "cpu_pct": rng.gauss(45, 3), "mem_mb": 250})
    if fault == "cpu_spike" and 0 <= t - fault_at < 30:  # short and harmless: should not alert
        cpu = rng.gauss(96, 2)
    if on and fault == "memory_leak":
        mem += since / 60 * 1.5
        procs.append({"pid": 668, "name": "syncagent.exe", "cpu_pct": 2, "mem_mb": 300 + since / 60 * 240})
    if on and fault == "disk_full":
        disk = 95.0
    if fault == "battery_drain":
        on_ac, battery = not on, 80 - since / 60 * 1.2
    clamp = lambda v: round(min(100.0, max(0.0, v)), 2)
    for p in procs:
        p["cpu_pct"], p["mem_mb"] = clamp(p["cpu_pct"]), round(p["mem_mb"], 1)
    return {"cpu_pct": clamp(cpu), "mem_pct": clamp(mem), "disk_pct": disk, "battery_pct": clamp(battery),
            "on_ac": on_ac, "processes": procs}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--server", default="http://localhost:8000")
    p.add_argument("--admin-key", required=True)
    p.add_argument("--fault", choices=FAULTS, default="memory_leak")
    p.add_argument("--live", action="store_true", help="keep sending every 5 seconds afterwards")
    a = p.parse_args()

    rng = random.Random()
    with httpx.Client(base_url=a.server, timeout=10) as http:
        r = http.post("/v1/devices", json={"name": f"sim-{a.fault}"}, headers={"x-api-key": a.admin_key})
        r.raise_for_status()
        auth = {"authorization": f"Bearer {r.json()['token']}"}

        def send(samples: list[dict]) -> None:
            body = {"batch_id": str(uuid.uuid4()), "samples": samples}
            http.post("/v1/metrics", json=body, headers=auth).raise_for_status()

        # Backfill 25 minutes of history, with the fault starting at minute 12.
        start = time.time() - 1500
        history = [{"ts_ms": int((start + t) * 1000), **sample(a.fault, t, 720, rng)} for t in range(0, 1501, 5)]
        for i in range(0, len(history), 60):
            send(history[i:i + 60])
            time.sleep(0.2)
        print(f"sent 25 minutes of '{a.fault}' data")
        while a.live:
            time.sleep(5)
            send([{"ts_ms": int(time.time() * 1000), **sample(a.fault, time.time() - start, 720, rng)}])


if __name__ == "__main__":
    main()
