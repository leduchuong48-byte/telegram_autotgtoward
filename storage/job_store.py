from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

from forwarding.models import EnqueueResult, ForwardJob, ForwardJobSpec, JobStatus


def _to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _from_iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class ForwardJobStore:
    def __init__(
        self,
        db_path: str | Path,
        random_id_factory: Callable[[], int] | None = None,
    ) -> None:
        self._db_path = str(db_path)
        self._random_id_factory = random_id_factory or self._new_random_id

    @staticmethod
    def _new_random_id() -> int:
        return secrets.randbits(63)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def ensure_schema(self) -> None:
        with self._connect() as connection:
            has_forward_rules = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'forward_rules'"
            ).fetchone() is not None
            rule_foreign_key = (
                ", FOREIGN KEY(rule_id) REFERENCES forward_rules(id) ON DELETE CASCADE"
                if has_forward_rules
                else ""
            )
            connection.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS forward_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_id INTEGER NOT NULL,
                    source_peer TEXT NOT NULL,
                    target_peer TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    message_ids TEXT NOT NULL,
                    use_bot INTEGER NOT NULL,
                    primary_delivery_started INTEGER NOT NULL DEFAULT 0,
                    primary_delivered INTEGER NOT NULL DEFAULT 0,
                    push_delivery_started INTEGER NOT NULL DEFAULT 0,
                    push_delivered INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    random_ids TEXT NOT NULL,
                    next_attempt_at TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(rule_id, dedup_key)
                    {rule_foreign_key}
                );

                CREATE INDEX IF NOT EXISTS idx_forward_jobs_ready
                    ON forward_jobs(status, next_attempt_at, id);

                CREATE TABLE IF NOT EXISTS forward_receipts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_id INTEGER NOT NULL,
                    dedup_key TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    outcome TEXT NOT NULL DEFAULT 'succeeded',
                    legacy_assumed_success INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(rule_id, dedup_key)
                    {rule_foreign_key}
                );
                """
            )
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(forward_jobs)")
            }
            delivery_columns = {
                "primary_delivery_started",
                "primary_delivered",
                "push_delivery_started",
                "push_delivered",
            }
            for column in sorted(delivery_columns - columns):
                connection.execute(
                    f"ALTER TABLE forward_jobs ADD COLUMN {column} "
                    "INTEGER NOT NULL DEFAULT 0"
                )

    def enqueue(self, spec: ForwardJobSpec) -> EnqueueResult:
        now = _to_iso(datetime.now(UTC))
        random_ids = tuple(self._random_id_factory() for _ in spec.message_ids)
        with self._connect() as connection:
            receipt = connection.execute(
                "SELECT 1 FROM forward_receipts WHERE rule_id = ? AND dedup_key = ?",
                (spec.rule_id, spec.dedup_key),
            ).fetchone()
            if receipt:
                return EnqueueResult(False, None)
            try:
                cursor = connection.execute(
                    """
                    INSERT INTO forward_jobs (
                        rule_id, source_peer, target_peer, dedup_key,
                        message_ids, use_bot, status, random_ids,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        spec.rule_id,
                        spec.source_peer,
                        spec.target_peer,
                        spec.dedup_key,
                        json.dumps(spec.message_ids),
                        int(spec.use_bot),
                        JobStatus.QUEUED.value,
                        json.dumps(random_ids),
                        now,
                        now,
                    ),
                )
                return EnqueueResult(True, self.get_job(cursor.lastrowid, connection))
            except sqlite3.IntegrityError:
                row = connection.execute(
                    "SELECT * FROM forward_jobs WHERE rule_id = ? AND dedup_key = ?",
                    (spec.rule_id, spec.dedup_key),
                ).fetchone()
                return EnqueueResult(False, self._row_to_job(row) if row else None)

    def claim_next(self, now: datetime) -> ForwardJob | None:
        now_iso = _to_iso(now)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT job.* FROM forward_jobs AS job
                WHERE (
                    job.status = ?
                    OR (job.status = ? AND job.next_attempt_at <= ?)
                )
                AND NOT EXISTS (
                    SELECT 1 FROM forward_jobs AS earlier
                    WHERE earlier.rule_id = job.rule_id
                      AND earlier.id < job.id
                      AND earlier.status IN (?, ?, ?)
                )
                ORDER BY job.id
                LIMIT 1
                """,
                (
                    JobStatus.QUEUED.value,
                    JobStatus.RETRY.value,
                    now_iso,
                    JobStatus.QUEUED.value,
                    JobStatus.RUNNING.value,
                    JobStatus.RETRY.value,
                ),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, attempt_count = attempt_count + 1,
                    updated_at = ?, last_error = NULL
                WHERE id = ?
                """,
                (JobStatus.RUNNING.value, now_iso, row["id"]),
            )
            connection.commit()
            return self.get_job(row["id"])
        finally:
            connection.close()

    def mark_succeeded(self, job_id: int) -> None:
        self._mark_terminal(job_id, JobStatus.SUCCEEDED, write_receipt=True)

    def mark_rejected(self, job_id: int, reason: str | None = None) -> None:
        self._mark_terminal(job_id, JobStatus.REJECTED, reason)

    def _mark_terminal(
        self,
        job_id: int,
        status: JobStatus,
        error: str | None = None,
        write_receipt: bool = False,
    ) -> None:
        now = _to_iso(datetime.now(UTC))
        with self._connect() as connection:
            row = connection.execute(
                "SELECT rule_id, dedup_key FROM forward_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"forward job {job_id} does not exist")
            if write_receipt:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO forward_receipts (
                        rule_id, dedup_key, completed_at, outcome
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (row["rule_id"], row["dedup_key"], now, status.value),
                )
            connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, updated_at = ?, next_attempt_at = NULL,
                    last_error = NULL
                WHERE id = ?
                """,
                (status.value, now, job_id),
            )
            if error:
                connection.execute(
                    "UPDATE forward_jobs SET last_error = ? WHERE id = ?",
                    (error, job_id),
                )

    def mark_retry(self, job_id: int, error: str, next_attempt_at: datetime) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, last_error = ?, next_attempt_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    JobStatus.RETRY.value,
                    error,
                    _to_iso(next_attempt_at),
                    _to_iso(datetime.now(UTC)),
                    job_id,
                ),
            )

    def _mark_delivery_checkpoint(self, job_id: int, assignments: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE forward_jobs
                SET {assignments}, updated_at = ?
                WHERE id = ?
                """,
                (_to_iso(datetime.now(UTC)), job_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"forward job {job_id} does not exist")

    def mark_primary_delivery_started(self, job_id: int) -> None:
        self._mark_delivery_checkpoint(job_id, "primary_delivery_started = 1")

    def mark_primary_delivered(self, job_id: int) -> None:
        self._mark_delivery_checkpoint(
            job_id,
            "primary_delivery_started = 1, primary_delivered = 1",
        )

    def mark_push_delivery_started(self, job_id: int) -> None:
        self._mark_delivery_checkpoint(job_id, "push_delivery_started = 1")

    def mark_push_delivered(self, job_id: int) -> None:
        self._mark_delivery_checkpoint(
            job_id,
            "push_delivery_started = 1, push_delivered = 1",
        )

    def mark_dead_letter(self, job_id: int, error: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, last_error = ?, next_attempt_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (
                    JobStatus.DEAD_LETTER.value,
                    error,
                    _to_iso(datetime.now(UTC)),
                    job_id,
                ),
            )

    def requeue_running(self) -> int:
        now = _to_iso(datetime.now(UTC))
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, next_attempt_at = ?, updated_at = ?,
                    last_error = COALESCE(last_error, 'worker restarted')
                WHERE status = ?
                """,
                (
                    JobStatus.RETRY.value,
                    now,
                    now,
                    JobStatus.RUNNING.value,
                ),
            )
            return cursor.rowcount

    def get_stats(self) -> dict[str, int]:
        stats = {status.value: 0 for status in JobStatus}
        with self._connect() as connection:
            for row in connection.execute(
                "SELECT status, COUNT(*) AS count FROM forward_jobs GROUP BY status"
            ):
                stats[row["status"]] = row["count"]
        return stats

    def list_jobs(self, status: JobStatus, limit: int = 100) -> list[ForwardJob]:
        safe_limit = max(1, min(int(limit), 500))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM forward_jobs
                WHERE status = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (status.value, safe_limit),
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def retry_job(self, job_id: int) -> bool:
        now = _to_iso(datetime.now(UTC))
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE forward_jobs
                SET status = ?, attempt_count = 0, next_attempt_at = ?,
                    updated_at = ?, last_error = NULL,
                    primary_delivery_started = CASE
                        WHEN primary_delivered = 0 THEN 0
                        ELSE primary_delivery_started
                    END,
                    push_delivery_started = CASE
                        WHEN push_delivered = 0 THEN 0
                        ELSE push_delivery_started
                    END
                WHERE id = ? AND status = ?
                """,
                (
                    JobStatus.RETRY.value,
                    now,
                    now,
                    job_id,
                    JobStatus.DEAD_LETTER.value,
                ),
            )
            return cursor.rowcount == 1

    def retry_dead_letters(
        self,
        rule_id: int | None = None,
        error_contains: str | None = None,
        limit: int = 100,
    ) -> int:
        """Requeue only dead letters that never started Telegram delivery."""
        safe_limit = max(1, min(int(limit), 1000))
        now = _to_iso(datetime.now(UTC))
        clauses = [
            "status = ?",
            "primary_delivery_started = 0",
            "primary_delivered = 0",
        ]
        params: list[object] = [JobStatus.DEAD_LETTER.value]
        if rule_id is not None:
            clauses.append("rule_id = ?")
            params.append(int(rule_id))
        if error_contains:
            clauses.append("last_error LIKE ?")
            params.append(f"%{error_contains}%")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM forward_jobs WHERE "
                + " AND ".join(clauses)
                + " ORDER BY id LIMIT ?",
                [*params, safe_limit],
            ).fetchall()
            if not rows:
                return 0
            ids = [row["id"] for row in rows]
            placeholders = ",".join("?" for _ in ids)
            connection.execute(
                f"""UPDATE forward_jobs
                    SET status = ?, attempt_count = 0, next_attempt_at = ?,
                        updated_at = ?, last_error = NULL,
                        primary_delivery_started = 0, push_delivery_started = 0
                    WHERE id IN ({placeholders})""",
                [JobStatus.RETRY.value, now, now, *ids],
            )
            return len(ids)

    def has_receipt(self, rule_id: int, dedup_key: str) -> bool:
        with self._connect() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM forward_receipts WHERE rule_id = ? AND dedup_key = ?",
                    (rule_id, dedup_key),
                ).fetchone()
                is not None
            )

    def get_job(
        self, job_id: int, connection: sqlite3.Connection | None = None
    ) -> ForwardJob:
        owns_connection = connection is None
        connection = connection or self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM forward_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"forward job {job_id} does not exist")
            return self._row_to_job(row)
        finally:
            if owns_connection:
                connection.close()

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> ForwardJob:
        return ForwardJob(
            id=row["id"],
            rule_id=row["rule_id"],
            source_peer=row["source_peer"],
            target_peer=row["target_peer"],
            dedup_key=row["dedup_key"],
            message_ids=tuple(json.loads(row["message_ids"])),
            use_bot=bool(row["use_bot"]),
            primary_delivery_started=bool(row["primary_delivery_started"]),
            primary_delivered=bool(row["primary_delivered"]),
            push_delivery_started=bool(row["push_delivery_started"]),
            push_delivered=bool(row["push_delivered"]),
            status=JobStatus(row["status"]),
            attempt_count=row["attempt_count"],
            random_ids=tuple(json.loads(row["random_ids"])),
            next_attempt_at=_from_iso(row["next_attempt_at"]),
            last_error=row["last_error"],
        )
