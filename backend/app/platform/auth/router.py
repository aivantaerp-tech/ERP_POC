from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.core.context import Ctx, CtxDep, audit, client_ip, ctx_audit, system_tx
from app.core.ratelimit import enforce as rate_limit
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.logging import request_id_var
from app.core.security import dummy_verify, sha256_hex, verify_password, hash_password
from app.platform.auth import service

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_code: str = Field(min_length=1, max_length=64)
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=256)


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(min_length=10, max_length=200)


class ChangePasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


INVALID = AppError(401, "INVALID_CREDENTIALS", "Invalid tenant, username or password")


@router.post("/login")
async def login(body: LoginIn, request: Request):
    ip = client_ip(request)
    s = get_settings()
    rate_limit(f"auth-ip:{ip}", s.rate_limit_ip_auth_per_min)
    rate_limit(f"login:{ip}:{body.tenant_code.lower()}:{body.username.lower()}", s.rate_limit_login_per_min)
    ua = request.headers.get("user-agent")
    error: AppError | None = None
    result = None
    async with system_tx() as db:
        tenant = await db.one("SELECT id, status FROM fnd.tenant WHERE code = :c", c=body.tenant_code)
        if not tenant or tenant["status"] != "ACTIVE":
            dummy_verify(body.password)
            await db.exec("SELECT fnd.audit_unscoped('LOGIN_FAILED', 'sec.app_user', CAST(:n AS jsonb), CAST(:ip AS inet), :rid)",
                          n=jsonb({"tenant_code": body.tenant_code, "username": body.username,
                                   "reason": "UNKNOWN_TENANT"}), ip=ip, rid=request_id_var.get())
            error = INVALID
        else:
            tid = tenant["id"]
            await db.set_context(tid, None)
            policy = await service.load_policy(db)
            user = await db.one("""SELECT id, password_hash, status, failed_logins, locked_until, password_changed_at,
                                          must_change_password
                                   FROM sec.app_user WHERE username = :u FOR UPDATE""", u=body.username)
            now = datetime.now(timezone.utc)

            async def fail(reason: str, uid=None):
                await audit(db, tenant_id=tid, user_id=uid, action="LOGIN_FAILED", entity_code="sec.app_user",
                            entity_id=uid, new={"username": body.username, "reason": reason}, ip=ip)

            if not user:
                dummy_verify(body.password)
                await fail("UNKNOWN_USER")
                error = INVALID
            elif user["status"] != "ACTIVE" or (user["locked_until"] and user["locked_until"] > now):
                dummy_verify(body.password)
                await fail("LOCKED" if user["status"] != "DISABLED" else "DISABLED", user["id"])
                error = AppError(401, "ACCOUNT_LOCKED", "Account is locked or disabled") \
                    if user["status"] != "DISABLED" else INVALID
            elif not verify_password(body.password, user["password_hash"]):
                failed = user["failed_logins"] + 1
                lock = failed >= policy["lockout_threshold"]
                await db.exec("""UPDATE sec.app_user SET failed_logins = :f,
                                 locked_until = CASE WHEN :lock THEN now() + make_interval(mins => :m) ELSE locked_until END
                                 WHERE id = :id""",
                              f=0 if lock else failed, lock=lock, m=policy["lockout_minutes"], id=user["id"])
                await fail("BAD_PASSWORD" + ("_LOCKED_OUT" if lock else ""), user["id"])
                error = INVALID
            else:
                expired = bool(policy["max_age_days"] and user["password_changed_at"] and
                               user["password_changed_at"] < now - timedelta(days=policy["max_age_days"]))
                await db.exec("""UPDATE sec.app_user SET failed_logins = 0, locked_until = NULL, last_login_at = now(),
                                 must_change_password = must_change_password OR :exp WHERE id = :id""",
                              exp=expired, id=user["id"])
                await db.set_context(tid, user["id"])
                await audit(db, tenant_id=tid, user_id=user["id"], action="LOGIN", entity_code="sec.app_user",
                            entity_id=user["id"], new={"username": body.username}, ip=ip)
                result = await service.issue_tokens(db, user["id"], tid, user_agent=ua, ip=ip)
    if error:
        raise error
    return result


