"""General Ledger: validation, posting, balances, reversal, immutability, optimistic locking, numbering, reports."""
from __future__ import annotations

import asyncio
import csv
import io
from decimal import Decimal

import asyncpg
import pytest
from openpyxl import load_workbook

from tests.conftest import journal_body
from tests.helpers import app_sql, err, find_period


@pytest.fixture(scope="module")
async def periods(client, accountant, ledger):
    return (await client.get(f"/gl/ledgers/{ledger['id']}/periods", headers=accountant)).json()["items"]


async def _tb(client, h, ledger, period_id) -> dict:
    r = await client.get("/gl/trial-balance", headers=h, params={"ledger_id": ledger["id"], "period_id": period_id})
    assert r.status_code == 200, r.text
    return {i["account"]: i for i in r.json()["items"]} | {"__totals__": r.json()["totals"]}


def _row(tb, acct):
    return tb.get(acct) or {"begin_balance": 0, "period_dr": 0, "period_cr": 0, "end_balance": 0}


async def _post_new(client, accountant, manager, body) -> dict:
    r = await client.post("/gl/journals", headers=accountant, json=body)
    assert r.status_code == 201, r.text
    j = r.json()
    s = await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    assert s.status_code == 200 and s.json()["status"] == "APPROVED", s.text
    p = await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    assert p.status_code == 200 and p.json()["status"] == "POSTED", p.text
    return p.json()


# ---------------------------------------------------------------- validation
async def test_unbalanced_submit_rejected(client, accountant, ledger):
    body = journal_body(ledger, "100.00")
    body["lines"][1]["entered_cr"] = "99.99"
    j = (await client.post("/gl/journals", headers=accountant, json=body)).json()
    assert j["status"] == "DRAFT" and j["total_dr"] == 100.0 and j["total_cr"] == 99.99
    r = await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    assert r.status_code == 422 and err(r) == "JOURNAL_UNBALANCED"
    assert r.json()["error"]["details"] == {"total_dr": "100.00", "total_cr": "99.99"}
    assert (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()["status"] == "DRAFT"


async def test_incomplete_and_invalid_lines(client, accountant, ledger):
    body = journal_body(ledger, 10)
    body["lines"] = body["lines"][:1]
    j = (await client.post("/gl/journals", headers=accountant, json=body)).json()
    assert err(await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)) == "JOURNAL_INCOMPLETE"
    body = journal_body(ledger, 10)
    body["lines"][0]["entered_cr"] = "10"           # both sides on one line
    body["lines"].append({"account": "01-1000-6100"})  # neither side
    r = await client.post("/gl/journals", headers=accountant, json=body)
    assert err(r) == "INVALID_LINES" and set(r.json()["error"]["details"]["lines"]) == {"1", "3"}
    assert r.json()["error"]["details"]["lines"]["1"]["code"] == "INVALID_LINE"


@pytest.mark.parametrize("patch,code", [
    ({"lines": [{"account": "01-1000-6100", "entered_dr": "1.001"}, {"account": "01-0000-2000", "entered_cr": "1.001"}]}, "VALIDATION_ERROR"),
    ({"lines": [{"account": "01-1000-6100", "entered_dr": "-5"}, {"account": "01-0000-2000", "entered_cr": "-5"}]}, "VALIDATION_ERROR"),
    ({"category_code": "NOPE"}, "VALIDATION_ERROR"),
    ({"currency_code": "XXX"}, "VALIDATION_ERROR"),
    ({"accounting_date": "1999-01-01"}, "NO_PERIOD"),
    ({"exchange_rate": 0, "currency_code": "EUR"}, "VALIDATION_ERROR"),
])
async def test_create_validation(client, accountant, ledger, patch, code):
    r = await client.post("/gl/journals", headers=accountant, json={**journal_body(ledger, 1), **patch})
    assert r.status_code == 422 and err(r) == code, r.text


