"""
Kiosk service: staff-facing scan endpoint + vendor-facing webhook.

Flow:
  POST /scan/{attendee_id}   -- staff scans a QR code
      -> publishes a print job onto the vendor's queue (Redis list)
      -> returns immediately with PENDING (no waiting on the printer)

  POST /webhook               -- called by the vendor (mock or real)
      -> atomically applies the confirmation, ignoring stale/duplicate ones

  GET /status/{attendee_id}   -- UI polls this to move PENDING -> CHECKED_IN
"""

from __future__ import annotations
import json
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
import redis.asyncio as redis

from app.store_redis import RedisStore
from app.store_base import ScanOutcome, ConfirmOutcome

REDIS_URL = "redis://localhost:6379/0"
PRINT_QUEUE_KEY = "print_queue"

app = FastAPI(title="Solstice Check-In Kiosk")
store = RedisStore(REDIS_URL)
_queue_redis = redis.from_url(REDIS_URL, decode_responses=True)

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def index():
    return FileResponse("static/index.html")


@app.post("/scan/{attendee_id}")
async def scan(attendee_id: str):
    result = await store.scan(attendee_id)

    if result.outcome == ScanOutcome.PRINT_JOB_CREATED:
        # publish onto the vendor's queue instead of calling a sync print API
        await _queue_redis.rpush(
            PRINT_QUEUE_KEY,
            json.dumps({"job_id": result.job_id, "attendee_id": attendee_id}),
        )

    return {
        "attendee_id": attendee_id,
        "outcome": result.outcome.value,
        "status": result.status.value,
        "job_id": result.job_id,
    }


class WebhookPayload(BaseModel):
    job_id: str
    success: bool


@app.post("/webhook")
async def webhook(payload: WebhookPayload):
    result = await store.confirm(payload.job_id, payload.success)

    if result.outcome == ConfirmOutcome.APPLIED:
        return {"received": True, "applied": True, "attendee_id": result.attendee_id, "status": result.status.value}

    # duplicate or stale: acknowledge receipt (so the vendor doesn't retry
    # forever) but report that nothing changed
    return {"received": True, "applied": False, "reason": result.outcome.value}


@app.get("/status/{attendee_id}")
async def status(attendee_id: str):
    current = await store.get_status(attendee_id)
    return {"attendee_id": attendee_id, "status": current.value}
