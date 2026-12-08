#!/usr/bin/env python
"""Seed a demo tenant (idempotent: skips a tenant code that already exists).

    python scripts/seed_demo.py                  # tenant DEMO
    python scripts/seed_demo.py --tenant ACME --name "Acme Corp"

Passwords: ERP_ADMIN_PASSWORD (admin) and ERP_DEMO_PASSWORD (gl.accountant / gl.manager);
when unset, random passwords are generated and printed ONCE.
Runs as the app login role, so it goes through RLS like the API does.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.context import system_tx  # noqa: E402
from app.core.db import DB, dispose_engine, jsonb  # noqa: E402
from app.core.security import generate_password, hash_password  # noqa: E402
from app.modules.gl.service import generate_periods  # noqa: E402

ROLE_PRIVS = {
    "SYSADMIN": None,  # all privileges
    "GL_ACCOUNTANT": ["gl.journal.view", "gl.journal.create", "imp.run"],
    "GL_MANAGER": ["gl.journal.view", "gl.journal.create", "gl.journal.post", "gl.period.manage", "wf.task.act",
                   "gl.all_ledgers", "imp.run", "gl.coa.manage"],
}
SEGMENT_VALUES = {
    "COMPANY": [("01", "Head office", None), ("02", "Subsidiary", None)],
    "COST_CENTER": [("0000", "No cost center", None), ("1000", "Finance", None), ("2000", "Sales", None)],
    "ACCOUNT": [("1000", "Cash", "ASSET"), ("1200", "Accounts receivable", "ASSET"), ("2000", "Accounts payable", "LIABILITY"),
                ("3000", "Share capital", "EQUITY"), ("3900", "Retained earnings", "EQUITY"), ("4000", "Sales revenue", "REVENUE"),
                ("4100", "Service revenue", "REVENUE"), ("5000", "Cost of sales", "EXPENSE"), ("6100", "Salaries", "EXPENSE"),
                ("6200", "Rent", "EXPENSE")],
}


async def _user(db: DB, tenant_id, username, display, email, password, role_codes, must_change=False):
    uid = await db.val("""INSERT INTO sec.app_user (tenant_id, username, email, display_name, password_hash, password_changed_at,
                             must_change_password) VALUES (:t, :u, :e, :d, :h, now(), :m) RETURNING id""",
                       t=tenant_id, u=username, e=email, d=display, h=hash_password(password), m=must_change)
    await db.exec("INSERT INTO sec.password_history (user_id, password_hash) SELECT id, password_hash FROM sec.app_user WHERE id = :id", id=uid)
    for rc in role_codes:
        await db.exec("INSERT INTO sec.user_role (user_id, role_id) SELECT :u, id FROM sec.role WHERE code = :c", u=uid, c=rc)
    return uid


async def seed_tenant(code: str = "DEMO", name: str = "Demo Company", admin_password: str | None = None,
                      demo_password: str | None = None, quiet: bool = False) -> dict:
    out: dict = {"tenant_code": code}
    async with system_tx() as db:
        tid = await db.val("INSERT INTO fnd.tenant (code, name) VALUES (:c, :n) ON CONFLICT (code) DO NOTHING RETURNING id", c=code, n=name)
        if not tid:
            if not quiet:
                print(f"Tenant {code} already exists - nothing to do")
            out["existing"] = True
            return out
        await db.set_context(tid, None, True)
        out["tenant_id"] = str(tid)
        await db.exec("INSERT INTO sec.password_policy (tenant_id) VALUES (:t)", t=tid)
        # roles
        all_privs = [r["code"] for r in await db.all("SELECT code FROM sec.privilege ORDER BY code")]
        for rc, privs in ROLE_PRIVS.items():
            rid = await db.val("""INSERT INTO sec.role (tenant_id, code, name, is_system) VALUES (:t, :c, :n, true) RETURNING id""",
                               t=tid, c=rc, n=rc.replace("_", " ").title())
            for p in (privs if privs is not None else all_privs):
                await db.exec("INSERT INTO sec.role_privilege (role_id, privilege_code) VALUES (:r, :p)", r=rid, p=p)
        # users
        admin_pw = admin_password or os.environ.get("ERP_ADMIN_PASSWORD") or generate_password()
        demo_pw = demo_password or os.environ.get("ERP_DEMO_PASSWORD") or generate_password()
        out["users"] = {}
        out["users"]["admin"] = str(await _user(db, tid, "admin", "System Administrator", f"admin@{code.lower()}.example",
                                                admin_pw, ["SYSADMIN"]))
        await db.set_context(tid, out["users"]["admin"], True)
        out["users"]["gl.accountant"] = str(await _user(db, tid, "gl.accountant", "GL Accountant",
                                                        f"accountant@{code.lower()}.example", demo_pw, ["GL_ACCOUNTANT"]))
        out["users"]["gl.manager"] = str(await _user(db, tid, "gl.manager", "GL Manager", f"manager@{code.lower()}.example",
                                                     demo_pw, ["GL_MANAGER"]))
        out["admin_password"], out["demo_password"] = admin_pw, demo_pw
        # chart of accounts KFF
        sid = await db.val("""INSERT INTO fnd.kff_structure (tenant_id, kff_code, code, name, delimiter)
                              VALUES (:t, 'GL#', 'CORP_COA', 'Corporate chart of accounts', '-') RETURNING id""", t=tid)
        out["coa_structure_id"] = str(sid)
        for num, (seg, length, qual) in enumerate([("COMPANY", 2, "BALANCING"), ("COST_CENTER", 4, "COST_CENTER"),
                                                    ("ACCOUNT", 4, "NATURAL_ACCOUNT")], start=1):
            seg_id = await db.val("""INSERT INTO fnd.kff_segment (tenant_id, structure_id, segment_num, code, name, qualifier, value_length)
                                     VALUES (:t, :s, :n, :c, :nm, :q, :l) RETURNING id""",
                                  t=tid, s=sid, n=num, c=seg, nm=seg.replace("_", " ").title(), q=qual, l=length)
            for val, desc, atype in SEGMENT_VALUES[seg]:
                await db.exec("""INSERT INTO fnd.kff_segment_value (tenant_id, segment_id, value, description, account_type)
                                 VALUES (:t, :s, :v, :d, :a)""", t=tid, s=seg_id, v=val, d=desc, a=atype)
        await db.exec("""INSERT INTO fnd.kff_cross_validation_rule (tenant_id, structure_id, name, include_filter, exclude_filter, error_message)
                         VALUES (:t, :s, 'CO02_NO_SALES_CC', '{}', CAST(:ex AS jsonb), 'Company 02 has no Sales cost center (2000)')""",
                      t=tid, s=sid, ex=jsonb({"COMPANY": ["02"], "COST_CENTER": ["2000"]}))
        # calendar + ledger
        cal = await db.val("INSERT INTO gl.calendar (tenant_id, code, name) VALUES (:t, 'MONTHLY', 'Monthly calendar') RETURNING id", t=tid)
        periods = await generate_periods(db, cal, 2027, 1)
        ledger = await db.val("""INSERT INTO gl.ledger (tenant_id, code, name, coa_structure_id, calendar_id, currency_code)
                                 VALUES (:t, 'US_PRIMARY', 'US primary ledger', :s, :c, 'USD') RETURNING id""", t=tid, s=sid, c=cal)
        out["ledger_id"] = str(ledger)
        today = date.today()
        current = next((p for p in periods if p["start_date"] <= today <= p["end_date"]), periods[0])
        await db.exec("""INSERT INTO gl.period_status (ledger_id, period_id, tenant_id, status, changed_by)
                         VALUES (:l, :p, :t, 'OPEN', :u)""", l=ledger, p=current["id"], t=tid, u=out["users"]["admin"])
        out["open_period"] = {"id": str(current["id"]), "name": current["name"]}
        # accountant sees the ledger through data access (no gl.all_ledgers privilege)
        await db.exec("""INSERT INTO sec.data_access (tenant_id, user_id, scope_type, scope_id) VALUES (:t, :u, 'LEDGER', :l)""",
                      t=tid, u=out["users"]["gl.accountant"], l=ledger)
        await db.exec("INSERT INTO fnd.doc_sequence (tenant_id, code, prefix) VALUES (:t, 'GL_JOURNAL', 'JE-')", t=tid)
        # DFF example on journal header
        await db.exec("""INSERT INTO fnd.flex_field (tenant_id, flex_entity_id, field_code, label, data_type, max_length)
                         SELECT :t, id, 'reference_no', 'External reference', 'TEXT', 30 FROM fnd.flex_entity
                         WHERE entity_code = 'gl.journal_header'""", t=tid)
        # workflow: journals over 10,000 need GL_MANAGER approval
        wf = await db.val("""INSERT INTO wf.definition (tenant_id, code, name, entity_code)
                             VALUES (:t, 'GL_JOURNAL_APPROVAL', 'Journal approval', 'gl.journal_header') RETURNING id""", t=tid)
        await db.exec("""INSERT INTO wf.definition_version (tenant_id, definition_id, version_no, status, condition, graph, activated_at)
                         VALUES (:t, :d, 1, 'ACTIVE', CAST(:c AS jsonb), CAST(:g AS jsonb), now())""",
                      t=tid, d=wf, c=jsonb({"field": "total_dr", "op": ">", "value": 10000}),
                      g=jsonb({"steps": [{"code": "GL_MGR", "type": "APPROVAL", "assignee": {"role": "GL_MANAGER"},
                                          "due_hours": 24}], "on_approve": "next", "on_reject": "end"}))
        # notifications
        for tcode, ch, subj, body in [
            ("WF_TASK_ASSIGNED", "IN_APP", "Approval needed: {{ payload.document.journal_no }}",
             "{{ payload.document.name }} ({{ payload.document.total_dr }} {{ payload.document.currency_code }}) is waiting for your approval."),
            ("WF_TASK_ASSIGNED", "EMAIL", "Approval needed: {{ payload.document.journal_no }}",
             "Hello {{ recipient.display_name }},\n\n{{ payload.document.name }} ({{ payload.document.total_dr }} "
             "{{ payload.document.currency_code }}) is waiting for your approval.\n\n{{ base_url }}/wf/tasks"),
            ("JOURNAL_POSTED", "IN_APP", "Journal {{ payload.journal_no }} posted",
             "Your journal {{ payload.journal_no }} ({{ payload.total_dr }} {{ payload.currency_code }}) was posted."),
        ]:
            await db.exec("""INSERT INTO ntf.template (tenant_id, code, channel_type, subject, body) VALUES (:t, :c, :ch, :s, :b)""",
                          t=tid, c=tcode, ch=ch, s=subj, b=body)
        await db.exec("""INSERT INTO ntf.rule (tenant_id, event_code, template_code, channel_types, recipients)
                         VALUES (:t, 'wf.task.assigned', 'WF_TASK_ASSIGNED', ARRAY['IN_APP','EMAIL'], CAST(:r AS jsonb))""",
                      t=tid, r=jsonb({"field": "assignees"}))
        await db.exec("""INSERT INTO ntf.rule (tenant_id, event_code, template_code, channel_types, recipients)
                         VALUES (:t, 'gl.journal.posted', 'JOURNAL_POSTED', ARRAY['IN_APP'], CAST(:r AS jsonb))""",
                      t=tid, r=jsonb({"field": "created_by"}))
    if not quiet:
        print(f"Seeded tenant {code} ({out['tenant_id']})")
        print(f"  ledger US_PRIMARY, open period {out['open_period']['name']}")
        print(f"  admin         / {out['admin_password']}" + ("" if (admin_password or os.environ.get('ERP_ADMIN_PASSWORD')) else "   (generated, shown once)"))
        print(f"  gl.accountant / {out['demo_password']}")
        print(f"  gl.manager    / {out['demo_password']}" + ("" if (demo_password or os.environ.get('ERP_DEMO_PASSWORD')) else "   (generated, shown once)"))
    return out


async def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", default="DEMO")
    ap.add_argument("--name", default=None)
    a = ap.parse_args()
    try:
        await seed_tenant(a.tenant, a.name or f"{a.tenant.title()} Company")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