async def test_foreign_currency_accounted_amounts(client, accountant, ledger):
    r = await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, "100.00", currency_code="EUR", exchange_rate="1.1"))
    assert r.status_code == 201
    ln = r.json()["lines"][0]
    assert ln["entered_dr"] == 100.0 and ln["accounted_dr"] == 110.0
    assert r.json()["currency_code"] == "EUR"


# ---------------------------------------------------------------- periods
async def test_post_rejected_when_period_never_opened(client, accountant, manager, ledger, periods):
    apr = find_period(periods, "APR-27")
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body({**ledger, "open_period": apr}, 10))).json()
    assert j["period_name"] == "APR-27"
    assert (await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)).json()["status"] == "APPROVED"
    r = await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    assert r.status_code == 409 and err(r) == "PERIOD_NOT_OPEN"
    assert r.json()["error"]["details"]["period_status"] == "NEVER_OPENED"


async def test_post_rejected_when_period_closed_and_reopen(client, accountant, manager, ledger, periods):
    mar = find_period(periods, "MAR-27")
    base = f"/gl/ledgers/{ledger['id']}/periods/{mar['id']}"
    assert (await client.post(f"{base}/open", headers=manager)).json()["status"] == "OPEN"
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body({**ledger, "open_period": mar}, 10))).json()
    assert (await client.post(f"{base}/close", headers=manager)).json()["status"] == "CLOSED"
    await client.post(f"/gl/journals/{j['id']}/submit", headers=accountant)
    r = await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    assert r.status_code == 409 and err(r) == "PERIOD_NOT_OPEN" and r.json()["error"]["details"]["period_status"] == "CLOSED"
    # an approved-but-unposted journal blocks closing
    await client.post(f"{base}/open", headers=manager)
    r = await client.post(f"{base}/close", headers=manager)
    assert r.status_code == 409 and err(r) == "PERIOD_HAS_UNPOSTED"
    assert (await client.post(f"/gl/journals/{j['id']}/post", headers=manager)).status_code == 200
    assert (await client.post(f"{base}/close", headers=manager)).status_code == 200
    ps = {p["name"]: p["status"] for p in (await client.get(f"/gl/ledgers/{ledger['id']}/periods", headers=accountant)).json()["items"]}
    assert ps["MAR-27"] == "CLOSED"
    audit = (await client.get("/admin/audit", headers=await _admin(client), params={"entity_id": mar["id"], "action": "PERIOD_CLOSED"})).json()
    assert audit["total"] >= 2


