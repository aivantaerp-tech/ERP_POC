"""General Ledger services (used by the API and by spreadsheet imports)."""
from __future__ import annotations

import calendar as pycal
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.context import Ctx, ctx_audit
from app.core.db import DB, jsonb
from app.core.errors import AppError
from app.platform.flex.service import resolve_account, validate_attributes
from app.platform.workflow import engine

CENT = Decimal("0.01")
EDITABLE = ("DRAFT", "REJECTED")


def q2(v: Decimal | None) -> Decimal:
    return (v or Decimal(0)).quantize(CENT, rounding=ROUND_HALF_UP)


async def next_doc_number(db: DB, code: str, default_prefix: str = "") -> str:
    """Gapless numbering: row lock on fnd.doc_sequence (held until commit)."""
    await db.exec("""INSERT INTO fnd.doc_sequence (tenant_id, code, prefix) VALUES (fnd.current_tenant(), :c, :p)
                     ON CONFLICT (tenant_id, code) DO NOTHING""", c=code, p=default_prefix)
    seq = await db.one("SELECT id, prefix, next_value, pad_length FROM fnd.doc_sequence WHERE code = :c FOR UPDATE", c=code)
    await db.exec("UPDATE fnd.doc_sequence SET next_value = next_value + 1 WHERE id = :id", id=seq["id"])
    return f"{seq['prefix']}{str(seq['next_value']).zfill(seq['pad_length'])}"


# ------------------------------------------------------------------ calendars / periods
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


async def generate_periods(db: DB, calendar_id, fiscal_year: int, start_month: int = 1) -> list[dict]:
    """12 monthly periods; the first starts on (fiscal_year, start_month)."""
    if not 1 <= start_month <= 12 or not 1900 < fiscal_year < 2200:
        raise AppError(422, "VALIDATION_ERROR", "Invalid fiscal_year / start_month")
    out = []
    y, m = fiscal_year, start_month
    for n in range(1, 13):
        start = date(y, m, 1)
        end = date(y, m, pycal.monthrange(y, m)[1])
        name = f"{MONTHS[m - 1]}-{str(y)[-2:]}"
        row = await db.one("""INSERT INTO gl.period (tenant_id, calendar_id, name, fiscal_year, period_num, start_date, end_date)
                              VALUES (fnd.current_tenant(), :c, :n, :fy, :pn, :s, :e)
                              ON CONFLICT (calendar_id, name) DO NOTHING RETURNING *""",
                           c=calendar_id, n=name, fy=fiscal_year, pn=n, s=start, e=end)
        if row:
            out.append(row)
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


async def set_period_status(ctx: Ctx, ledger_id, period_id, status: str) -> dict:
    ledger = await get_visible_ledger(ctx.db, ledger_id)
    period = await ctx.db.one("SELECT * FROM gl.period WHERE id = :p AND calendar_id = :c", p=period_id, c=ledger["calendar_id"])
    if not period:
        raise AppError(404, "NOT_FOUND", "Period not found in this ledger's calendar")
    cur = await ctx.db.val("SELECT status FROM gl.period_status WHERE ledger_id = :l AND period_id = :p FOR UPDATE",
                           l=ledger_id, p=period_id)
    if cur == "PERMANENTLY_CLOSED":
        raise AppError(409, "PERIOD_PERMANENTLY_CLOSED", "Period is permanently closed")
    if status == "CLOSED":
        pending = await ctx.db.val("""SELECT count(*) FROM gl.journal_header WHERE ledger_id = :l AND period_id = :p
                                      AND status IN ('PENDING_APPROVAL','APPROVED')""", l=ledger_id, p=period_id)
        if pending:
            raise AppError(409, "PERIOD_HAS_UNPOSTED", f"{pending} approved/pending journals are not posted yet")
    row = await ctx.db.one("""INSERT INTO gl.period_status (ledger_id, period_id, tenant_id, status, changed_by, changed_at)
                              VALUES (:l, :p, fnd.current_tenant(), :s, :u, now())
                              ON CONFLICT (ledger_id, period_id) DO UPDATE SET status = EXCLUDED.status,
                                 changed_by = EXCLUDED.changed_by, changed_at = now() RETURNING *""",
                           l=ledger_id, p=period_id, s=status, u=ctx.user_id)
    await ctx_audit(ctx, f"PERIOD_{status}", "gl.period_status", period_id, old={"status": cur}, new={"status": status, "ledger_id": str(ledger_id)})
    return {**period, "status": row["status"], "ledger_id": ledger_id}


