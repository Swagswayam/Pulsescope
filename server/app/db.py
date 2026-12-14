import atexit
from functools import lru_cache
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from redis import Redis

from . import config


@lru_cache
def pool() -> ConnectionPool:
    p = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=10,
                       kwargs={"row_factory": dict_row}, open=True)
    atexit.register(p.close)
    return p


@lru_cache
def redis() -> Redis:
    return Redis.from_url(config.REDIS_URL, decode_responses=True)


def migrate() -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with pool().connection() as conn:
        # Several processes start together; the lock lets one of them migrate at a time.
        conn.execute("SELECT pg_advisory_xact_lock(727001)")
        conn.execute(sql)
