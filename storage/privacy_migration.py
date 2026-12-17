"""Merge legacy privacy controls once, atomically, without clearing preferences."""
from sqlalchemy import text

PRIVACY_MIGRATION_VERSION = 401


def migrate_privacy_mode(engine):
    with engine.begin() as connection:
        connection.execute(text("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL
        )"""))
        if connection.execute(text("SELECT 1 FROM schema_migrations WHERE version=401")).first():
            return
        connection.execute(text("""UPDATE forward_rules SET
            strict_hide_sender = CASE WHEN COALESCE(strict_hide_sender,0) OR COALESCE(hide_forward_source,0) THEN 1 ELSE 0 END,
            hide_forward_source = CASE WHEN COALESCE(strict_hide_sender,0) OR COALESCE(hide_forward_source,0) THEN 1 ELSE 0 END
        """))
        connection.execute(text("""INSERT INTO schema_migrations(version,name,applied_at)
            VALUES (401,'unify_forward_privacy_mode',strftime('%Y-%m-%dT%H:%M:%fZ','now'))"""))