async def _resolve_refresh(db, token: str):
    row = await db.one("SELECT * FROM sec.resolve_refresh_token(:h)", h=sha256_hex(token))
    if not row:
        return None
    await db.set_context(row["tenant_id"], row["user_id"])
    return row


@router.post("/refresh")
async def refresh(body: RefreshIn, request: Request):
    ip = client_ip(request)
    rate_limit(f"auth-ip:{ip}", get_settings().rate_limit_ip_auth_per_min)
    error = None
    result = None
    async with system_tx() as db:
        row = await _resolve_refresh(db, body.refresh_token)
        if not row:
            error = AppError(401, "INVALID_TOKEN", "Invalid refresh token")
        else:
            rotated = await db.val("""UPDATE sec.refresh_token SET revoked_at = now()
                                      WHERE id = :id AND revoked_at IS NULL AND expires_at > now() RETURNING id""",
                                   id=row["token_id"])
            if not rotated:
                if row["revoked_at"] is not None:   # reuse of a rotated token => revoke the whole family
                    await db.exec("UPDATE sec.refresh_token SET revoked_at = now() WHERE family_id = :f AND revoked_at IS NULL",
                                  f=row["family_id"])
                    await audit(db, tenant_id=row["tenant_id"], user_id=row["user_id"], action="TOKEN_REUSE",
                                entity_code="sec.refresh_token", entity_id=row["family_id"], ip=ip)
                error = AppError(401, "INVALID_TOKEN", "Refresh token expired or revoked")
            else:
                u = await db.one("""SELECT u.status, u.locked_until, t.status AS tenant_status FROM sec.app_user u
                                    JOIN fnd.tenant t ON t.id = u.tenant_id WHERE u.id = :id""", id=row["user_id"])
                if not u or u["status"] != "ACTIVE" or u["tenant_status"] != "ACTIVE" or \
                        (u["locked_until"] and u["locked_until"] > datetime.now(timezone.utc)):
                    error = AppError(401, "USER_INACTIVE", "User is not active")
                else:
                    result = await service.issue_tokens(db, row["user_id"], row["tenant_id"], family_id=row["family_id"],
                                                        user_agent=request.headers.get("user-agent"), ip=ip)
    if error:
        raise error
    return result


@router.post("/logout", status_code=204)
async def logout(body: RefreshIn, request: Request):
    async with system_tx() as db:
        row = await _resolve_refresh(db, body.refresh_token)
        if row:
            await db.exec("UPDATE sec.refresh_token SET revoked_at = now() WHERE family_id = :f AND revoked_at IS NULL",
                          f=row["family_id"])
            await audit(db, tenant_id=row["tenant_id"], user_id=row["user_id"], action="LOGOUT",
                        entity_code="sec.app_user", entity_id=row["user_id"], ip=client_ip(request))
    return Response(status_code=204)


@router.post("/change-password", status_code=204)
async def change_password(body: ChangePasswordIn, ctx: Ctx = CtxDep):
    if ctx.api_client_id:
        raise AppError(403, "FORBIDDEN", "Not available for API keys")
    cur = await ctx.db.val("SELECT password_hash FROM sec.app_user WHERE id = :id FOR UPDATE", id=ctx.user_id)
    if not verify_password(body.current_password, cur):
        raise AppError(422, "INVALID_CURRENT_PASSWORD", "Current password is incorrect")
    policy = await service.load_policy(ctx.db)
    await service.set_password(ctx.db, ctx.user_id, body.new_password, must_change=False, check_history=True,
                               policy=policy)
    await service.revoke_user_tokens(ctx.db, ctx.user_id)   # other sessions must log in again
    await ctx_audit(ctx, "PASSWORD_CHANGE", "sec.app_user", ctx.user_id)
    return Response(status_code=204)


@router.get("/me")
async def me(ctx: Ctx = CtxDep):
    p = await service.user_payload(ctx.db, ctx.user_id)
    p["privileges"] = sorted(ctx.privileges)   # API-key scopes already applied
    return p
