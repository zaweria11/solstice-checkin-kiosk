"""
In-memory CheckinStore.

This exists purely so the business logic (duplicate-scan protection,
out-of-order webhook handling, idempotency) can be exercised and
verified without a running Redis instance. It uses an asyncio.Lock to
get the same atomicity guarantee that the Lua script gives us for free
in the real Redis backend (single-threaded, no interleaving).

Do NOT use this in production -- it doesn't persist across restarts
and doesn't work across multiple app instances. See store_redis.py.
"""

from __future__ import annotations
import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Dict

from app.store_base import (
    CheckinStore, Status, ScanOutcome, ConfirmOutcome, ScanResult, ConfirmResult
)


@dataclass
class _Attendee:
    status: Status = Status.NOT_CHECKED_IN
    current_job_id: str | None = None


class InMemoryStore(CheckinStore):
    def __init__(self):
        self._attendees: Dict[str, _Attendee] = {}
        self._processed_jobs: set[str] = set()
        self._job_to_attendee: Dict[str, str] = {}
        self._lock = asyncio.Lock()

    def _get_or_create(self, attendee_id: str) -> _Attendee:
        if attendee_id not in self._attendees:
            self._attendees[attendee_id] = _Attendee()
        return self._attendees[attendee_id]

    async def scan(self, attendee_id: str) -> ScanResult:
        async with self._lock:
            a = self._get_or_create(attendee_id)

            if a.status == Status.CHECKED_IN:
                return ScanResult(ScanOutcome.ALREADY_CHECKED_IN, None, a.status)
            if a.status == Status.PENDING:
                return ScanResult(ScanOutcome.ALREADY_PENDING, a.current_job_id, a.status)

            # NOT_CHECKED_IN or FAILED (retry) -> create a new job
            job_id = str(uuid.uuid4())
            a.status = Status.PENDING
            a.current_job_id = job_id
            self._job_to_attendee[job_id] = attendee_id
            return ScanResult(ScanOutcome.PRINT_JOB_CREATED, job_id, a.status)

    async def confirm(self, job_id: str, success: bool) -> ConfirmResult:
        async with self._lock:
            if job_id in self._processed_jobs:
                return ConfirmResult(ConfirmOutcome.DUPLICATE_WEBHOOK, None, None)

            attendee_id = self._job_to_attendee.get(job_id)
            if attendee_id is None:
                # unknown job entirely
                self._processed_jobs.add(job_id)
                return ConfirmResult(ConfirmOutcome.STALE_JOB, None, None)

            a = self._attendees[attendee_id]

            if a.current_job_id != job_id:
                # this confirmation is for a job that's no longer current
                # (superseded by a later retry) -- ignore it but mark
                # processed so a redelivery doesn't reprocess it either
                self._processed_jobs.add(job_id)
                return ConfirmResult(ConfirmOutcome.STALE_JOB, attendee_id, a.status)

            a.status = Status.CHECKED_IN if success else Status.FAILED
            self._processed_jobs.add(job_id)
            return ConfirmResult(ConfirmOutcome.APPLIED, attendee_id, a.status)

    async def get_status(self, attendee_id: str) -> Status:
        async with self._lock:
            return self._get_or_create(attendee_id).status
