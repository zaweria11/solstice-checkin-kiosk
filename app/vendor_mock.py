"""
Stand-in for Solstice's badge-printer vendor.

In reality this is the vendor's infrastructure: we publish a message
onto THEIR queue, and at some later, unpredictable time THEY call OUR
webhook. Since we don't have real vendor access, this module plays
that role for local dev/testing:

  1. Listens on a Redis list "print_queue" (our app pushes job
     requests here instead of calling a synchronous print API).
  2. For each job, waits a RANDOM delay (simulating real print time)
     then POSTs a completion callback to our own /webhook endpoint.

Because each job gets an independent random delay and is handled by
its own asyncio task, callbacks are NOT guaranteed to arrive in the
order jobs were queued -- this is what lets us prove the app handles
out-of-order webhook delivery, not just simulate it in theory.

Run this as a separate process alongside the FastAPI app:
    python3 -m app.vendor_mock
"""

from __future__ import annotations
import asyncio
import json
import random
import httpx
import redis.asyncio as redis

REDIS_URL = "redis://localhost:6379/0"
WEBHOOK_URL = "http://localhost:8000/webhook"
PRINT_QUEUE_KEY = "print_queue"
FAILURE_RATE = 0.1  # simulate occasional real-world print failures


async def handle_job(job: dict, client: httpx.AsyncClient):
    job_id = job["job_id"]
    delay = random.uniform(0.5, 4.0)  # random print time -> out-of-order arrivals
    print(f"[vendor] job {job_id} received, will complete in {delay:.1f}s")
    await asyncio.sleep(delay)

    success = random.random() > FAILURE_RATE
    payload = {"job_id": job_id, "success": success}
    try:
        resp = await client.post(WEBHOOK_URL, json=payload, timeout=5.0)
        print(f"[vendor] job {job_id} -> webhook delivered, success={success}, http={resp.status_code}")
    except Exception as e:
        print(f"[vendor] job {job_id} -> webhook delivery FAILED: {e}")


async def main():
    r = redis.from_url(REDIS_URL, decode_responses=True)
    async with httpx.AsyncClient() as client:
        print("[vendor] mock vendor worker started, watching print_queue...")
        pending_tasks = set()
        while True:
            # BLPOP blocks until a job is available -- mirrors a real queue consumer
            item = await r.blpop(PRINT_QUEUE_KEY, timeout=1)
            if item is None:
                continue
            _, raw = item
            job = json.loads(raw)
            task = asyncio.create_task(handle_job(job, client))
            pending_tasks.add(task)
            task.add_done_callback(pending_tasks.discard)


if __name__ == "__main__":
    asyncio.run(main())