async def get_ledger(db: DB, ledger_id) -> dict:
    row = await db.one("SELECT * FROM gl.ledger WHERE id = :id", id=ledger_id)
    if not row:
        raise AppError(404, "NOT_FOUND", "Ledger not found")
    return row


async def get_visible_ledger(db: DB, ledger_id) -> dict:
    """gl.ledger has no ledger_access policy: by-id reads must apply data-access security explicitly."""
    ledger = await get_ledger(db, ledger_id)
    if not await db.val("SELECT gl.can_see_ledger(:l)", l=ledger_id):
        raise AppError(403, "LEDGER_ACCESS_DENIED", "No data access to this ledger")
    return ledger


async def ledger_by_code(db: DB, code: str) -> dict | None:
    return await db.one("SELECT * FROM gl.ledger WHERE code = :c", c=code)


async def find_period(db: DB, calendar_id, d: date) -> dict:
    p = await db.one("""SELECT * FROM gl.period WHERE calendar_id = :c AND :d BETWEEN start_date AND end_date
                        AND NOT is_adjusting ORDER BY start_date LIMIT 1""", c=calendar_id, d=d)
    if not p:
        raise AppError(422, "NO_PERIOD", f"No accounting period for {d.isoformat()}")
    return p


# ------------------------------------------------------------------ journals
async def _build_lines(db: DB, ctx_ledger: dict, lines: list[dict], rate: Decimal) -> tuple[list[dict], Decimal, Decimal]:
    built, errors = [], {}
    tdr = tcr = Decimal(0)
    for i, ln in enumerate(lines, start=1):
        try:
            dr, cr = q2(ln.get("entered_dr")), q2(ln.get("entered_cr"))
            if dr < 0 or cr < 0 or (dr == 0) == (cr == 0):
                raise AppError(422, "INVALID_LINE", "exactly one of entered_dr / entered_cr must be > 0")
            cc = await resolve_account(db, ctx_ledger["coa_structure_id"], ln.get("account"), ln.get("ccid"))
            attrs = await validate_attributes(db, "gl.journal_line", None, ln.get("attributes"))
        except AppError as e:
            errors[str(i)] = {"code": e.code, "message": e.message, **({"details": e.details} if e.details else {})}
            continue
        tdr += dr
        tcr += cr
        built.append({"line_no": i, "ccid": cc["id"], "account": cc["concatenated"],
                      "entered_dr": dr or None, "entered_cr": cr or None,
                      "accounted_dr": q2(dr * rate) if dr else None, "accounted_cr": q2(cr * rate) if cr else None,
                      "description": ln.get("description"), "attributes": attrs})
    if errors:
        raise AppError(422, "INVALID_LINES", "One or more journal lines are invalid", {"lines": errors})
    return built, tdr, tcr


async def _insert_lines(db: DB, header_id, built: list[dict]) -> None:
    for b in built:
        await db.exec("""INSERT INTO gl.journal_line (tenant_id, header_id, line_no, ccid, entered_dr, entered_cr,
                            accounted_dr, accounted_cr, description, attributes)
                         VALUES (fnd.current_tenant(), :h, :n, :cc, :edr, :ecr, :adr, :acr, :d, CAST(:a AS jsonb))""",
                      h=header_id, n=b["line_no"], cc=b["ccid"], edr=b["entered_dr"], ecr=b["entered_cr"],
                      adr=b["accounted_dr"], acr=b["accounted_cr"], d=b["description"], a=jsonb(b["attributes"]))


