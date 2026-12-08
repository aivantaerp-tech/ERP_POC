#!/usr/bin/env python
"""End-to-end smoke test against a running API (seeded DEMO + ACME tenants).

    ERP_ADMIN_PASSWORD=... ERP_DEMO_PASSWORD=... ERP_ACME_PASSWORD=... python scripts/smoke_test.py [base_url]
"""
import os
import sys

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000") + "/api/v1"
c = httpx.Client(base_url=BASE, timeout=30)


def check(r, status=200):
    if r.status_code != status:
        print("FAILED", r.request.method, r.request.url, r.status_code, r.text)
        sys.exit(1)
    return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else r


def login(tenant, user, pw):
    d = check(c.post("/auth/login", json={"tenant_code": tenant, "username": user, "password": pw}))
    return {"Authorization": f"Bearer {d['access_token']}"}, d


admin, d = login("DEMO", "admin", os.environ["ERP_ADMIN_PASSWORD"])
print("login admin OK, privileges:", len(d["user"]["privileges"]))
me = check(c.get("/auth/me", headers=admin))
print("/auth/me:", me["username"], me["display_name"])
acct, _ = login("DEMO", "gl.accountant", os.environ["ERP_DEMO_PASSWORD"])
mgr, _ = login("DEMO", "gl.manager", os.environ["ERP_DEMO_PASSWORD"])

ledger = check(c.get("/gl/ledgers", headers=acct))["items"][0]
periods = check(c.get(f"/gl/ledgers/{ledger['id']}/periods", headers=acct))["items"]
open_p = next(p for p in periods if p["status"] == "OPEN")
print("ledger", ledger["code"], "open period", open_p["name"])

j = check(c.post("/gl/journals", headers=acct, json={
    "ledger_id": ledger["id"], "name": "Smoke accrual", "category_code": "ACCRUAL",
    "accounting_date": open_p["start_date"], "currency_code": "USD", "attributes": {"reference_no": "SMOKE-1"},
    "lines": [{"account": "01-1000-6100", "entered_dr": "12500.00", "description": "Salaries"},
              {"account": "01-0000-2000", "entered_cr": "12500.00", "description": "Payable"}]}), 201)
print(f"created {j['journal_no']} status={j['status']} dr={j['total_dr']} cr={j['total_cr']}")
j = check(c.post(f"/gl/journals/{j['id']}/submit", headers=acct))
print("submitted ->", j["status"], "wf_instance", j["wf_instance_id"])
assert j["status"] == "PENDING_APPROVAL"

tasks = check(c.get("/wf/tasks/mine", headers=mgr))["items"]
task = next(t for t in tasks if t["entity_id"] == j["id"])
r = c.post(f"/wf/tasks/{task['id']}/approve", headers=acct, json={"comments": "self"})
print("accountant approving (no wf.task.act) ->", r.status_code, r.json()["error"]["code"])
own = check(c.post("/gl/journals", headers=mgr, json={
    "ledger_id": ledger["id"], "name": "Manager own", "accounting_date": open_p["start_date"],
    "lines": [{"account": "01-0000-1000", "entered_dr": 20000}, {"account": "01-0000-3000", "entered_cr": 20000}]}), 201)
check(c.post(f"/gl/journals/{own['id']}/submit", headers=mgr))
own_task = next(t for t in check(c.get("/wf/tasks/mine", headers=mgr))["items"] if t["entity_id"] == own["id"])
r = c.post(f"/wf/tasks/{own_task['id']}/approve", headers=mgr, json={})
print("manager approving own journal ->", r.status_code, r.json()["error"]["code"])
inst = check(c.post(f"/wf/tasks/{task['id']}/approve", headers=mgr, json={"comments": "ok"}))
print("manager approve -> instance", inst["status"])
j = check(c.get(f"/gl/journals/{j['id']}", headers=acct))
print("journal status:", j["status"])
r = c.post(f"/gl/journals/{j['id']}/post", headers=acct)
print("accountant post (no privilege) ->", r.status_code, r.json()["error"]["code"])
j = check(c.post(f"/gl/journals/{j['id']}/post", headers=mgr))
print("posted:", j["status"], j["posted_at"])

tb = check(c.get("/gl/trial-balance", headers=acct, params={"ledger_id": ledger["id"], "period_id": open_p["id"]}))
for it in tb["items"]:
    print(f"  TB {it['account']:<14} dr={it['period_dr']:>10} cr={it['period_cr']:>10} end={it['end_balance']:>10}")
print("  TB totals", tb["totals"])
csv = check(c.get("/gl/trial-balance", headers=acct, params={"ledger_id": ledger["id"], "period_id": open_p["id"], "format": "csv"}))
print("TB csv first line:", csv.text.splitlines()[0])
qr = check(c.get(f"/gl/journals/{j['id']}/qr", headers=acct))
print("QR:", qr.headers["content-type"], len(qr.content), "bytes")

small = check(c.post("/gl/journals", headers=acct, json={
    "ledger_id": ledger["id"], "name": "Small", "accounting_date": open_p["start_date"],
    "lines": [{"account": "01-0000-1000", "entered_dr": 100}, {"account": "01-0000-4000", "entered_cr": 100}]}), 201)
print("small journal submit ->", check(c.post(f"/gl/journals/{small['id']}/submit", headers=acct))["status"])
r = c.post("/gl/journals", headers=acct, json={"ledger_id": ledger["id"], "accounting_date": open_p["start_date"],
                                                "attributes": {"bogus": 1}, "lines": []})
print("bad DFF ->", r.status_code, r.json()["error"]["code"], r.json()["error"]["details"]["fields"])
r = c.post("/gl/journals", headers=acct, json={"ledger_id": ledger["id"], "accounting_date": open_p["start_date"],
                                                "lines": [{"account": "02-2000-4000", "entered_dr": 1}]})
print("cross-validation ->", r.status_code, r.json()["error"]["details"]["lines"]["1"]["code"])

# tenant isolation
acme, _ = login("ACME", "admin", os.environ["ERP_ACME_PASSWORD"])
acme_j = check(c.get("/gl/journals", headers=acme))
print("ACME admin sees journals:", acme_j["total"])
r = c.get(f"/gl/journals/{j['id']}", headers=acme)
print("ACME admin GET DEMO journal ->", r.status_code, r.json()["error"]["code"])
print("SMOKE TEST PASSED")
