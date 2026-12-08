from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.context import Ctx, CtxDep, ctx_audit, paging, require_privilege
from app.core.crud import list_page
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.schemas import Strict
from app.core.security import encrypt
from app.platform.notifications.service import check_template

router = APIRouter(tags=["notifications"])
MANAGE = require_privilege("ntf.manage")
Channel = Literal["EMAIL", "IN_APP", "SMS", "WHATSAPP", "WEBHOOK"]


@router.get("/notifications/inbox")
async def inbox(unread_only: bool = False, pg=Depends(paging), ctx: Ctx = CtxDep):
    return await list_page(ctx.db, """SELECT id, subject, body, entity_code, entity_id, status, created_at, read_at
                                      FROM ntf.message WHERE channel_type = 'IN_APP' AND recipient_user_id = :u
                                      AND (NOT :unread OR read_at IS NULL)""",
                           {"u": ctx.user_id, "unread": unread_only}, *pg, "created_at DESC")


@router.post("/notifications/{message_id}/read")
async def mark_read(message_id: UUID, ctx: Ctx = CtxDep):
    row = await ctx.db.one("""UPDATE ntf.message SET status = 'READ', read_at = coalesce(read_at, now())
                              WHERE id = :id AND recipient_user_id = :u AND channel_type = 'IN_APP'
                              RETURNING id, status, read_at""", id=message_id, u=ctx.user_id)
    if not row:
        raise AppError(404, "NOT_FOUND", "Notification not found")
    return row


class TemplateIn(Strict):
    code: str
    channel_type: Channel
    locale: str = "en"
    subject: str | None = None
    body: str


class RuleIn(Strict):
    event_code: str
    condition: dict | None = None
    template_code: str
    channel_types: list[Channel]
    recipients: dict
    is_enabled: bool = True


class ChannelIn(Strict):
    channel_type: Channel
    provider: str
    config: dict | None = None
    is_enabled: bool = True


@router.get("/ntf/templates")
async def list_templates(pg=Depends(paging), ctx: Ctx = MANAGE):
    return await list_page(ctx.db, "SELECT * FROM ntf.template", {}, *pg, "code, channel_type, locale")


@router.post("/ntf/templates", status_code=201)
async def create_template(body: TemplateIn, ctx: Ctx = MANAGE):
    try:
        check_template(body.subject)
        check_template(body.body)
    except Exception as e:
        raise AppError(422, "TEMPLATE_INVALID", "Template syntax error", {"error": str(e)[:300]})
    row = await ctx.db.one("""INSERT INTO ntf.template (tenant_id, code, channel_type, locale, subject, body)
                              VALUES (fnd.current_tenant(), :c, :ch, :l, :s, :b) RETURNING *""",
                           c=body.code, ch=body.channel_type, l=body.locale, s=body.subject, b=body.body)
    await ctx_audit(ctx, "INSERT", "ntf.template", row["id"], new=body.model_dump())
    return row


@router.get("/ntf/rules")
async def list_rules(pg=Depends(paging), ctx: Ctx = MANAGE):
    return await list_page(ctx.db, "SELECT * FROM ntf.rule", {}, *pg, "event_code")


@router.post("/ntf/rules", status_code=201)
async def create_rule(body: RuleIn, ctx: Ctx = MANAGE):
    row = await ctx.db.one("""INSERT INTO ntf.rule (tenant_id, event_code, condition, template_code, channel_types, recipients, is_enabled)
                              VALUES (fnd.current_tenant(), :e, CAST(:c AS jsonb), :t, :ch, CAST(:r AS jsonb), :en) RETURNING *""",
                           e=body.event_code, c=jsonb(body.condition) if body.condition else None, t=body.template_code,
                           ch=list(body.channel_types), r=jsonb(body.recipients), en=body.is_enabled)
    await ctx_audit(ctx, "INSERT", "ntf.rule", row["id"], new=body.model_dump())
    return row


@router.get("/ntf/channels")
async def list_channels(pg=Depends(paging), ctx: Ctx = MANAGE):
    res = await list_page(ctx.db, """SELECT id, channel_type, provider, is_enabled, config_enc IS NOT NULL AS has_config
                                     FROM ntf.channel""", {}, *pg, "channel_type, provider")
    return res


@router.post("/ntf/channels", status_code=201)
async def create_channel(body: ChannelIn, ctx: Ctx = MANAGE):
    row = await ctx.db.one("""INSERT INTO ntf.channel (tenant_id, channel_type, provider, config_enc, is_enabled)
                              VALUES (fnd.current_tenant(), :t, :p, :c, :e)
                              RETURNING id, channel_type, provider, is_enabled, config_enc IS NOT NULL AS has_config""",
                           t=body.channel_type, p=body.provider, c=encrypt(jsonb(body.config)) if body.config else None,
                           e=body.is_enabled)
    await ctx_audit(ctx, "INSERT", "ntf.channel", row["id"], new={"channel_type": body.channel_type, "provider": body.provider})
    return row