async def _admin(client):
    r = await client.post("/auth/login", json={"tenant_code": "DEMO", "username": "admin", "password": "Admin#Test-Passw0rd"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_period_of_other_calendar_rejected(client, manager, ledger):
    r = await client.post(f"/gl/ledgers/{ledger['id']}/periods/{ledger['id']}/open", headers=manager)
    assert r.status_code == 404


# ---------------------------------------------------------------- posting + balances
async def test_posting_two_journals_updates_balances(client, accountant, manager, ledger, periods):
    exp, eq = "01-2000-6200", "01-2000-3900"
    pid = ledger["open_period"]["id"]
    before = await _tb(client, accountant, ledger, pid)
    j1 = await _post_new(client, accountant, manager, journal_body(ledger, "100.00", dr_account=exp, cr_account=eq))
    j2 = await _post_new(client, accountant, manager, {
        **journal_body(ledger, "0"), "lines": [
            {"account": exp, "entered_dr": "250.50"}, {"account": exp, "entered_dr": "49.50"},
            {"account": eq, "entered_cr": "200.00"}, {"account": "01-2000-1000", "entered_cr": "100.00"}]})
    assert j1["posted_at"] and j2["status"] == "POSTED"
    after = await _tb(client, accountant, ledger, pid)
    d = lambda a, k: Decimal(str(_row(after, a)[k])) - Decimal(str(_row(before, a)[k]))  # noqa: E731
    assert d(exp, "period_dr") == Decimal("400.00") and d(exp, "period_cr") == 0
    assert d(eq, "period_cr") == Decimal("300.00") and d(eq, "period_dr") == 0
    assert d("01-2000-1000", "period_cr") == Decimal("100.00")
    assert d(exp, "end_balance") == Decimal("400.00") and d(eq, "end_balance") == Decimal("-300.00")
    assert after[exp]["account_type"] == "EXPENSE"
    t = after["__totals__"]
    assert t["period_dr"] == t["period_cr"] and t["end_balance"] == 0
    # next period's begin balance carries this period's activity
    nxt = next(p for p in periods if p["start_date"] > ledger["open_period"]["start_date"])
    tb2 = await _tb(client, accountant, ledger, nxt["id"])
    assert tb2[exp]["begin_balance"] == after[exp]["end_balance"] and tb2[exp]["period_dr"] == 0


async def test_balance_rows_in_sql_match_trial_balance(client, accountant, ledger, seeded):
    tb = await _tb(client, accountant, ledger, ledger["open_period"]["id"])
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        rows = await conn.fetch("""SELECT cc.concatenated, b.period_dr, b.period_cr FROM gl.balance b
                                   JOIN fnd.code_combination cc ON cc.id = b.ccid
                                   WHERE b.ledger_id = $1::uuid AND b.period_id = $2::uuid""",
                                ledger["id"], ledger["open_period"]["id"])
        posted = await conn.fetchval("""SELECT coalesce(sum(l.accounted_dr),0) FROM gl.journal_line l JOIN gl.journal_header h
                                        ON h.id = l.header_id WHERE h.ledger_id = $1::uuid AND h.period_id = $2::uuid
                                        AND h.status IN ('POSTED','REVERSED')""", ledger["id"], ledger["open_period"]["id"])
    for r in rows:
        assert Decimal(str(tb[r["concatenated"]]["period_dr"])) == r["period_dr"]
    assert sum(r["period_dr"] for r in rows) == posted


async def test_post_requires_approved_status(client, accountant, manager, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 5))).json()
    r = await client.post(f"/gl/journals/{j['id']}/post", headers=manager)
    assert r.status_code == 409 and err(r) == "INVALID_STATUS"
    r = await client.post(f"/gl/journals/{j['id']}/post", headers=accountant)
    assert r.status_code == 403


async def test_reverse_journal(client, accountant, manager, ledger):
    a, b = "01-2000-5000", "01-2000-1200"
    pid = ledger["open_period"]["id"]
    j = await _post_new(client, accountant, manager, journal_body(ledger, "75.25", dr_account=a, cr_account=b))
    mid = await _tb(client, accountant, ledger, pid)
    r = await client.post(f"/gl/journals/{j['id']}/reverse", headers=manager, json={})
    assert r.status_code == 201, r.text
    rev = r.json()
    assert rev["status"] == "POSTED" and rev["reversal_of_id"] == j["id"] and rev["journal_no"] != j["journal_no"]
    assert [(ln["account"], ln["entered_dr"], ln["entered_cr"]) for ln in rev["lines"]] == [(a, None, 75.25), (b, 75.25, None)]
    assert (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()["status"] == "REVERSED"
    after = await _tb(client, accountant, ledger, pid)
    assert Decimal(str(after[a]["end_balance"])) == Decimal(str(mid[a]["end_balance"])) - Decimal("75.25")
    assert Decimal(str(after[a]["period_cr"])) - Decimal(str(mid[a]["period_cr"])) == Decimal("75.25")
    # cannot reverse twice / cannot reverse a non-posted journal
    assert err(await client.post(f"/gl/journals/{j['id']}/reverse", headers=manager, json={})) == "INVALID_STATUS"
    d = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 1))).json()
    assert err(await client.post(f"/gl/journals/{d['id']}/reverse", headers=manager, json={})) == "INVALID_STATUS"
    assert (await client.post(f"/gl/journals/{j['id']}/reverse", headers=accountant, json={})).status_code == 403


