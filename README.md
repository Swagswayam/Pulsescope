# PulseScope

Performance monitoring and diagnosis for a fleet of computers: a C++ agent reports metrics, a
queue-backed service stores them and detects problems, and an AI investigator explains each incident.

```
C++ collector --HTTPS--> FastAPI --> Redis Stream --> workers --> Postgres/TimescaleDB
  (disk spool)             |                            |                 ^
                       dashboard             detectors, incidents         |
                                                        v                 |
                                       Redis Stream --> investigator (LLM tools or rules)
```

## Run it

```bash
cp deploy/.env.example deploy/.env      # fill in the passwords and keys
docker compose -f deploy/docker-compose.yml up -d --build
```

Open https://localhost (or your DOMAIN) and enter the viewer key. To create demo data:

```bash
pip install httpx
python tools/simulate.py --server https://your-domain --admin-key $ADMIN_KEY --fault memory_leak
```

## Monitor a real machine

```bash
curl -X POST https://your-domain/v1/devices -H "X-API-Key: $ADMIN_KEY" \
     -H "Content-Type: application/json" -d '{"name":"my-laptop"}'     # returns a device token
cmake -S collector -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --config Release
PS_SERVER=https://your-domain PS_TOKEN=... ./build/collector          # build\Release\collector.exe on Windows
```

The collector sends process names. Keep `PUBLIC_READ=0` once a real machine reports.

## Test and measure

```bash
cd server && pip install -r requirements-dev.txt && pytest -q   # needs Postgres and Redis; wipes them
python tools/evaluate.py                                        # detector precision and recall
python tools/loadtest.py --admin-key $ADMIN_KEY --devices 50
```

See [docs/DESIGN.md](docs/DESIGN.md) for decisions, trade-offs and limits.
