"""End to end against real Postgres and Redis: API, queue, worker, detection, report."""
import os
import random
import time

import pytest

os.environ.setdefault("ADMIN_KEY", "test-admin")
os.environ.setdefault("VIEWER_KEY", "test-viewer")

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, investigator, worker  # noqa: E402
from app.api import app  # noqa: E402
from app.queue import Consumer  # noqa: E402
from simulate import sample  # noqa: E402

ADMIN = {"x-api-key": config.ADMIN_KEY}


@pytest.fixture
def client():
    with TestClient(app) as c:
        db.redis().flushdb()  # use a throwaway Redis and database for tests
        with db.pool().connection() as conn:
            conn.execute("TRUNCATE devices RESTART IDENTITY CASCADE")
        yield c


def enrol(client):
    r = client.post("/v1/devices", json={"name": "t"}, headers=ADMIN)
    return r.json()["id"], {"authorization": "Bearer " + r.json()["token"]}


def leak_batch():
    rng, start = random.Random(0), time.time() - 800
    return {"batch_id": "b1", "samples": [
        {"ts_ms": int((start + t) * 1000), **sample("memory_leak", t, 100, rng)} for t in range(0, 795, 8)]}


def count(sql):
    with db.pool().connection() as conn:
        return conn.execute(sql).fetchone()["count"]


def test_auth_and_validation(client):
    assert client.post("/v1/metrics", json=leak_batch()).status_code == 401
    assert client.get("/v1/devices").status_code == 401
    _, auth = enrol(client)
    assert client.post("/v1/metrics", json={"batch_id": "x", "samples": []}, headers=auth).status_code == 422


def test_batch_becomes_one_incident_with_a_report_and_replay_is_harmless(client):
    device_id, auth = enrol(client)
    writers = Consumer(db.redis(), config.INGEST_STREAM, "writers", worker.store)
    investigators = Consumer(db.redis(), config.INVESTIGATE_STREAM, "investigators", investigator.handle)
    batch = leak_batch()
    for _ in range(2):  # the second delivery stands in for a retry after a lost response
        assert client.post("/v1/metrics", json=batch, headers=auth).status_code == 202
        writers.poll(block_ms=100)
    investigators.poll(block_ms=100)
    assert count("SELECT count(*) FROM samples") == 100
    assert count("SELECT count(*) FROM incidents WHERE kind = 'memory_leak'") == 1
    report = client.get(f"/v1/incidents?device_id={device_id}", headers=ADMIN).json()[0]["report"]
    assert "syncagent" in report["cause"]
    assert db.redis().xlen(config.INGEST_STREAM) == 0


def test_full_backlog_gets_429(client, monkeypatch):
    _, auth = enrol(client)
    monkeypatch.setattr(config, "MAX_BACKLOG", 1)
    assert client.post("/v1/metrics", json=leak_batch(), headers=auth).status_code == 202
    r = client.post("/v1/metrics", json=leak_batch(), headers=auth)
    assert r.status_code == 429 and r.headers["retry-after"] == "10"


def test_poison_message_ends_in_the_dead_letter_stream(client):
    r = db.redis()

    def explode(fields):
        raise RuntimeError("boom")

    consumer = Consumer(r, config.INGEST_STREAM, "writers", explode, max_deliveries=3, idle_ms=0)
    r.xadd(config.INGEST_STREAM, {"device_id": 1, "batch": "{}"})
    for _ in range(4):
        consumer.poll(block_ms=50)
    assert r.xlen(config.DEAD_STREAM) == 1 and r.xlen(config.INGEST_STREAM) == 0


def test_rollup_and_long_range_query(client):
    device_id, auth = enrol(client)
    client.post("/v1/metrics", json=leak_batch(), headers=auth)
    Consumer(db.redis(), config.INGEST_STREAM, "writers", worker.store).poll(block_ms=100)
    worker.maintain()
    assert client.get(f"/v1/devices/{device_id}/metrics?minutes=1440", headers=ADMIN).json()
