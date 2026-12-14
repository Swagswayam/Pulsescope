"""Writes queued batches to Postgres, runs detection and maintains rollups."""
import json
import logging
import time
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from . import config, db, detect
from .queue import Consumer

log = logging.getLogger("worker")


def store(fields: dict) -> None:
    device_id = int(fields["device_id"])
    samples = json.loads(fields["batch"])["samples"]
    rows = [(device_id, datetime.fromtimestamp(s["ts_ms"] / 1000, timezone.utc), s["cpu_pct"], s["mem_pct"],
             s["disk_pct"], s["battery_pct"], s["on_ac"], Jsonb(s["processes"])) for s in samples]
    with db.pool().connection() as conn:  # one transaction per batch
        conn.cursor().executemany(
            """INSERT INTO samples (device_id, ts, cpu_pct, mem_pct, disk_pct, battery_pct, on_ac, processes)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (device_id, ts) DO NOTHING""", rows)
        conn.execute("UPDATE devices SET last_seen = now() WHERE id = %s", (device_id,))
        opened = evaluate(conn, device_id)
    # Queued after the commit so the investigator can see the rows. A crash in between loses only
    # the automatic investigation; it can still be requested from the dashboard.
    for incident_id in opened:
        db.redis().xadd(config.INVESTIGATE_STREAM, {"incident_id": incident_id})


def evaluate(conn, device_id: int) -> list[int]:
    """Open and resolve incidents from the device's last 15 minutes."""
    window = conn.execute(
        """SELECT extract(epoch FROM ts)::float8 AS t, cpu_pct, mem_pct, disk_pct, battery_pct, on_ac
           FROM samples WHERE device_id = %s
             AND ts > (SELECT max(ts) FROM samples WHERE device_id = %s) - interval '15 minutes'
           ORDER BY ts""", (device_id, device_id)).fetchall()
    if not window:
        return []
    found = detect.detect(window)
    newest = datetime.fromtimestamp(window[-1]["t"], timezone.utc)
    opened = []
    for kind, detail in found.items():
        row = conn.execute(
            """INSERT INTO incidents (device_id, kind, detail, opened_at) VALUES (%s,%s,%s,%s)
               ON CONFLICT (device_id, kind) WHERE resolved_at IS NULL DO NOTHING RETURNING id""",
            (device_id, kind, detail, newest)).fetchone()
        if row:
            opened.append(row["id"])
    conn.execute(
        """UPDATE incidents SET resolved_at = %s
           WHERE device_id = %s AND resolved_at IS NULL AND NOT (kind = ANY(%s))""",
        (newest, device_id, list(found)))
    return opened


def maintain() -> None:
    with db.pool().connection() as conn:
        # The one-day lookback also covers batches that arrive late from an offline device.
        conn.execute(
            """INSERT INTO samples_1m (device_id, ts, cpu_pct, mem_pct, disk_pct, battery_pct)
               SELECT device_id, date_trunc('minute', ts), avg(cpu_pct), avg(mem_pct), avg(disk_pct),
                      avg(battery_pct)
               FROM samples WHERE ts > now() - interval '1 day' GROUP BY 1, 2
               ON CONFLICT (device_id, ts) DO UPDATE SET cpu_pct = excluded.cpu_pct,
                 mem_pct = excluded.mem_pct, disk_pct = excluded.disk_pct, battery_pct = excluded.battery_pct""")
        conn.execute("DELETE FROM samples WHERE ts < now() - make_interval(days => %s)", (config.RETENTION_DAYS,))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    db.migrate()
    consumer = Consumer(db.redis(), config.INGEST_STREAM, "writers", store)
    next_maintenance = 0.0
    while True:
        try:
            consumer.poll()
            if time.monotonic() >= next_maintenance:
                maintain()
                next_maintenance = time.monotonic() + 60
        except Exception:
            log.exception("worker loop failed, retrying")
            time.sleep(2)


if __name__ == "__main__":
    main()
