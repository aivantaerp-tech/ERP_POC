from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

import qrcode
from fastapi import APIRouter, Depends, Response
from openpyxl import Workbook
from pydantic import Field

from app.core.config import get_settings
from app.core.context import Ctx, CtxDep, ctx_audit, paging, require_privilege
from app.core.crud import list_page
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.schemas import Strict
from app.core.security import sign
from app.modules.gl import service
from app.platform.flex.service import validate_attributes

router = APIRouter(prefix="/gl", tags=["gl"])
VIEW = require_privilege("gl.journal.view")
LEDGER_MANAGE = require_privilege("gl.ledger.manage")


class CalendarIn(Strict):
    code: str = Field(min_length=1, max_length=50)
    name: str


class GenerateIn(Strict):
    fiscal_year: int
    start_month: int = 1


class LedgerIn(Strict):
    code: str = Field(min_length=1, max_length=50)
    name: str
    ledger_type: Literal["PRIMARY", "SECONDARY", "REPORTING"] = "PRIMARY"
    coa_structure_id: UUID
    calendar_id: UUID
    currency_code: str = Field(min_length=3, max_length=3)
    legal_entity_id: UUID | None = None
    attributes: dict | None = None


class LineIn(Strict):
    account: str | None = None
    ccid: UUID | None = None
    entered_dr: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=2)
    entered_cr: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=2)
    description: str | None = Field(default=None, max_length=1000)
    attributes: dict | None = None


class JournalIn(Strict):
    ledger_id: UUID
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_code: str = "ADJUSTMENT"
    accounting_date: date
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    attributes: dict | None = None
    lines: list[LineIn] = Field(default_factory=list, max_length=5000)


class JournalPatch(Strict):
    row_version: int
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category_code: str | None = None
    accounting_date: date | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    attributes: dict | None = None
    lines: list[LineIn] | None = Field(default=None, max_length=5000)


class ReverseIn(Strict):
    accounting_date: date | None = None


# ------------------------------------------------------------------ calendars / ledgers / periods
@router.get("/calendars")
async def list_calendars(pg=Depends(paging), ctx: Ctx = VIEW):
    return await list_page(ctx.db, "SELECT * FROM gl.calendar", {}, *pg, "code")


@router.post("/calendars", status_code=201)
async def create_calendar(body: CalendarIn, ctx: Ctx = LEDGER_MANAGE):
    row = await ctx.db.one("INSERT INTO gl.calendar (tenant_id, code, name) VALUES (fnd.current_tenant(), :c, :n) RETURNING *",
                           c=body.code, n=body.name)
    await ctx_audit(ctx, "INSERT", "gl.calendar", row["id"], new=body.model_dump())
    return row


@router.get("/calendars/{calendar_id}/periods")
async def calendar_periods(calendar_id: UUID, ctx: Ctx = VIEW):
    rows = await ctx.db.all("SELECT * FROM gl.period WHERE calendar_id = :c ORDER BY start_date", c=calendar_id)
    return {"items": rows, "total": len(rows)}


@router.post("/calendars/{calendar_id}/periods/generate", status_code=201)
async def generate(calendar_id: UUID, body: GenerateIn, ctx: Ctx = LEDGER_MANAGE):
    if not await ctx.db.val("SELECT 1 FROM gl.calendar WHERE id = :id", id=calendar_id):
        raise AppError(404, "NOT_FOUND", "Calendar not found")
    rows = await service.generate_periods(ctx.db, calendar_id, body.fiscal_year, body.start_month)
    await ctx_audit(ctx, "GENERATE_PERIODS", "gl.calendar", calendar_id, new=body.model_dump())
    return {"items": rows, "total": len(rows)}


@router.get("/ledgers")
async def list_ledgers(pg=Depends(paging), ctx: Ctx = VIEW):
    return await list_page(ctx.db, "SELECT l.* FROM gl.ledger l WHERE gl.can_see_ledger(l.id)", {}, *pg, "code")


@router.get("/ledgers/{ledger_id}")
async def get_ledger(ledger_id: UUID, ctx: Ctx = VIEW):
    return await service.get_visible_ledger(ctx.db, ledger_id)