async def _check_ledger_access(db: DB, ledger_id) -> dict:
    ledger = await get_ledger(db, ledger_id)
    if not await db.val("SELECT gl.can_see_ledger(:l)", l=ledger_id):
        raise AppError(403, "LEDGER_ACCESS_DENIED", "No data access to this ledger")
    return ledger


async def create_journal(ctx: Ctx, data: dict, source_code: str = "MANUAL") -> dict:
    db = ctx.db
    ledger = await _check_ledger_access(db, data["ledger_id"])
    acc_date: date = data["accounting_date"]
    period = await find_period(db, ledger["calendar_id"], acc_date)
    currency = (data.get("currency_code") or ledger["currency_code"]).upper()
    rate = Decimal(str(data.get("exchange_rate") or 1))
    if currency == ledger["currency_code"]:
        rate = Decimal(1)
    elif rate <= 0:
        raise AppError(422, "VALIDATION_ERROR", "exchange_rate must be > 0")
    category = data.get("category_code") or "ADJUSTMENT"
    if not await db.val("SELECT 1 FROM gl.journal_category WHERE code = :c", c=category):
        raise AppError(422, "VALIDATION_ERROR", "Unknown category_code", {"fields": {"category_code": "unknown"}})
    if not await db.val("SELECT 1 FROM fnd.currency WHERE code = :c", c=currency):
        raise AppError(422, "VALIDATION_ERROR", "Unknown currency_code", {"fields": {"currency_code": "unknown"}})
    attrs = await validate_attributes(db, "gl.journal_header", category, data.get("attributes"))
    built, tdr, tcr = await _build_lines(db, ledger, data.get("lines") or [], rate)
    journal_no = await next_doc_number(db, "GL_JOURNAL", "JE-")
    hdr = await db.one(
        """INSERT INTO gl.journal_header (tenant_id, ledger_id, period_id, journal_no, name, description, source_code,
              category_code, accounting_date, currency_code, exchange_rate, total_dr, total_cr, attributes,
              reversal_of_id, source_entity_code, source_entity_id, created_by, updated_by)
           VALUES (fnd.current_tenant(), :l, :p, :no, :n, :d, :src, :cat, :ad, :cur, :rate, :tdr, :tcr, CAST(:a AS jsonb),
                   :rev, :sec, :sei, fnd.current_user_id(), fnd.current_user_id()) RETURNING id""",
        l=ledger["id"], p=period["id"], no=journal_no, n=data.get("name") or journal_no, d=data.get("description"),
        src=source_code, cat=category, ad=acc_date, cur=currency, rate=rate, tdr=tdr, tcr=tcr, a=jsonb(attrs),
        rev=data.get("reversal_of_id"), sec=data.get("source_entity_code"), sei=data.get("source_entity_id"))
    await _insert_lines(db, hdr["id"], built)
    j = await get_journal(db, hdr["id"])
    await ctx_audit(ctx, "INSERT", "gl.journal_header", hdr["id"], new={"journal_no": journal_no, "total_dr": tdr, "total_cr": tcr})
    return j


async def get_journal(db: DB, journal_id, lock: bool = False) -> dict:
    j = await db.one(f"""SELECT h.*, p.name AS period_name, l.code AS ledger_code
                         FROM gl.journal_header h JOIN gl.period p ON p.id = h.period_id JOIN gl.ledger l ON l.id = h.ledger_id
                         WHERE h.id = :id {'FOR UPDATE OF h' if lock else ''}""", id=journal_id)
    if not j:
        raise AppError(404, "NOT_FOUND", "Journal not found")
    j["lines"] = await db.all("""SELECT jl.*, cc.concatenated AS account FROM gl.journal_line jl
                                 JOIN fnd.code_combination cc ON cc.id = jl.ccid
                                 WHERE jl.header_id = :id ORDER BY jl.line_no""", id=journal_id)
    return j