# ---------------------------------------------------------------- immutability
@pytest.fixture(scope="module")
async def posted(client, accountant, manager, ledger):
    return await _post_new(client, accountant, manager, journal_body(ledger, "12.34", name="immutable"))


async def test_posted_journal_cannot_be_edited_via_api(client, accountant, posted):
    r = await client.patch(f"/gl/journals/{posted['id']}", headers=accountant, json={
        "row_version": posted["row_version"], "lines": [{"account": "01-1000-6100", "entered_dr": 1}, {"account": "01-0000-2000", "entered_cr": 1}]})
    assert r.status_code == 409 and err(r) == "JOURNAL_NOT_EDITABLE"
    assert err(await client.post(f"/gl/journals/{posted['id']}/submit", headers=accountant)) == "INVALID_STATUS"


@pytest.mark.parametrize("sql", [
    "UPDATE gl.journal_line SET entered_dr = 999, accounted_dr = 999 WHERE header_id = $1::uuid AND line_no = 1",
    "DELETE FROM gl.journal_line WHERE header_id = $1::uuid",
    """INSERT INTO gl.journal_line (tenant_id, header_id, line_no, ccid, entered_dr, accounted_dr)
       SELECT tenant_id, header_id, 99, ccid, 1, 1 FROM gl.journal_line WHERE header_id = $1::uuid AND line_no = 1""",
    "UPDATE gl.journal_header SET status = 'DRAFT' WHERE id = $1::uuid",
])
async def test_posted_journal_immutable_in_sql(seeded, posted, sql):
    async with app_sql(seeded["DEMO"]["tenant_id"], seeded["DEMO"]["users"]["gl.manager"]) as conn:
        with pytest.raises(asyncpg.PostgresError) as e:
            await conn.execute(sql, posted["id"])
    assert "cannot" in str(e.value).lower()


async def test_draft_lines_are_editable_in_sql(client, accountant, ledger, seeded):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 3))).json()
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        assert await conn.execute("UPDATE gl.journal_line SET description = 'ok' WHERE header_id = $1::uuid", j["id"]) == "UPDATE 2"


async def test_submit_unbalanced_blocked_by_db_trigger(client, accountant, ledger, seeded):
    body = journal_body(ledger, 10)
    body["lines"][1]["entered_cr"] = "9"
    j = (await client.post("/gl/journals", headers=accountant, json=body)).json()
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("UPDATE gl.journal_header SET status = 'POSTED' WHERE id = $1::uuid", j["id"])


async def test_posted_header_amounts_immutable_in_sql(seeded, posted):
    """Regression: a POSTED header is immutable in SQL (was unguarded; fixed by migration 007)."""
    async with app_sql(seeded["DEMO"]["tenant_id"]) as conn:
        with pytest.raises(asyncpg.PostgresError):
            await conn.execute("UPDATE gl.journal_header SET total_dr = 1, total_cr = 1 WHERE id = $1::uuid", posted["id"])


# ---------------------------------------------------------------- optimistic locking
async def test_stale_row_version(client, accountant, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 8))).json()
    r1 = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"row_version": j["row_version"], "name": "first"})
    assert r1.status_code == 200 and r1.json()["row_version"] == j["row_version"] + 1 and r1.json()["name"] == "first"
    r2 = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"row_version": j["row_version"], "name": "second"})
    assert r2.status_code == 409 and err(r2) == "STALE_ROW"
    assert r2.json()["error"]["details"]["current_row_version"] == j["row_version"] + 1
    assert (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()["name"] == "first"
    r = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"name": "no version"})
    assert r.status_code == 422


async def test_concurrent_patches_one_wins(client, accountant, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 8))).json()
    rs = await asyncio.gather(*[client.patch(f"/gl/journals/{j['id']}", headers=accountant,
                                             json={"row_version": j["row_version"], "name": f"n{i}"}) for i in range(5)])
    codes = sorted(r.status_code for r in rs)
    assert codes.count(200) == 1 and codes.count(409) == 4, codes