@router.post("/ledgers", status_code=201)
async def create_ledger(body: LedgerIn, ctx: Ctx = LEDGER_MANAGE):
    # FK checks bypass RLS: verify every referenced row is visible in THIS tenant first
    refs = {"coa_structure_id": ("SELECT 1 FROM fnd.kff_structure WHERE id = :id AND kff_code = 'GL#'", body.coa_structure_id),
            "calendar_id": ("SELECT 1 FROM gl.calendar WHERE id = :id", body.calendar_id),
            "legal_entity_id": ("SELECT 1 FROM fnd.organization WHERE id = :id", body.legal_entity_id)}
    bad = {k: "unknown" for k, (sql, v) in refs.items() if v is not None and not await ctx.db.val(sql, id=v)}
    if bad:
        raise AppError(422, "VALIDATION_ERROR", "Unknown reference(s)", {"fields": bad})
    attrs = await validate_attributes(ctx.db, "gl.ledger", None, body.attributes)
    row = await ctx.db.one(
        """INSERT INTO gl.ledger (tenant_id, code, name, ledger_type, coa_structure_id, calendar_id, currency_code,
              legal_entity_id, attributes)
           VALUES (fnd.current_tenant(), :c, :n, :t, :coa, :cal, :cur, :le, CAST(:a AS jsonb)) RETURNING *""",
        c=body.code, n=body.name, t=body.ledger_type, coa=body.coa_structure_id, cal=body.calendar_id,
        cur=body.currency_code.upper(), le=body.legal_entity_id, a=jsonb(attrs))
    await ctx_audit(ctx, "INSERT", "gl.ledger", row["id"], new=body.model_dump(mode="json"))
    return row


@router.get("/ledgers/{ledger_id}/periods")
async def ledger_periods(ledger_id: UUID, ctx: Ctx = VIEW):
    ledger = await service.get_visible_ledger(ctx.db, ledger_id)
    rows = await ctx.db.all("""SELECT p.*, coalesce(ps.status, 'NEVER_OPENED') AS status, ps.changed_at, ps.changed_by
                               FROM gl.period p LEFT JOIN gl.period_status ps ON ps.period_id = p.id AND ps.ledger_id = :l
                               WHERE p.calendar_id = :c ORDER BY p.start_date""", l=ledger_id, c=ledger["calendar_id"])
    return {"items": rows, "total": len(rows)}


@router.post("/ledgers/{ledger_id}/periods/{period_id}/open")
async def open_period(ledger_id: UUID, period_id: UUID, ctx: Ctx = require_privilege("gl.period.manage")):
    return await service.set_period_status(ctx, ledger_id, period_id, "OPEN")


@router.post("/ledgers/{ledger_id}/periods/{period_id}/close")
async def close_period(ledger_id: UUID, period_id: UUID, ctx: Ctx = require_privilege("gl.period.manage")):
    return await service.set_period_status(ctx, ledger_id, period_id, "CLOSED")


# ------------------------------------------------------------------ journals
@router.get("/journals")
async def list_journals(ledger_id: UUID | None = None, period_id: UUID | None = None, status: str | None = None,
                        q: str | None = None, pg=Depends(paging), ctx: Ctx = VIEW):
    return await list_page(ctx.db, """
        SELECT h.id, h.journal_no, h.name, h.description, h.ledger_id, l.code AS ledger_code, h.period_id,
               p.name AS period_name, h.category_code, h.source_code, h.accounting_date, h.currency_code, h.status,
               h.total_dr, h.total_cr, h.created_by, h.created_at, h.posted_at, h.row_version, h.wf_instance_id,
               h.reversal_of_id
        FROM gl.journal_header h JOIN gl.ledger l ON l.id = h.ledger_id JOIN gl.period p ON p.id = h.period_id
        WHERE (CAST(:l AS uuid) IS NULL OR h.ledger_id = :l) AND (CAST(:p AS uuid) IS NULL OR h.period_id = :p)
          AND (CAST(:s AS text) IS NULL OR h.status = :s)
          AND (CAST(:q AS text) IS NULL OR h.journal_no ILIKE '%' || :q || '%' OR h.name ILIKE '%' || :q || '%')""",
        {"l": ledger_id, "p": period_id, "s": status, "q": q}, *pg, "h.created_at DESC, h.journal_no DESC")


