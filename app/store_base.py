"""
Shared types + abstract interface for the check-in state store.

Both the production Redis-backed store (store_redis.py) and the
in-memory store used for offline logic testing (store_memory.py)
implement this same interface, so the business rules are identical
in both -- only the persistence mechanism differs.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, Optional


class Status(str, Enum):
    NOT_CHECKED_IN = "NOT_CHECKED_IN"
    PENDING = "PENDING"
    CHECKED_IN = "CHECKED_IN"
    FAILED = "FAILED"


class ScanOutcome(str, Enum):
    PRINT_JOB_CREATED = "PRINT_JOB_CREATED"       # new job published, go print
    ALREADY_PENDING = "ALREADY_PENDING"           # duplicate scan while printing
    ALREADY_CHECKED_IN = "ALREADY_CHECKED_IN"      # duplicate scan after success


class ConfirmOutcome(str, Enum):
    APPLIED = "APPLIED"                # this confirmation updated attendee state
    DUPLICATE_WEBHOOK = "DUPLICATE_WEBHOOK"  # same job_id confirmed twice
    STALE_JOB = "STALE_JOB"            # confirmation for a job that's no longer current


@dataclass
class ScanResult:
    outcome: ScanOutcome
    job_id: Optional[str]
    status: Status


@dataclass
class ConfirmResult:
    outcome: ConfirmOutcome
    attendee_id: Optional[str]
    status: Optional[Status]


class CheckinStore(Protocol):
    async def scan(self, attendee_id: str) -> ScanResult:
        """Called when staff scans a badge. Must be atomic:
        if attendee is already PENDING or CHECKED_IN, must NOT create
        a new print job."""
        ...

    async def confirm(self, job_id: str, success: bool) -> ConfirmResult:
        """Called by the webhook when the vendor reports a print job's
        outcome. Must be atomic and idempotent, and must ignore
        confirmations for jobs that are no longer the attendee's
        current job (stale / out-of-order delivery)."""
        ...

    async def get_status(self, attendee_id: str) -> Status:
        ...
