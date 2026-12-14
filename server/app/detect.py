"""Pure detection rules over a time-ordered window of samples, so they can be tested and scored."""
from statistics import median

Window = list[dict]


def _slope(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Least-squares slope per minute and r squared."""
    n = len(points)
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    syy = sum((y - my) ** 2 for _, y in points)
    sxy = sum((x - mx) * (y - my) for x, y in points)
    if not sxx or not syy:
        return 0.0, 0.0
    return 60 * sxy / sxx, sxy * sxy / (sxx * syy)


def _last(window: Window, seconds: float) -> Window:
    return [s for s in window if s["t"] >= window[-1]["t"] - seconds]


def _covers(window: Window, seconds: float) -> bool:
    return len(window) >= 6 and window[-1]["t"] - window[0]["t"] >= seconds * 0.9


def cpu_saturation(w: Window) -> str | None:
    recent = _last(w, 120)
    if _covers(recent, 120) and sum(s["cpu_pct"] >= 90 for s in recent) >= 0.9 * len(recent):
        return f"CPU at or above 90% for two minutes (median {median(s['cpu_pct'] for s in recent):.0f}%)"
    return None


def cpu_anomaly(w: Window) -> str | None:
    """Robust z-score: the last two minutes against this device's own earlier behaviour."""
    recent = _last(w, 120)
    base = [s["cpu_pct"] for s in w if s["t"] < w[-1]["t"] - 120]
    if len(base) < 30 or not _covers(recent, 120):
        return None
    centre = median(base)
    spread = max(1.4826 * median(abs(x - centre) for x in base), 3.0)
    now = median(s["cpu_pct"] for s in recent)
    if now - centre >= 30 and (now - centre) / spread >= 6 and now < 90:
        return f"CPU rose from a typical {centre:.0f}% to {now:.0f}%"
    return None


def memory_leak(w: Window) -> str | None:
    recent = _last(w, 600)
    if not _covers(recent, 600):
        return None
    slope, r2 = _slope([(s["t"], s["mem_pct"]) for s in recent])
    rise = recent[-1]["mem_pct"] - recent[0]["mem_pct"]
    if slope >= 0.5 and r2 >= 0.85 and rise >= 6:
        return f"Memory rose steadily by {rise:.0f} points ({slope:.1f} per minute)"
    return None


def disk_full(w: Window) -> str | None:
    if w[-1]["disk_pct"] >= 92:
        return f"Disk is {w[-1]['disk_pct']:.0f}% full"
    return None


def battery_drain(w: Window) -> str | None:
    recent = [s for s in _last(w, 600) if s["battery_pct"] is not None and s["on_ac"] is False]
    if not _covers(recent, 600):
        return None
    slope, _ = _slope([(s["t"], s["battery_pct"]) for s in recent])
    if slope <= -0.5:
        return f"Battery draining at {-slope:.1f} points per minute"
    return None


DETECTORS = {f.__name__: f for f in (cpu_saturation, cpu_anomaly, memory_leak, disk_full, battery_drain)}


def detect(window: Window) -> dict[str, str]:
    return {name: detail for name, f in DETECTORS.items() if (detail := f(window))}
