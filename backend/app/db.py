"""Async Postgres connection pool.

A pool keeps a few connections open and lends them out, instead of opening a
new connection (slow: ~20 ms) for every request. Rows come back as dicts.
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

_pool: AsyncConnectionPool | None = None


async def open_pool(url: str) -> None:
    global _pool
    _pool = AsyncConnectionPool(url, min_size=1, max_size=10, open=False,
                                kwargs={"row_factory": dict_row})
    await _pool.open()


async def close_pool() -> None:
    if _pool is not None:
        await _pool.close()


def pool() -> AsyncConnectionPool:
    assert _pool is not None, "database pool not opened (app startup didn't run)"
    return _pool


async def get_conn() -> AsyncIterator[AsyncConnection]:
    """FastAPI dependency. Commits when the request succeeds, rolls back on error."""
    async with pool().connection() as conn:
        yield conn
