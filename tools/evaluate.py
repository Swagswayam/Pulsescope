"""Scores the detectors on labelled synthetic runs: python tools/evaluate.py [--seeds 50]"""
import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.detect import detect  # noqa: E402
from simulate import FAULTS, sample  # noqa: E402

EXPECTED = {"cpu_hog": "cpu_saturation", "cpu_step": "cpu_anomaly", "memory_leak": "memory_leak",
            "disk_full": "disk_full", "battery_drain": "battery_drain"}


def fired(fault: str, seed: int) -> set[str]:
    """Replays a 25-minute run through the detectors the way the worker does."""
    rng = random.Random(seed)
    series = [{"t": float(t), **sample(fault, t, 720, rng)} for t in range(0, 1501, 5)]
    found: set[str] = set()
    for end in range(12, len(series), 6):
        window = [s for s in series[:end] if s["t"] >= series[end - 1]["t"] - 900]
        found |= set(detect(window))
    return found


def fixed_threshold(fault: str, seed: int) -> bool:
    """Baseline to beat: alert whenever any single reading crosses a line."""
    rng = random.Random(seed)
    return any(s["cpu_pct"] >= 90 or s["mem_pct"] >= 85 or s["disk_pct"] >= 92
               for s in (sample(fault, t, 720, rng) for t in range(0, 1501, 5)))


def score(seeds: int) -> dict:
    tp = fp = fn = base_tp = base_fp = base_fn = 0
    for fault in FAULTS:
        want = EXPECTED.get(fault)
        for seed in range(seeds):
            got = fired(fault, seed)
            tp += want in got
            fn += bool(want) and want not in got
            fp += len(got - {want})
            base = fixed_threshold(fault, seed)
            base_tp += bool(want) and base
            base_fn += bool(want) and not base
            base_fp += (not want) and base
    ratio = lambda a, b: round(a / (a + b), 3) if a + b else 0.0
    return {"runs": seeds * len(FAULTS), "precision": ratio(tp, fp), "recall": ratio(tp, fn),
            "baseline_precision": ratio(base_tp, base_fp), "baseline_recall": ratio(base_tp, base_fn)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=50)
    for name, value in score(parser.parse_args().seeds).items():
        print(f"{name:20} {value}")
