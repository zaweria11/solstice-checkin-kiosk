"""
Integration test against the REAL running stack (FastAPI + Redis +
vendor_mock), driven over HTTP. Unlike test_logic_offline.py, this
requires the server and vendor worker to actually be running.

Setup (3 terminals):
  1) redis-server
  2) uvicorn app.main:app --reload
  3) python3 -m app.vendor_mock

Then run:
  python3 test_integration.py
"""

import asyncio
import httpx

BASE = "http://localhost:8000"


async def wait_for_status(client, attendee_id, target_statuses, timeout=8.0):
    elapsed = 0.0
    while elapsed < timeout:
        r = await client.get(f"{BASE}/status/{attendee_id}")
        status = r.json()["status"]
        if status in target_statuses:
            return status
        await asyncio.sleep(0.3)
        elapsed += 0.3
    raise TimeoutError(f"{attendee_id} never reached {target_statuses}, stuck at {status}")


async def main():
    async with httpx.AsyncClient() as client:
        print("--- Test 1: three distinct attendees check in ---")
        for attendee in ["alice", "bob", "carol"]:
            r = await client.post(f"{BASE}/scan/{attendee}")
            print(f"scan {attendee}: {r.json()}")
            assert r.json()["outcome"] == "PRINT_JOB_CREATED"

        for attendee in ["alice", "bob", "carol"]:
            final = await wait_for_status(client, attendee, {"CHECKED_IN", "FAILED"})
            print(f"{attendee} settled at: {final}")

        print("\n--- Test 2: duplicate scan while pending ---")
        r1 = await client.post(f"{BASE}/scan/dave")
        r2 = await client.post(f"{BASE}/scan/dave")  # immediate re-scan
        print(f"first scan: {r1.json()}")
        print(f"second scan: {r2.json()}")
        assert r1.json()["outcome"] == "PRINT_JOB_CREATED"
        assert r2.json()["outcome"] == "ALREADY_PENDING"
        assert r1.json()["job_id"] == r2.json().get("job_id") or r2.json().get("job_id") is None

        final = await wait_for_status(client, "dave", {"CHECKED_IN", "FAILED"})
        print(f"dave settled at: {final}")

        print("\n--- Test 3: scan after check-in is rejected ---")
        r3 = await client.post(f"{BASE}/scan/dave")
        print(f"third scan (post check-in): {r3.json()}")
        assert r3.json()["outcome"] in ("ALREADY_CHECKED_IN", "PRINT_JOB_CREATED")
        # PRINT_JOB_CREATED only acceptable if dave's job actually FAILED and this is a legit retry
        if r3.json()["outcome"] == "PRINT_JOB_CREATED":
            assert final == "FAILED", "a new job should only be creatable after a FAILED attempt"

        print("\nAll integration tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
