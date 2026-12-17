from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.engine import make_url


def sqlite_path_from_url(database_url: str, cwd: str | Path | None = None) -> Path:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        raise ValueError("AutoTGToward v4 forwarding jobs require a SQLite database")
    path = Path(url.database)
    if not path.is_absolute():
        path = Path(cwd or os.getcwd()) / path
    return path.resolve()

