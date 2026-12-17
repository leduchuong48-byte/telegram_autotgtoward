from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    RETRY = "retry"
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    DEAD_LETTER = "dead_letter"


class TransportMode(StrEnum):
    NATIVE_FORWARD = "native_forward"
    REBUILD = "rebuild"


class DeliveryStatus(StrEnum):
    SUCCEEDED = "succeeded"
    RETRY = "retry"
    REJECTED = "rejected"
    FAILED = "failed"


@dataclass(frozen=True)
class ForwardJobSpec:
    rule_id: int
    source_peer: str
    target_peer: str
    dedup_key: str
    message_ids: tuple[int, ...]
    use_bot: bool


@dataclass(frozen=True)
class ForwardJob:
    id: int
    rule_id: int
    source_peer: str
    target_peer: str
    dedup_key: str
    message_ids: tuple[int, ...]
    use_bot: bool
    primary_delivery_started: bool
    primary_delivered: bool
    push_delivery_started: bool
    push_delivered: bool
    status: JobStatus
    attempt_count: int
    random_ids: tuple[int, ...]
    next_attempt_at: datetime | None
    last_error: str | None


@dataclass(frozen=True)
class EnqueueResult:
    created: bool
    job: ForwardJob | None


@dataclass(frozen=True)
class DeliveryPlan:
    job_id: int
    rule_id: int
    target_peer: str
    transport: TransportMode
    random_ids: tuple[int, ...]


@dataclass(frozen=True)
class DeliveryResult:
    status: DeliveryStatus
    error: str | None = None