async def update_journal(ctx: Ctx, journal_id, data: dict) -> dict:
    db = ctx.db
    j = await get_journal(db, journal_id, lock=True)
    if j["row_version"] != data["row_version"]:
        raise AppError(409, "STALE_ROW", "Journal was changed by someone else", {"current_row_version": j["row_version"]})
    if j["status"] not in EDITABLE:
        raise AppError(409, "JOURNAL_NOT_EDITABLE", f"A {j['status']} journal cannot be edited")
    ledger = await _check_ledger_access(db, j["ledger_id"])
    category = data.get("category_code", j["category_code"])
    acc_date = data.get("accounting_date", j["accounting_date"])
    period = await find_period(db, ledger["calendar_id"], acc_date)
    currency = (data.get("currency_code") or j["currency_code"]).upper()
    rate = Decimal(1) if currency == ledger["currency_code"] else Decimal(str(data.get("exchange_rate") or j["exchange_rate"]))
    attrs = await validate_attributes(db, "gl.journal_header", category,
                                      data["attributes"] if "attributes" in data else j["attributes"])
    tdr, tcr = j["total_dr"], j["total_cr"]
    if data.get("lines") is not None:
        built, tdr, tcr = await _build_lines(db, ledger, data["lines"], rate)
        # lines can only change while the header is DRAFT/REJECTED (trigger-enforced)
        await db.exec("DELETE FROM gl.journal_line WHERE header_id = :id", id=journal_id)
        await _insert_lines(db, journal_id, built)
    await db.exec("""UPDATE gl.journal_header SET name = :n, description = :d, category_code = :cat, accounting_date = :ad,
                        period_id = :p, currency_code = :cur, exchange_rate = :rate, attributes = CAST(:a AS jsonb),
                        total_dr = :tdr, total_cr = :tcr, status = 'DRAFT'
                     WHERE id = :id""",
                  n=data.get("name") or j["name"], d=data.get("description", j["description"]), cat=category,
                  ad=acc_date, p=period["id"], cur=currency, rate=rate, a=jsonb(attrs), tdr=tdr, tcr=tcr, id=journal_id)
    await ctx_audit(ctx, "UPDATE", "gl.journal_header", journal_id,
                    old={"total_dr": j["total_dr"], "total_cr": j["total_cr"], "status": j["status"]},
                    new={"total_dr": tdr, "total_cr": tcr})
    return await get_journal(db, journal_id)


def _check_accounted_balance(j: dict) -> None:
    """Per-line rounding of entered * rate can unbalance the ledger-currency amounts of a foreign-currency
    journal even when the entered amounts balance; balances are posted from accounted amounts."""
    adr = sum((ln["accounted_dr"] or Decimal(0)) for ln in j["lines"])
    acr = sum((ln["accounted_cr"] or Decimal(0)) for ln in j["lines"])
    if adr != acr:
        raise AppError(422, "JOURNAL_UNBALANCED", "Journal is not balanced in the ledger currency (rounding)",
                       {"accounted_dr": str(adr), "accounted_cr": str(acr)})


def _wf_context(j: dict) -> dict[str, Any]:
    return {"journal_no": j["journal_no"], "name": j["name"], "ledger_id": str(j["ledger_id"]),
            "ledger_code": j.get("ledger_code"), "period_name": j.get("period_name"),
            "category_code": j["category_code"], "currency_code": j["currency_code"],
            "total_dr": str(j["total_dr"]), "total_cr": str(j["total_cr"]),
            "created_by": str(j["created_by"]) if j["created_by"] else None,
            "accounting_date": j["accounting_date"].isoformat()}


