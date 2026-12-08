"""Per-request context: authentication, transaction, RLS settings, authorization."""
from __future__ import annotations

import ipaddress
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncIterator

import jwt
from fastapi import Depends, Request

from app.core.config import get_settings
from app.core.db import DB, get_engine
from app.core.errors import AppError
from app.core.ratelimit import enforce as rate_limit
from app.core.logging import request_id_var
from app.core.security import sha256_hex
import hmac

log = logging.getLogger("erp.auth")

PRIVILEGES_SQL = """
WITH RECURSIVE r(role_id) AS (
  SELECT ur.role_id FROM sec.user_role ur
   WHERE ur.user_id = :uid AND ur.valid_from <= current_date
     AND (ur.valid_to IS NULL OR ur.valid_to >= current_date)
  UNION
  SELECT ri.child_role_id FROM sec.role_inheritance ri JOIN r ON ri.parent_role_id = r.role_id
)
SELECT DISTINCT rp.privilege_code
  FROM r JOIN sec.role ro ON ro.id = r.role_id          -- sec.role is RLS-scoped to the tenant
  JOIN sec.role_privilege rp ON rp.role_id = r.role_id
"""

ROLES_SQL = """
WITH RECURSIVE r(role_id) AS (
  SELECT ur.role_id FROM sec.user_role ur
   WHERE ur.user_id = :uid AND ur.valid_from <= current_date
     AND (ur.valid_to IS NULL OR ur.valid_to >= current_date)
  UNION
  SELECT ri.child_role_id FROM sec.role_inheritance ri JOIN r ON ri.parent_role_id = r.role_id
)
SELECT ro.id, ro.code FROM r JOIN sec.role ro ON ro.id = r.role_id
"""


async def effective_privileges(db: DB, user_id: str) -> set[str]:
    return {r["privilege_code"] for r in await db.all(PRIVILEGES_SQL, uid=user_id)}


async def effective_role_ids(db: DB, user_id: str) -> list:
    return [r["id"] for r in await db.all(ROLES_SQL, uid=user_id)]


@dataclass
class Ctx:
    db: DB
    tenant_id: str
    user_id: str
    username: str
    privileges: frozenset[str]
    request_id: str = "-"
    ip: str | None = None
    api_client_id: str | None = None
    user: dict = field(default_factory=dict)

    def has(self, priv: str) -> bool:
        return priv in self.privileges

    def require(self, *privs: str) -> None:
        missing = [p for p in privs if p not in self.privileges]
        if missing:
            raise AppError(403, "FORBIDDEN", "Missing privilege", {"required": missing})


def client_ip(request: Request) -> str | None:
    # Direct peer only; run uvicorn with --proxy-headers behind a trusted proxy.
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


@asynccontextmanager
async def system_tx(tenant_id: str | None = None, user_id: str | None = None,
                    all_ledgers: bool = False) -> AsyncIterator[DB]:
    """Transaction for unauthenticated flows (login) and the worker."""
    async with get_engine().begin() as conn:
        db = DB(conn)
        await db.set_context(tenant_id, user_id, all_ledgers)
        yield db


async def audit(db: DB, *, tenant_id, user_id, action: str, entity_code: str, entity_id=None,
                old=None, new=None, ip: str | None = None) -> None:
    from app.core.db import jsonb
    await db.exec(
        """INSERT INTO fnd.audit_log (tenant_id, user_id, action, entity_code, entity_id, old_values, new_values,
                                      ip_address, request_id)
           VALUES (:t, :u, :a, :e, :eid, CAST(:o AS jsonb), CAST(:n AS jsonb), CAST(:ip AS inet), :rid)""",
        t=tenant_id, u=user_id, a=action, e=entity_code, eid=str(entity_id) if entity_id else None,
        o=jsonb(old) if old is not None else None, n=jsonb(new) if new is not None else None,
        ip=ip, rid=request_id_var.get())


async def ctx_audit(ctx: Ctx, action: str, entity_code: str, entity_id=None, old=None, new=None) -> None:
    await audit(ctx.db, tenant_id=ctx.tenant_id, user_id=ctx.user_id, action=action, entity_code=entity_code,
                entity_id=entity_id, old=old, new=new, ip=ctx.ip)


def _unauthorized(msg="Authentication required", code="UNAUTHORIZED") -> AppError:
    return AppError(401, code, msg)


async def _load_user(db: DB, user_id: str) -> dict:
    u = await db.one("""SELECT u.id, u.tenant_id, u.username::text AS username, u.display_name, u.email::text AS email,
                               u.status, u.must_change_password, u.locked_until, u.locale, t.status AS tenant_status
                        FROM sec.app_user u JOIN fnd.tenant t ON t.id = u.tenant_id WHERE u.id = :id""", id=user_id)
    if not u or u["status"] != "ACTIVE" or u["tenant_status"] != "ACTIVE":
        raise _unauthorized("User is not active", "USER_INACTIVE")
    if u["locked_until"] and u["locked_until"] > datetime.now(timezone.utc):
        raise _unauthorized("User is temporarily locked", "ACCOUNT_LOCKED")
    return u


