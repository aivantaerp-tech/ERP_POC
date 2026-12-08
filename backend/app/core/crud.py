"""Small helpers shared by routers."""
from __future__ import annotations

from app.core.db import DB
from app.core.errors import AppError


async def list_page(db: DB, select_sql: str, params: dict, limit: int, offset: int, order_by: str) -> dict:
    """select_sql must be a full SELECT without ORDER/LIMIT; params are bound."""
    total = await db.val(f"SELECT count(*) FROM ({select_sql}) q", **params)
    items = await db.all(f"{select_sql} ORDER BY {order_by} LIMIT :_limit OFFSET :_offset",
                         **params, _limit=limit, _offset=offset)
    return {"items": items, "total": total}


async def update_versioned(db: DB, table: str, row_id, row_version: int, sets: dict, what: str) -> dict:
    """Optimistic locking: UPDATE ... WHERE row_version = :rv, else 404 / 409 STALE_ROW.
    `table` and the keys of `sets` are code constants, never user input."""
    if not sets:
        row = await db.one(f"SELECT * FROM {table} WHERE id = :id", id=row_id)
        if not row:
            raise AppError(404, "NOT_FOUND", f"{what} not found")
        if row["row_version"] != row_version:
            raise AppError(409, "STALE_ROW", f"{what} was changed by someone else",
                           {"current_row_version": row["row_version"]})
        return row
    assignments = ", ".join(f"{k} = {v[1] if isinstance(v, tuple) else ':' + k}" for k, v in sets.items())
    params = {k: (v[0] if isinstance(v, tuple) else v) for k, v in sets.items()}
    row = await db.one(f"UPDATE {table} SET {assignments} WHERE id = :_id AND row_version = :_rv RETURNING *",
                       **params, _id=row_id, _rv=row_version)
    if row:
        return row
    cur = await db.one(f"SELECT row_version FROM {table} WHERE id = :id", id=row_id)
    if not cur:
        raise AppError(404, "NOT_FOUND", f"{what} not found")
    raise AppError(409, "STALE_ROW", f"{what} was changed by someone else", {"current_row_version": cur["row_version"]})