async def test_patch_replaces_lines_and_totals(client, accountant, ledger):
    j = (await client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 8))).json()
    r = await client.patch(f"/gl/journals/{j['id']}", headers=accountant, json={"row_version": j["row_version"], "lines": [
        {"account": "01-1000-6100", "entered_dr": 3}, {"account": "01-1000-6200", "entered_dr": 4}, {"account": "01-0000-2000", "entered_cr": 7}]})
    assert r.status_code == 200 and len(r.json()["lines"]) == 3 and r.json()["total_dr"] == 7.0 == r.json()["total_cr"]


# ---------------------------------------------------------------- numbering
async def test_journal_numbering_unique_under_concurrency(client, accountant, ledger):
    rs = await asyncio.gather(*[client.post("/gl/journals", headers=accountant, json=journal_body(ledger, 1, name=f"conc{i}"))
                                for i in range(20)])
    assert all(r.status_code == 201 for r in rs), [r.text for r in rs if r.status_code != 201]
    nos = [r.json()["journal_no"] for r in rs]
    assert len(set(nos)) == 20 and all(n.startswith("JE-") for n in nos)
    nums = sorted(int(n[3:]) for n in nos)
    assert nums == list(range(nums[0], nums[0] + 20)), "numbering must be gapless"


# ---------------------------------------------------------------- reports
async def test_trial_balance_csv(client, accountant, ledger, posted):
    r = await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"], "format": "csv"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and ".csv" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["account", "account_type", "currency_code", "begin_balance", "period_dr", "period_cr", "end_balance"]
    assert rows[-1][0] == "TOTAL" and Decimal(rows[-1][4]) == Decimal(rows[-1][5])
    accounts = {x[0] for x in rows[1:-1]}
    assert "01-1000-6100" in accounts
    assert sum(Decimal(x[4]) for x in rows[1:-1]) == Decimal(rows[-1][4])


async def test_trial_balance_xlsx(client, accountant, ledger, posted):
    r = await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"], "format": "xlsx"})
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert "US_PRIMARY" in rows[0][0] and rows[1][0] == "account" and rows[-1][0] == "TOTAL"
    assert rows[-1][4] == pytest.approx(rows[-1][5])
    js = (await client.get("/gl/trial-balance", headers=accountant, params={"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"]})).json()
    assert len(rows) - 3 == js["total"]


async def test_trial_balance_pdf_and_bad_params(client, accountant, ledger):
    p = {"ledger_id": ledger["id"], "period_id": ledger["open_period"]["id"]}
    r = await client.get("/gl/trial-balance", headers=accountant, params={**p, "format": "pdf"})
    assert r.status_code == 400 and err(r) == "UNSUPPORTED_FORMAT"
    r = await client.get("/gl/trial-balance", headers=accountant, params={**p, "format": "exe"})
    assert r.status_code == 422
    r = await client.get("/gl/trial-balance", headers=accountant, params={**p, "period_id": ledger["id"]})
    assert r.status_code == 404


async def test_journal_qr_png(client, accountant, posted):
    r = await client.get(f"/gl/journals/{posted['id']}/qr", headers=accountant)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:8] == b"\x89PNG\r\n\x1a\n"


async def test_journal_list_filters_and_paging(client, accountant, ledger, posted):
    r = await client.get("/gl/journals", headers=accountant, params={"status": "POSTED", "limit": 2})
    b = r.json()
    assert len(b["items"]) <= 2 and b["total"] >= 1 and all(i["status"] == "POSTED" for i in b["items"])
    r = await client.get("/gl/journals", headers=accountant, params={"q": posted["journal_no"]})
    assert [i["id"] for i in r.json()["items"]] == [posted["id"]]
    for bad in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
        assert (await client.get("/gl/journals", headers=accountant, params=bad)).status_code == 422