async def submit_journal(ctx: Ctx, journal_id) -> dict:
    db = ctx.db
    j = await get_journal(db, journal_id, lock=True)
    if j["status"] not in EDITABLE:
        raise AppError(409, "INVALID_STATUS", f"Cannot submit a {j['status']} journal")
    if len(j["lines"]) < 2:
        raise AppError(422, "JOURNAL_INCOMPLETE", "A journal needs at least two lines")
    if j["total_dr"] != j["total_cr"] or j["total_dr"] <= 0:
        raise AppError(422, "JOURNAL_UNBALANCED", "Journal is not balanced",
                       {"total_dr": str(j["total_dr"]), "total_cr": str(j["total_cr"])})
    _check_accounted_balance(j)
    await db.exec("UPDATE gl.journal_header SET status = 'PENDING_APPROVAL' WHERE id = :id", id=journal_id)
    instance = await engine.start(ctx, "gl.journal_header", journal_id, _wf_context(j))
    if instance:
        await db.exec("UPDATE gl.journal_header SET wf_instance_id = :w WHERE id = :id", w=instance["id"], id=journal_id)
    else:
        await db.exec("UPDATE gl.journal_header SET status = 'APPROVED' WHERE id = :id", id=journal_id)
    await ctx_audit(ctx, "SUBMIT", "gl.journal_header", journal_id,
                    new={"workflow_instance_id": str(instance["id"]) if instance else None})
    return await get_journal(db, journal_id)


async def post_journal(ctx: Ctx, journal_id) -> dict:
    db = ctx.db
    j = await get_journal(db, journal_id, lock=True)
    if j["status"] != "APPROVED":
        raise AppError(409, "INVALID_STATUS", f"Only APPROVED journals can be posted (status {j['status']})")
    ledger = await get_ledger(db, j["ledger_id"])
    pstatus = await db.val("SELECT status FROM gl.period_status WHERE ledger_id = :l AND period_id = :p FOR SHARE",
                           l=j["ledger_id"], p=j["period_id"])
    if pstatus != "OPEN":
        raise AppError(409, "PERIOD_NOT_OPEN", f"Period {j['period_name']} is not open for this ledger",
                       {"period_status": pstatus or "NEVER_OPENED"})
    _check_accounted_balance(j)
    agg: dict = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for ln in j["lines"]:
        agg[ln["ccid"]][0] += ln["accounted_dr"] or 0
        agg[ln["ccid"]][1] += ln["accounted_cr"] or 0
    for ccid, (dr, cr) in sorted(agg.items(), key=lambda kv: str(kv[0])):   # stable order avoids deadlocks
        await db.exec("""INSERT INTO gl.balance (tenant_id, ledger_id, ccid, period_id, currency_code, period_dr, period_cr)
                         VALUES (fnd.current_tenant(), :l, :cc, :p, :cur, :dr, :cr)
                         ON CONFLICT (ledger_id, ccid, period_id, currency_code) DO UPDATE
                           SET period_dr = gl.balance.period_dr + EXCLUDED.period_dr,
                               period_cr = gl.balance.period_cr + EXCLUDED.period_cr""",
                      l=j["ledger_id"], cc=ccid, p=j["period_id"], cur=ledger["currency_code"], dr=dr, cr=cr)
    await db.exec("""UPDATE gl.journal_header SET status = 'POSTED', posted_at = now(), posted_by = fnd.current_user_id()
                     WHERE id = :id""", id=journal_id)
    await db.exec("""INSERT INTO fnd.event_outbox (tenant_id, event_code, entity_code, entity_id, payload)
                     VALUES (fnd.current_tenant(), 'gl.journal.posted', 'gl.journal_header', :id, CAST(:p AS jsonb))""",
                  id=journal_id, p=jsonb({**_wf_context(j), "journal_id": str(journal_id), "posted_by": ctx.user_id}))
    await ctx_audit(ctx, "POST", "gl.journal_header", journal_id, new={"journal_no": j["journal_no"]})
    return await get_journal(db, journal_id)