@router.post("/journals", status_code=201)
async def create_journal(body: JournalIn, ctx: Ctx = require_privilege("gl.journal.create")):
    data = body.model_dump()
    data["lines"] = [ln.model_dump() for ln in body.lines]
    return await service.create_journal(ctx, data)


@router.get("/journals/{journal_id}")
async def get_journal(journal_id: UUID, ctx: Ctx = VIEW):
    return await service.get_journal(ctx.db, journal_id)


@router.patch("/journals/{journal_id}")
async def patch_journal(journal_id: UUID, body: JournalPatch, ctx: Ctx = require_privilege("gl.journal.create")):
    data = body.model_dump(exclude_unset=True)
    if body.lines is not None:
        data["lines"] = [ln.model_dump() for ln in body.lines]
    return await service.update_journal(ctx, journal_id, data)


@router.post("/journals/{journal_id}/submit")
async def submit(journal_id: UUID, ctx: Ctx = require_privilege("gl.journal.create")):
    return await service.submit_journal(ctx, journal_id)


@router.post("/journals/{journal_id}/post")
async def post(journal_id: UUID, ctx: Ctx = require_privilege("gl.journal.post")):
    return await service.post_journal(ctx, journal_id)


@router.post("/journals/{journal_id}/reverse", status_code=201)
async def reverse(journal_id: UUID, body: ReverseIn | None = None, ctx: Ctx = require_privilege("gl.journal.post", "gl.journal.create")):
    return await service.reverse_journal(ctx, journal_id, body.accounting_date if body else None)


@router.get("/journals/{journal_id}/qr", response_class=Response,
            responses={200: {"content": {"image/png": {}}}})
async def journal_qr(journal_id: UUID, ctx: Ctx = VIEW):
    j = await service.get_journal(ctx.db, journal_id)
    payload = f"{ctx.tenant_id}:{j['id']}:{j['journal_no']}"
    url = f"{get_settings().public_base_url.rstrip('/')}/gl/journals/{j['id']}?no={j['journal_no']}&sig={sign(payload)}"
    img = qrcode.make(url, box_size=6, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_name = re.sub(r"[^A-Za-z0-9._-]", "_", j["journal_no"])[:100]
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"Content-Disposition": f'inline; filename="{qr_name}.png"', "Cache-Control": "private, max-age=300"})


@router.get("/trial-balance")
async def trial_balance(ledger_id: UUID, period_id: UUID, format: Literal["json", "csv", "xlsx", "pdf"] = "json",
                        ctx: Ctx = VIEW):
    tb = await service.trial_balance(ctx.db, ledger_id, period_id)
    cols = ["account", "account_type", "currency_code", "begin_balance", "period_dr", "period_cr", "end_balance"]
    fname = re.sub(r"[^A-Za-z0-9._-]", "_", f"trial_balance_{tb['ledger_code']}_{tb['period_name']}")[:120]
    if format == "json":
        return tb
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for it in tb["items"]:
            w.writerow([_csv_safe(it[c]) for c in cols])
        w.writerow(["TOTAL", "", ""] + [tb["totals"][c] for c in cols[3:]])
        # (numbers are written as numbers; every text cell goes through _csv_safe)
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})
    if format == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws.title = "Trial Balance"
        ws.append([f"Trial balance {tb['ledger_code']} {tb['period_name']} ({tb['currency_code']})"])
        ws.append(cols)
        for it in tb["items"]:
            ws.append([_csv_safe(it[c]) if isinstance(it[c], str) else (float(it[c]) if isinstance(it[c], Decimal) else it[c]) for c in cols])
        ws.append(["TOTAL", "", ""] + [float(tb["totals"][c]) for c in cols[3:]])
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'})
    raise AppError(400, "UNSUPPORTED_FORMAT", "PDF export is not available yet; use csv or xlsx")


def _csv_safe(v):
    """Neutralize spreadsheet formula injection in exported text cells."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v
