from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from storage.job_store import ForwardJobStore


MIGRATION_VERSION = 400


@dataclass(frozen=True)
class MigrationReport:
    source_path: Path
    target_path: Path
    forward_rule_count: int
    chat_count: int
    user_count: int
    legacy_receipt_count: int


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        is not None
    )


def _column_exists(connection: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in connection.execute(f"PRAGMA table_info({table})"))


def _count(connection: sqlite3.Connection, table: str) -> int:
    if not _table_exists(connection, table):
        return 0
    return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def migrate_v3_to_v4(source_path: str | Path, target_path: str | Path) -> MigrationReport:
    source = Path(source_path)
    target = Path(target_path)
    if not source.is_file():
        raise FileNotFoundError(source)
    if target.exists():
        raise FileExistsError(target)

    target.parent.mkdir(parents=True, exist_ok=True)
    source_uri = f"file:{source.resolve()}?mode=ro"
    with sqlite3.connect(source_uri, uri=True) as source_connection:
        with sqlite3.connect(target) as target_connection:
            source_connection.backup(target_connection)

    connection = sqlite3.connect(target)
    try:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DROP TABLE IF EXISTS rss_patterns")
        connection.execute("DROP TABLE IF EXISTS rss_configs")

        if _column_exists(connection, "forward_rules", "only_rss"):
            connection.execute("ALTER TABLE forward_rules DROP COLUMN only_rss")
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        target.unlink(missing_ok=True)
        raise
    finally:
        if target.exists():
            connection.close()

    ForwardJobStore(target).ensure_schema()

    connection = sqlite3.connect(target)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        legacy_receipt_count = 0
        if _table_exists(connection, "processed_messages"):
            connection.execute(
                """
                INSERT OR IGNORE INTO forward_receipts (
                    rule_id, dedup_key, completed_at, outcome,
                    legacy_assumed_success
                )
                SELECT rule_id, dedup_key, created_at, 'succeeded', 1
                FROM processed_messages
                """
            )
            legacy_receipt_count = connection.execute(
                "SELECT COUNT(*) FROM forward_receipts WHERE legacy_assumed_success = 1"
            ).fetchone()[0]
            connection.execute("DROP TABLE processed_messages")

        connection.execute(
            """
            INSERT INTO schema_migrations(version, name, applied_at)
            VALUES (?, ?, ?)
            """,
            (
                MIGRATION_VERSION,
                "remove_rss_and_add_forward_jobs",
                datetime.now(UTC).isoformat(),
            ),
        )
        foreign_key_errors = list(connection.execute("PRAGMA foreign_key_check"))
        if foreign_key_errors:
            raise RuntimeError(f"foreign key validation failed: {foreign_key_errors[:5]}")

        report = MigrationReport(
            source_path=source,
            target_path=target,
            forward_rule_count=_count(connection, "forward_rules"),
            chat_count=_count(connection, "chats"),
            user_count=_count(connection, "users"),
            legacy_receipt_count=legacy_receipt_count,
        )
        connection.commit()
        return report
    except Exception:
        connection.rollback()
        connection.close()
        target.unlink(missing_ok=True)
        raise
    finally:
        if target.exists():
            connection.close()
