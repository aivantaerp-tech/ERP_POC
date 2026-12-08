"""Async engine + a thin helper around SQLAlchemy Core text() queries."""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

_engine: AsyncEngine | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        s = get_settings()
        kw: dict[str, Any] = {"pool_pre_ping": True}
        if s.db_nullpool:
            kw["poolclass"] = NullPool
        else:
            kw.update(pool_size=s.db_pool_size, max_overflow=s.db_pool_size)
        _engine = create_async_engine(s.database_url, **kw)
    return _engine


async def dispose_engine() -> None:
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None


def jsonb(value: Any) -> str:
    """Serialize a Python value for CAST(:p AS jsonb)."""
    return json.dumps(value, default=str)


class DB:
    """Convenience wrapper: all SQL goes through bound parameters."""

    def __init__(self, conn: AsyncConnection):
        self.conn = conn

    async def all(self, sql: str, **params: Any) -> list[dict]:
        res = await self.conn.execute(text(sql), params)
        return [dict(r._mapping) for r in res]

    async def one(self, sql: str, **params: Any) -> dict | None:
        res = await self.conn.execute(text(sql), params)
        row = res.first()
        return dict(row._mapping) if row is not None else None

    async def val(self, sql: str, **params: Any) -> Any:
        res = await self.conn.execute(text(sql), params)
        return res.scalar()

    async def exec(self, sql: str, **params: Any) -> int:
        res = await self.conn.execute(text(sql), params)
        return res.rowcount

    async def set_context(self, tenant_id: str | None, user_id: str | None, all_ledgers: bool = False) -> None:
        """Transaction-local settings consumed by RLS policies (set_config(..., true) == SET LOCAL)."""
        await self.conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true), set_config('app.user_id', :u, true), "
                 "set_config('app.all_ledgers', :a, true)"),
            {"t": str(tenant_id) if tenant_id else "", "u": str(user_id) if user_id else "",
             "a": "on" if all_ledgers else "off"},
        )

    def savepoint(self):
        return self.conn.begin_nested()
