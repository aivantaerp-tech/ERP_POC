from __future__ import annotations

import ipaddress
import secrets
import string
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import Field, field_validator

from app.core.context import Ctx, ctx_audit, paging, require_privilege
from app.core.crud import list_page
from app.core.errors import AppError
from app.core.netguard import UnsafeTarget, check_target_url
from app.core.schemas import Strict
from app.core.security import encrypt, sha256_hex

router = APIRouter(prefix="/api-hub", tags=["api-hub"])
MANAGE = require_privilege("api.client.manage")
_ALNUM = string.ascii_lowercase + string.digits


class ClientIn(Strict):
    name: str = Field(min_length=1, max_length=100)
    run_as_user_id: UUID
    rate_limit_per_min: int = Field(default=600, ge=1, le=100000)
    allowed_ips: list[str] | None = None
    is_enabled: bool = True

    @field_validator("allowed_ips")
    @classmethod
    def _ips(cls, v):
        for ip in v or []:
            ipaddress.ip_network(ip, strict=False)
        return v


class KeyIn(Strict):
    scopes: list[str] = []
    expires_at: datetime | None = None


class WebhookIn(Strict):
    client_id: UUID | None = None
    event_code: str
    target_url: str = Field(pattern=r"^https://", max_length=2000)
    is_enabled: bool = True


@router.get("/clients")
async def list_clients(pg=Depends(paging), ctx: Ctx = MANAGE):
    res = await list_page(ctx.db, """SELECT c.id, c.name, c.run_as_user_id, u.username::text AS run_as_username, c.is_enabled,
                                            c.rate_limit_per_min, c.allowed_ips::text[] AS allowed_ips, c.created_at
                                     FROM api.client c JOIN sec.app_user u ON u.id = c.run_as_user_id""", {}, *pg, "c.name")
    for c in res["items"]:
        c["keys"] = await ctx.db.all("""SELECT id, key_prefix, scopes, expires_at, revoked_at, last_used_at, created_at
                                        FROM api.key WHERE client_id = :id ORDER BY created_at""", id=c["id"])
    return res


@router.post("/clients", status_code=201)
async def create_client(body: ClientIn, ctx: Ctx = MANAGE):
    if not await ctx.db.val("SELECT 1 FROM sec.app_user WHERE id = :id", id=body.run_as_user_id):
        raise AppError(422, "VALIDATION_ERROR", "Unknown run_as_user_id")
    row = await ctx.db.one("""INSERT INTO api.client (tenant_id, name, run_as_user_id, is_enabled, rate_limit_per_min, allowed_ips)
                              VALUES (fnd.current_tenant(), :n, :u, :e, :r, CAST(:ips AS cidr[]))
                              RETURNING id, name, run_as_user_id, is_enabled, rate_limit_per_min, allowed_ips::text[] AS allowed_ips, created_at""",
                           n=body.name, u=body.run_as_user_id, e=body.is_enabled, r=body.rate_limit_per_min, ips=body.allowed_ips)
    await ctx_audit(ctx, "INSERT", "api.client", row["id"], new=body.model_dump(mode="json"))
    return row


@router.post("/clients/{client_id}/keys", status_code=201)
async def create_key(client_id: UUID, body: KeyIn, ctx: Ctx = MANAGE):
    if not await ctx.db.val("SELECT 1 FROM api.client WHERE id = :id", id=client_id):   # RLS: own tenant only
        raise AppError(404, "NOT_FOUND", "Client not found")
    scopes = sorted(set(body.scopes))
    known = {r["code"] for r in await ctx.db.all("SELECT code FROM sec.privilege WHERE code = ANY(CAST(:c AS text[]))", c=scopes)}
    if set(scopes) - known:
        raise AppError(422, "VALIDATION_ERROR", "Unknown scope(s)", {"unknown": sorted(set(scopes) - known)})
    # No privilege escalation through keys: a key may only carry privileges its creator holds
    # (effective privileges = run-as user's privileges ∩ scopes ⊆ creator's privileges).
    beyond = sorted(set(scopes) - set(ctx.privileges))
    if beyond:
        raise AppError(403, "FORBIDDEN", "You cannot grant scopes you do not hold yourself", {"required": beyond})
    prefix = "".join(secrets.choice(_ALNUM) for _ in range(8))
    key = f"erp_{prefix}_{secrets.token_urlsafe(32)}"
    row = await ctx.db.one("""INSERT INTO api.key (client_id, key_prefix, key_hash, scopes, expires_at)
                              VALUES (:c, :p, :h, :s, :e) RETURNING id, key_prefix, scopes, expires_at, created_at""",
                           c=client_id, p=prefix, h=sha256_hex(key), s=scopes, e=body.expires_at)
    await ctx_audit(ctx, "CREATE_KEY", "api.client", client_id, new={"key_prefix": prefix, "scopes": scopes})
    return {**row, "key": key}   # shown once; only the sha256 is stored


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: UUID, ctx: Ctx = MANAGE):
    # api.key has no tenant_id: scope the update through api.client (RLS)
    n = await ctx.db.exec("""UPDATE api.key k SET revoked_at = now() FROM api.client c
                             WHERE k.id = :id AND c.id = k.client_id AND k.revoked_at IS NULL""", id=key_id)
    if not n:
        raise AppError(404, "NOT_FOUND", "Key not found")
    await ctx_audit(ctx, "REVOKE_KEY", "api.key", key_id)
    return Response(status_code=204)


@router.get("/webhooks")
async def list_webhooks(pg=Depends(paging), ctx: Ctx = MANAGE):
    return await list_page(ctx.db, "SELECT id, client_id, event_code, target_url, is_enabled FROM api.webhook_subscription",
                           {}, *pg, "event_code")


@router.post("/webhooks", status_code=201)
async def create_webhook(body: WebhookIn, ctx: Ctx = MANAGE):
    if body.client_id and not await ctx.db.val("SELECT 1 FROM api.client WHERE id = :id", id=body.client_id):
        raise AppError(422, "VALIDATION_ERROR", "Unknown client_id")
    try:
        await check_target_url(body.target_url)
    except UnsafeTarget as e:
        raise AppError(422, "VALIDATION_ERROR", "Webhook target is not allowed", {"fields": {"target_url": str(e)}})
    secret = "whsec_" + secrets.token_urlsafe(32)
    row = await ctx.db.one("""INSERT INTO api.webhook_subscription (tenant_id, client_id, event_code, target_url, secret_enc, is_enabled)
                              VALUES (fnd.current_tenant(), :c, :e, :u, :s, :en)
                              RETURNING id, client_id, event_code, target_url, is_enabled""",
                           c=body.client_id, e=body.event_code, u=body.target_url, s=encrypt(secret), en=body.is_enabled)
    await ctx_audit(ctx, "INSERT", "api.webhook_subscription", row["id"], new=body.model_dump(mode="json"))
    return {**row, "secret": secret}   # shown once; used for the X-ERP-Signature HMAC
