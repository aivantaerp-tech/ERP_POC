"""Notification rules -> messages, template rendering, delivery providers."""
from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage
from typing import Protocol

from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment

from app.core.config import get_settings
from app.core.db import DB
from app.platform.workflow.engine import evaluate

log = logging.getLogger("erp.ntf")
# Sandboxed: no attribute access to internals / no unsafe callables. autoescape is off because output is
# plain text (email/SMS/in-app); the frontend renders it as text, never as HTML.
_env = SandboxedEnvironment(autoescape=False, undefined=StrictUndefined)
MAX_TEMPLATE_OUTPUT = 20_000
MAX_TEMPLATE_SOURCE = 20_000
_MAX_RANGE = 1_000


def _small_range(*args):
    r = range(*args)
    if len(r) > _MAX_RANGE:
        raise OverflowError(f"range larger than {_MAX_RANGE} is not allowed in templates")
    return r


_env.globals["range"] = _small_range   # jinja's default allows 100k per range -> nested loops pin the worker


def render(template_src: str | None, context: dict) -> str:
    if not template_src:
        return ""
    out, size = [], 0
    for chunk in _env.from_string(template_src).generate(**context):   # stop early instead of truncating later
        out.append(chunk)
        size += len(chunk)
        if size >= MAX_TEMPLATE_OUTPUT:
            break
    return "".join(out)[:MAX_TEMPLATE_OUTPUT]


def check_template(src: str | None) -> None:
    if src:
        if len(src) > MAX_TEMPLATE_SOURCE:
            raise ValueError(f"template longer than {MAX_TEMPLATE_SOURCE} characters")
        _env.parse(src)


async def _resolve_recipients(db: DB, recipients: dict, payload: dict) -> list[dict]:
    ids: set[str] = set()
    for code in recipients.get("roles") or []:
        rows = await db.all("""SELECT DISTINCT ur.user_id FROM sec.user_role ur JOIN sec.role r ON r.id = ur.role_id
                               WHERE r.code = :c AND ur.valid_from <= current_date
                                 AND (ur.valid_to IS NULL OR ur.valid_to >= current_date)""", c=code)
        ids.update(str(r["user_id"]) for r in rows)
    ids.update(str(u) for u in recipients.get("users") or [])
    fields = recipients.get("field")
    for f in ([fields] if isinstance(fields, str) else (fields or [])):
        v = payload.get(f)
        if isinstance(v, list):
            ids.update(str(x) for x in v if x)
        elif v:
            ids.add(str(v))
    if not ids:
        return []
    return await db.all("""SELECT id, email::text AS email, phone, whatsapp_opt_in, locale, display_name, username::text AS username
                           FROM sec.app_user WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'ACTIVE'""", ids=list(ids))


async def _template(db: DB, code: str, channel: str, locale: str) -> dict | None:
    return await db.one("""SELECT * FROM ntf.template WHERE code = :c AND channel_type = :ch AND locale IN (:l, 'en')
                           ORDER BY (locale = :l) DESC LIMIT 1""", c=code, ch=channel, l=locale or "en")


async def process_event(db: DB, event: dict) -> int:
    """Match ntf.rule rows for the event and create ntf.message rows. Returns number of messages."""
    payload = event["payload"] or {}
    rules = await db.all("SELECT * FROM ntf.rule WHERE event_code = :e AND is_enabled", e=event["event_code"])
    n = 0
    for rule in rules:
        if not evaluate(rule["condition"], payload):
            continue
        users = await _resolve_recipients(db, rule["recipients"] or {}, payload)
        for u in users:
            for ch in rule["channel_types"]:
                tpl = await _template(db, rule["template_code"], ch, u["locale"])
                if not tpl:
                    log.warning("no template %s/%s", rule["template_code"], ch)
                    continue
                address = {"EMAIL": u["email"], "SMS": u["phone"],
                           "WHATSAPP": u["phone"] if u["whatsapp_opt_in"] else None}.get(ch)
                if ch in ("SMS", "WHATSAPP", "EMAIL") and not address:
                    continue
                ctx = {"event": event["event_code"], "payload": payload, "recipient": {
                    "display_name": u["display_name"], "username": u["username"]},
                    "base_url": get_settings().public_base_url}
                try:
                    subject, body = render(tpl["subject"], ctx), render(tpl["body"], ctx)
                    status, err = "PENDING", None
                except (TemplateError, OverflowError, TypeError, ValueError) as e:
                    subject, body, status, err = tpl["subject"], f"[template error] {tpl['code']}", "FAILED", str(e)[:500]
                await db.exec("""INSERT INTO ntf.message (tenant_id, channel_type, recipient_user_id, recipient_address,
                                    subject, body, entity_code, entity_id, status, last_error)
                                 VALUES (fnd.current_tenant(), :ch, :u, :a, :s, :b, :ec, :eid, :st, :err)""",
                              ch=ch, u=u["id"], a=address, s=subject, b=body, ec=event["entity_code"],
                              eid=event["entity_id"], st=status, err=err)
                n += 1
    return n


# ------------------------------------------------------------------ delivery providers
class DeliveryError(Exception):
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class Provider(Protocol):
    async def send(self, to: str, subject: str | None, body: str) -> None: ...


class SmtpEmailProvider:
    async def send(self, to: str, subject: str | None, body: str) -> None:
        s = get_settings()
        if not s.smtp_host:
            raise DeliveryError("SMTP not configured (set ERP_SMTP_HOST / ERP_SMTP_PORT / ERP_SMTP_USER / ERP_SMTP_PASSWORD)",
                                permanent=True)
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, (subject or "")[:200]
        msg.set_content(body)

        def _send():
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
                if s.smtp_starttls:
                    smtp.starttls()
                if s.smtp_user:
                    smtp.login(s.smtp_user, s.smtp_password or "")
                smtp.send_message(msg)
        try:
            await asyncio.to_thread(_send)
        except (smtplib.SMTPException, OSError) as e:
            raise DeliveryError(f"SMTP error: {e}") from e


class LoggingStubProvider:
    """SMS / WhatsApp placeholder: logs instead of sending. Replace with Twilio / Meta Cloud API."""

    def __init__(self, channel: str):
        self.channel = channel

    async def send(self, to: str, subject: str | None, body: str) -> None:
        masked = (to[:3] + "***" + to[-2:]) if to and len(to) > 5 else "***"
        log.info("[%s stub] to=%s body=%r", self.channel, masked, body[:160])


PROVIDERS: dict[str, Provider] = {
    "EMAIL": SmtpEmailProvider(),
    "SMS": LoggingStubProvider("SMS"),
    "WHATSAPP": LoggingStubProvider("WHATSAPP"),
}
