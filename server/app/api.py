import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import config, db


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.migrate()
    yield


app = FastAPI(title="PulseScope", lifespan=lifespan)


class Process(BaseModel):
    pid: int
    name: str = Field(max_length=100)
    cpu_pct: float = Field(ge=0, le=100)
    mem_mb: float = Field(ge=0)


class Sample(BaseModel):
    ts_ms: int = Field(gt=0, lt=4_102_444_800_000)
    cpu_pct: float = Field(ge=0, le=100)
    mem_pct: float = Field(ge=0, le=100)
    disk_pct: float = Field(ge=0, le=100)
    battery_pct: float | None = Field(default=None, ge=0, le=100)
    on_ac: bool | None = None
    processes: list[Process] = Field(default_factory=list, max_length=10)


class Batch(BaseModel):
    batch_id: str = Field(max_length=64)
    samples: list[Sample] = Field(min_length=1, max_length=100)


class NewDevice(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _matches(given: str, expected: str) -> bool:
    return bool(expected) and secrets.compare_digest(given.encode(), expected.encode())


def admin(x_api_key: str = Header(default="")) -> None:
    if not _matches(x_api_key, config.ADMIN_KEY):
        raise HTTPException(401, "admin key required")


def viewer(x_api_key: str = Header(default="")) -> None:
    if config.PUBLIC_READ:
        return
    if not (_matches(x_api_key, config.VIEWER_KEY) or _matches(x_api_key, config.ADMIN_KEY)):
        raise HTTPException(401, "viewer key required")


def device(authorization: str = Header(default="")) -> int:
    token = authorization.removeprefix("Bearer ")
    with db.pool().connection() as conn:
        row = conn.execute("SELECT id FROM devices WHERE token_hash = %s", (token_hash(token),)).fetchone()
    if not row:
        raise HTTPException(401, "unknown device token")
    return row["id"]


@app.middleware("http")
async def limit_body(request: Request, call_next):
    if request.method == "POST":
        length = request.headers.get("content-length")
        if length is None:
            return JSONResponse({"detail": "content-length required"}, status_code=411)
        if int(length) > config.MAX_BODY_BYTES:
            return JSONResponse({"detail": "body too large"}, status_code=413)
    return await call_next(request)


@app.post("/v1/devices", status_code=201, dependencies=[Depends(admin)])
def enrol(new: NewDevice):
    token = secrets.token_urlsafe(32)
    with db.pool().connection() as conn:
        row = conn.execute("INSERT INTO devices (name, token_hash) VALUES (%s, %s) RETURNING id",
                           (new.name, token_hash(token))).fetchone()
    return {"id": row["id"], "token": token}  # the token is shown once and never stored


@app.post("/v1/metrics", status_code=202)
def ingest(batch: Batch, device_id: int = Depends(device)):
    r = db.redis()
    if r.xlen(config.INGEST_STREAM) >= config.MAX_BACKLOG:
        raise HTTPException(429, "ingestion backlog is full", headers={"Retry-After": "10"})
    r.xadd(config.INGEST_STREAM, {"device_id": device_id, "batch": batch.model_dump_json()})
    return {"accepted": len(batch.samples)}


@app.get("/v1/devices", dependencies=[Depends(viewer)])
def devices():
    with db.pool().connection() as conn:
        return conn.execute(
            """SELECT d.id, d.name, d.last_seen,
                      count(i.id) FILTER (WHERE i.resolved_at IS NULL) AS open_incidents
               FROM devices d LEFT JOIN incidents i ON i.device_id = d.id
               GROUP BY d.id ORDER BY d.id""").fetchall()


@app.get("/v1/devices/{device_id}/metrics", dependencies=[Depends(viewer)])
def metrics(device_id: int, minutes: int = 60):
    minutes = max(1, min(minutes, 60 * 24 * 90))
    # Long ranges read the rollup table; short ones read raw samples.
    table = "samples" if minutes <= 360 else "samples_1m"
    bucket = max(5, minutes * 60 // 300)  # about 300 points per chart
    with db.pool().connection() as conn:
        return conn.execute(
            f"""SELECT date_bin(make_interval(secs => %s), ts, TIMESTAMPTZ '2000-01-01') AS ts,
                       avg(cpu_pct) AS cpu_pct, avg(mem_pct) AS mem_pct,
                       avg(disk_pct) AS disk_pct, avg(battery_pct) AS battery_pct
                FROM {table}
                WHERE device_id = %s AND ts > now() - make_interval(mins => %s)
                GROUP BY 1 ORDER BY 1""",
            (bucket, device_id, minutes)).fetchall()


@app.get("/v1/incidents", dependencies=[Depends(viewer)])
def incidents(device_id: int | None = None):
    with db.pool().connection() as conn:
        return conn.execute(
            """SELECT id, device_id, kind, detail, opened_at, resolved_at, report FROM incidents
               WHERE %s::bigint IS NULL OR device_id = %s::bigint
               ORDER BY opened_at DESC LIMIT 50""", (device_id, device_id)).fetchall()


@app.post("/v1/incidents/{incident_id}/investigate", status_code=202, dependencies=[Depends(admin)])
def investigate(incident_id: int, request: Request):
    with db.pool().connection() as conn:
        if not conn.execute("SELECT 1 FROM incidents WHERE id = %s", (incident_id,)).fetchone():
            raise HTTPException(404, "no such incident")
    db.redis().xadd(config.INVESTIGATE_STREAM, {"incident_id": incident_id})
    return {"queued": incident_id}


@app.get("/healthz")
def healthz(response: Response):
    try:
        with db.pool().connection(timeout=2) as conn:
            conn.execute("SELECT 1")
        db.redis().ping()
    except Exception:
        response.status_code = 503
        return {"ok": False}
    return {"ok": True}


@app.get("/metrics", response_class=PlainTextResponse, dependencies=[Depends(viewer)])
def prometheus():
    r = db.redis()
    return (f"pulsescope_ingest_backlog {r.xlen(config.INGEST_STREAM)}\n"
            f"pulsescope_dead_letters {r.xlen(config.DEAD_STREAM)}\n"
            f"pulsescope_investigation_backlog {r.xlen(config.INVESTIGATE_STREAM)}\n")


@app.get("/")
def dashboard():
    return FileResponse(Path(__file__).parent.parent / "static" / "index.html")