# Endpoints allowed while the user must change their password
_PASSWORD_CHANGE_ALLOWED = ("/api/v1/auth/",)


async def get_ctx(request: Request) -> AsyncIterator[Ctx]:
    """Authenticate (Bearer JWT or X-API-Key), open ONE transaction for the request and set RLS context."""
    authz = request.headers.get("authorization", "")
    api_key = request.headers.get("x-api-key")
    ip = client_ip(request)
    async with get_engine().connect() as conn:
        async with conn.begin():
            db = DB(conn)
            if authz.lower().startswith("bearer "):
                try:
                    claims = jwt_decode(authz[7:].strip())
                except jwt.PyJWTError:
                    raise _unauthorized("Invalid or expired token", "INVALID_TOKEN")
                tenant_id, user_id, scopes, client_id, key_id = claims["tid"], claims["sub"], None, None, None
                rate_limit(f"user:{user_id}", get_settings().rate_limit_user_per_min)
            elif api_key:
                tenant_id, user_id, scopes, client_id, key_id = await _resolve_api_key(db, api_key, ip)
            else:
                raise _unauthorized()
            await db.set_context(tenant_id, user_id, False)
            if client_id is not None:
                per_min = await db.val("SELECT rate_limit_per_min FROM api.client WHERE id = :id", id=client_id)
                rate_limit(f"apiclient:{client_id}", int(per_min or 600))
                # api.key is RLS-scoped through api.client (migration 006): update only once the tenant is set
                await db.exec("UPDATE api.key SET last_used_at = now() WHERE id = :id", id=key_id)
            user = await _load_user(db, user_id)
            privs = await effective_privileges(db, user_id)
            if scopes is not None:
                privs &= set(scopes)
            if "gl.all_ledgers" in privs:
                await db.set_context(tenant_id, user_id, True)
            if user["must_change_password"] and client_id is None and \
                    not request.url.path.startswith(_PASSWORD_CHANGE_ALLOWED):
                raise AppError(403, "PASSWORD_CHANGE_REQUIRED", "You must change your password first")
            ctx = Ctx(db=db, tenant_id=str(tenant_id), user_id=str(user_id), username=user["username"],
                      privileges=frozenset(privs), request_id=request_id_var.get(), ip=ip,
                      api_client_id=str(client_id) if client_id else None, user=user)
            request.state.user_id = ctx.user_id
            yield ctx
            # leaving the `begin()` block commits; an exception rolls back


def jwt_decode(token: str) -> dict:
    from app.core.security import decode_access_token
    return decode_access_token(token)


async def _resolve_api_key(db: DB, key: str, ip: str | None):
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != "erp" or len(parts[1]) != 8:
        raise _unauthorized("Invalid API key", "INVALID_API_KEY")
    row = await db.one("SELECT * FROM api.resolve_key(:p)", p=parts[1])
    if not row or not hmac.compare_digest(row["key_hash"], sha256_hex(key)):
        raise _unauthorized("Invalid API key", "INVALID_API_KEY")
    now = datetime.now(timezone.utc)
    if row["revoked_at"] or (row["expires_at"] and row["expires_at"] < now) or not row["client_enabled"]:
        raise _unauthorized("API key revoked or expired", "INVALID_API_KEY")
    if row["allowed_ips"]:
        try:
            addr = ipaddress.ip_address(ip or "")
        except ValueError:
            addr = None
        if addr is None or not any(addr in ipaddress.ip_network(str(n)) for n in row["allowed_ips"]):
            raise AppError(403, "IP_NOT_ALLOWED", "Client IP not allowed for this API key")
    return row["tenant_id"], row["run_as_user_id"], list(row["scopes"] or []), row["client_id"], row["key_id"]


CtxDep = Depends(get_ctx, scope="function")


def require_privilege(*privs: str):
    async def _dep(ctx: Ctx = CtxDep) -> Ctx:
        ctx.require(*privs)
        return ctx
    return Depends(_dep, scope="function")


def require_any_privilege(*privs: str):
    async def _dep(ctx: Ctx = CtxDep) -> Ctx:
        if not any(p in ctx.privileges for p in privs):
            raise AppError(403, "FORBIDDEN", "Missing privilege", {"required_any": list(privs)})
        return ctx
    return Depends(_dep, scope="function")


def paging(limit: int = 50, offset: int = 0) -> tuple[int, int]:
    if limit < 1 or limit > 500 or offset < 0:
        raise AppError(422, "VALIDATION_ERROR", "limit must be 1..500 and offset >= 0")
    return limit, offset