async def reverse_journal(ctx: Ctx, journal_id, accounting_date: date | None) -> dict:
    """Creates the reversing journal (dr/cr swapped), approves it (it negates an approved entry) and posts it.
    The original becomes REVERSED. All in one transaction."""
    db = ctx.db
    j = await get_journal(db, journal_id, lock=True)
    if j["status"] != "POSTED":
        raise AppError(409, "INVALID_STATUS", "Only POSTED journals can be reversed")
    lines = [{"ccid": ln["ccid"], "entered_dr": ln["entered_cr"], "entered_cr": ln["entered_dr"],
              "description": ln["description"], "attributes": ln["attributes"]} for ln in j["lines"]]
    rev = await create_journal(ctx, {
        "ledger_id": j["ledger_id"], "name": f"Reversal of {j['journal_no']}", "description": j["description"],
        "category_code": j["category_code"], "accounting_date": accounting_date or j["accounting_date"],
        "currency_code": j["currency_code"], "exchange_rate": j["exchange_rate"], "attributes": j["attributes"],
        "lines": lines, "reversal_of_id": journal_id}, source_code=j["source_code"])
    await db.exec("UPDATE gl.journal_header SET status = 'APPROVED' WHERE id = :id", id=rev["id"])
    await post_journal(ctx, rev["id"])
    await db.exec("UPDATE gl.journal_header SET status = 'REVERSED' WHERE id = :id", id=journal_id)
    await ctx_audit(ctx, "REVERSE", "gl.journal_header", journal_id, new={"reversal_id": str(rev["id"])})
    return await get_journal(db, rev["id"])


async def trial_balance(db: DB, ledger_id, period_id) -> dict:
    ledger = await get_ledger(db, ledger_id)
    if not await db.val("SELECT gl.can_see_ledger(:l)", l=ledger_id):
        raise AppError(403, "LEDGER_ACCESS_DENIED", "No data access to this ledger")
    period = await db.one("SELECT * FROM gl.period WHERE id = :p AND calendar_id = :c", p=period_id, c=ledger["calendar_id"])
    if not period:
        raise AppError(404, "NOT_FOUND", "Period not found in this ledger's calendar")
    # begin balance = stored begin_balance of this period + activity of all earlier periods (no year-end close yet)
    rows = await db.all("""
        SELECT cc.concatenated AS account, cc.account_type, b.currency_code,
               sum(CASE WHEN p.id = :pid THEN b.begin_balance ELSE b.period_dr - b.period_cr END) AS begin_raw,
               sum(CASE WHEN p.id = :pid THEN b.period_dr ELSE 0 END) AS period_dr,
               sum(CASE WHEN p.id = :pid THEN b.period_cr ELSE 0 END) AS period_cr
        FROM gl.balance b JOIN gl.period p ON p.id = b.period_id
        JOIN fnd.code_combination cc ON cc.id = b.ccid
        WHERE b.ledger_id = :lid AND p.calendar_id = :cal AND p.start_date <= :start
        GROUP BY cc.concatenated, cc.account_type, b.currency_code
        ORDER BY cc.concatenated""", pid=period_id, lid=ledger_id, cal=ledger["calendar_id"], start=period["start_date"])
    items, tot = [], {"begin_balance": Decimal(0), "period_dr": Decimal(0), "period_cr": Decimal(0), "end_balance": Decimal(0)}
    for r in rows:
        begin = r["begin_raw"] or Decimal(0)
        end = begin + r["period_dr"] - r["period_cr"]
        if begin == 0 and r["period_dr"] == 0 and r["period_cr"] == 0:
            continue
        item = {"account": r["account"], "account_type": r["account_type"], "currency_code": r["currency_code"],
                "begin_balance": begin, "period_dr": r["period_dr"], "period_cr": r["period_cr"], "end_balance": end}
        items.append(item)
        for k in tot:
            tot[k] += item[k]
    return {"ledger_id": ledger_id, "ledger_code": ledger["code"], "period_id": period_id, "period_name": period["name"],
            "currency_code": ledger["currency_code"], "items": items, "total": len(items), "totals": tot}
