"""Read-only PostgreSQL access for dsx-insights.

Enforces read-only at the session level regardless of role grants, so a
misconfigured DSN still cannot mutate job state.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from dsx_insights.config import settings


@contextmanager
def ro_connection() -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(
        settings.postgres_url,
        row_factory=dict_row,
        options="-c default_transaction_read_only=on -c statement_timeout=15000",
    )
    try:
        yield conn
    finally:
        conn.close()


def fetch_all(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    with ro_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params or {})
        return list(cur.fetchall())
