import importlib
import sqlite3

import pytest


def load_migrator():
    try:
        return importlib.import_module("storage.migrate_v4").migrate_v3_to_v4
    except ModuleNotFoundError as exc:
        pytest.fail(f"v4 database migration is not implemented: {exc}")


def create_v3_database(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE chats (
            id INTEGER PRIMARY KEY,
            telegram_chat_id TEXT NOT NULL UNIQUE,
            name TEXT
        );
        CREATE TABLE forward_rules (
            id INTEGER PRIMARY KEY,
            source_chat_id INTEGER NOT NULL REFERENCES chats(id),
            target_chat_id INTEGER NOT NULL REFERENCES chats(id),
            enable_rule INTEGER NOT NULL DEFAULT 1,
            only_rss INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL,
            password TEXT NOT NULL
        );
        CREATE TABLE rss_configs (
            id INTEGER PRIMARY KEY,
            rule_id INTEGER NOT NULL UNIQUE REFERENCES forward_rules(id),
            enable_rss INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE rss_patterns (
            id INTEGER PRIMARY KEY,
            rss_config_id INTEGER NOT NULL REFERENCES rss_configs(id),
            pattern TEXT NOT NULL
        );
        CREATE TABLE processed_messages (
            id INTEGER PRIMARY KEY,
            rule_id INTEGER NOT NULL,
            dedup_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(rule_id, dedup_key)
        );
        INSERT INTO chats VALUES (1, '-1001', 'source');
        INSERT INTO chats VALUES (2, '-1002', 'target');
        INSERT INTO forward_rules VALUES (7, 1, 2, 1, 0);
        INSERT INTO users VALUES (3, 'admin', 'hash');
        INSERT INTO rss_configs VALUES (4, 7, 1);
        INSERT INTO rss_patterns VALUES (5, 4, 'title');
        INSERT INTO processed_messages VALUES (
            6, 7, 'm:99', '2026-07-10T10:00:00+00:00'
        );
        """
    )
    connection.commit()
    connection.close()


def table_names(path):
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }


def test_migration_preserves_forwarding_data_and_removes_rss(tmp_path):
    migrate = load_migrator()
    source = tmp_path / "forward-v3.db"
    target = tmp_path / "forward-v4.db"
    create_v3_database(source)

    report = migrate(source, target)

    assert report.forward_rule_count == 1
    assert report.legacy_receipt_count == 1
    assert "rss_configs" not in table_names(target)
    assert "rss_patterns" not in table_names(target)
    assert "processed_messages" not in table_names(target)
    assert "forward_jobs" in table_names(target)
    assert "forward_receipts" in table_names(target)

    with sqlite3.connect(target) as connection:
        rule = connection.execute("SELECT * FROM forward_rules").fetchone()
        columns = [row[1] for row in connection.execute("PRAGMA table_info(forward_rules)")]
        user = connection.execute("SELECT id, username FROM users").fetchone()
        receipt = connection.execute(
            """
            SELECT rule_id, dedup_key, legacy_assumed_success
            FROM forward_receipts
            """
        ).fetchone()
        job_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(forward_jobs)")
        }
        job_foreign_keys = list(connection.execute("PRAGMA foreign_key_list(forward_jobs)"))
        receipt_foreign_keys = list(connection.execute("PRAGMA foreign_key_list(forward_receipts)"))
    assert rule[0] == 7
    assert "only_rss" not in columns
    assert user == (3, "admin")
    assert receipt == (7, "m:99", 1)
    assert {
        "primary_delivery_started",
        "primary_delivered",
        "push_delivery_started",
        "push_delivered",
    } <= job_columns
    assert any(row[2] == "forward_rules" and row[3] == "rule_id" for row in job_foreign_keys)
    assert any(row[2] == "forward_rules" and row[3] == "rule_id" for row in receipt_foreign_keys)


def test_migration_does_not_modify_source_database(tmp_path):
    migrate = load_migrator()
    source = tmp_path / "forward-v3.db"
    target = tmp_path / "forward-v4.db"
    create_v3_database(source)

    migrate(source, target)

    assert "rss_configs" in table_names(source)
    with sqlite3.connect(source) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(forward_rules)")]
    assert "only_rss" in columns
