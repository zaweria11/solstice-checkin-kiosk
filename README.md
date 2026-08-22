# Solstice event check-in kiosk (async, webhook-based)

Rebuilt around the vendor's new async model: scans publish a print job onto
a queue and return immediately; the vendor confirms later via webhook.

## Project layout
```
checkin-kiosk/
  app/
    store_base.py      shared types + interface (Status, Outcome enums)
    store_memory.py     in-memory store, used only for offline logic tests
    store_redis.py      REAL production store, Redis + Lua scripts (atomic)
    main.py              FastAPI app: /scan, /webhook, /status
    vendor_mock.py       stand-in for the vendor: consumes queue, posts webhook
  static/
    index.html            kiosk UI (scan box, pending/checked-in states)
  test_logic_offline.py  proves the state machine logic, NO Redis needed
  test_integration.py     proves the real stack end-to-end, Redis needed
  requirements.txt
```

## 1. Install prerequisites

You need Python 3.10+ and Redis installed locally.

**macOS:**
```bash
brew install redis
```
**Ubuntu/Debian:**
```bash
sudo apt-get update && sudo apt-get install -y redis-server
```
**Windows:** easiest path is WSL2 + the Ubuntu instructions above, or run
Redis via Docker: `docker run -p 6379:6379 redis`

## 2. Set up the Python environment

```bash
cd checkin-kiosk
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## 3. Verify the core logic first (fast, no Redis needed)

This is the most important check — it proves the duplicate-scan and
out-of-order-webhook handling is correct before anything else runs:

```bash
python3 test_logic_offline.py
```
You should see 21 `[PASS]` lines and `All scenarios passed.` at the end.
If anything fails here, fix it before moving on — the Redis version
mirrors this exact logic, so a bug here is a bug there too.

## 4. Run the full stack (3 terminals)

**Terminal 1 — Redis:**
```bash
redis-server
```
Leave it running. Confirm it's up: `redis-cli ping` should print `PONG`.

**Terminal 2 — the app:**
```bash
cd checkin-kiosk
source venv/bin/activate
uvicorn app.main:app --reload
```
Should print `Uvicorn running on http://127.0.0.1:8000`.

**Terminal 3 — the mock vendor:**
```bash
cd checkin-kiosk
source venv/bin/activate
python3 -m app.vendor_mock
```
Should print `[vendor] mock vendor worker started, watching print_queue...`

## 5. Try it

Open **http://localhost:8000** in a browser. Type an attendee ID (e.g.
`alice`), click "Scan badge". You'll see "Printing badge…" for a few
seconds (the mock vendor is simulating random print delay), then it
flips to "Checked in". Scan the same ID again while pending — you'll
get "Already printing…", not a second print job.

## 6. Run the integration test (with terminals 1-3 still running)

In a 4th terminal:
```bash
cd checkin-kiosk
source venv/bin/activate
python3 test_integration.py
```
This drives the real HTTP endpoints for 3+ attendees including a
duplicate-scan case, exactly like the assignment requires.

## Troubleshooting

- **`ConnectionRefusedError` / `redis.exceptions.ConnectionError`** — Redis
  isn't running. Go back to Terminal 1 and start `redis-server`.
- **`ModuleNotFoundError`** — you forgot to activate the venv or run `pip
  install -r requirements.txt` in it.
- **UI stuck on "Printing badge…" forever** — the mock vendor (Terminal 3)
  isn't running, so nothing is ever calling `/webhook`.
- **`Address already in use` on port 8000** — something else is already
  running there; stop it or run `uvicorn app.main:app --reload --port 8001`
  (and update `BASE`/`WEBHOOK_URL` in the mock vendor and test files to match).
