import os


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://pulse:pulse@localhost:5432/pulse")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
ADMIN_KEY = os.getenv("ADMIN_KEY", "")          # enrol devices, start investigations
VIEWER_KEY = os.getenv("VIEWER_KEY", "")        # read the dashboard
PUBLIC_READ = os.getenv("PUBLIC_READ", "0") == "1"  # only for a demo with simulated devices
MAX_BACKLOG = _int("MAX_BACKLOG", 10_000)       # queued batches before the API answers 429
MAX_BODY_BYTES = _int("MAX_BODY_BYTES", 512_000)
RETENTION_DAYS = _int("RETENTION_DAYS", 7)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
DAILY_LLM_LIMIT = _int("DAILY_LLM_LIMIT", 50)   # investigations per day that may call the model

INGEST_STREAM = "ps:ingest"
INVESTIGATE_STREAM = "ps:investigate"
DEAD_STREAM = "ps:dead"
