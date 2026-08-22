"""
Production CheckinStore backed by Redis.

Why Lua scripts: each of scan() and confirm() needs to be a single
atomic "check state, then maybe mutate state" operation. Two staff
scanning the same badge in the same millisecond, or the vendor's
webhook redelivering a confirmation, must never race each other into
an inconsistent state. Redis executes a Lua script as one atomic step
(no other command can interleave), which gives us that for free
without needing WATCH/MULTI retry loops from the client.

Keys used (attendee_id / job_id are opaque strings, e.g. QR payload
and uuid4 respectively):
  attendee:{attendee_id}   HASH  { status, current_job_id }
  job:{job_id}             STRING -> attendee_id   (job -> owner lookup)
  processed_jobs           SET of job_ids already confirmed (idempotency)
"""

from __future__ import annotations
import uuid
import redis.asyncio as redis

from app.store_base import (
    CheckinStore, Status, ScanOutcome, ConfirmOutcome, ScanResult, ConfirmResult
)

_SCAN_SCRIPT = """
local attendee_key = KEYS[1]
local job_key_prefix = KEYS[2]
local attendee_id = ARGV[1]
local new_job_id = ARGV[2]

local status = redis.call('HGET', attendee_key, 'status')

if status == 'CHECKED_IN' then
    return {'ALREADY_CHECKED_IN', redis.call('HGET', attendee_key, 'current_job_id')}
end
if status == 'PENDING' then
    return {'ALREADY_PENDING', redis.call('HGET', attendee_key, 'current_job_id')}
end

redis.call('HSET', attendee_key, 'status', 'PENDING', 'current_job_id', new_job_id)
redis.call('SET', job_key_prefix .. new_job_id, attendee_id)
return {'PRINT_JOB_CREATED', new_job_id}
"""

_CONFIRM_SCRIPT = """
local job_key = KEYS[1]
local processed_key = KEYS[2]
local job_id = ARGV[1]
local new_status = ARGV[2]

if redis.call('SISMEMBER', processed_key, job_id) == 1 then
    return {'DUPLICATE_WEBHOOK', '', ''}
end

local attendee_id = redis.call('GET', job_key)
if not attendee_id then
    redis.call('SADD', processed_key, job_id)
    return {'STALE_JOB', '', ''}
end

local attendee_key = 'attendee:' .. attendee_id
local current_job_id = redis.call('HGET', attendee_key, 'current_job_id')

if current_job_id ~= job_id then
    redis.call('SADD', processed_key, job_id)
    return {'STALE_JOB', attendee_id, redis.call('HGET', attendee_key, 'status')}
end

redis.call('HSET', attendee_key, 'status', new_status)
redis.call('SADD', processed_key, job_id)
return {'APPLIED', attendee_id, new_status}
"""


class RedisStore(CheckinStore):
    def __init__(self, redis_url: str = "redis://localhost:6379/0"):
        self._r = redis.from_url(redis_url, decode_responses=True)
        self._scan_script = self._r.register_script(_SCAN_SCRIPT)
        self._confirm_script = self._r.register_script(_CONFIRM_SCRIPT)

    async def scan(self, attendee_id: str) -> ScanResult:
        new_job_id = str(uuid.uuid4())
        outcome_str, job_id = await self._scan_script(
            keys=[f"attendee:{attendee_id}", "job:"],
            args=[attendee_id, new_job_id],
        )
        outcome = ScanOutcome(outcome_str)
        status = {
            ScanOutcome.PRINT_JOB_CREATED: Status.PENDING,
            ScanOutcome.ALREADY_PENDING: Status.PENDING,
            ScanOutcome.ALREADY_CHECKED_IN: Status.CHECKED_IN,
        }[outcome]
        return ScanResult(outcome, job_id or None, status)

    async def confirm(self, job_id: str, success: bool) -> ConfirmResult:
        new_status = Status.CHECKED_IN.value if success else Status.FAILED.value
        outcome_str, attendee_id, status_str = await self._confirm_script(
            keys=[f"job:{job_id}", "processed_jobs"],
            args=[job_id, new_status],
        )
        outcome = ConfirmOutcome(outcome_str)
        status = Status(status_str) if status_str else None
        return ConfirmResult(outcome, attendee_id or None, status)

    async def get_status(self, attendee_id: str) -> Status:
        status = await self._r.hget(f"attendee:{attendee_id}", "status")
        return Status(status) if status else Status.NOT_CHECKED_IN

    async def close(self):
        await self._r.aclose()
