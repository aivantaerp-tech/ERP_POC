"""Descriptive flexfields (DFF) validation and key flexfields (KFF) combinations. Runs in the throw-away FLX tenant."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.helpers import err, uniq


@pytest.fixture(scope="module")
async def dff(client, flx):
    h = flx["admin"]
    lt = "COLOR"
    assert (await client.post("/lookups", headers=h, json={"code": lt, "name": "Colors"})).status_code == 201
    for code, extra in (("RED", {}), ("BLUE", {}), ("GREEN", {"is_enabled": False}),
                        ("OLD", {"valid_to": (date.today() - timedelta(days=1)).isoformat()})):
        r = await client.post(f"/lookups/{lt}/values", headers=h, json={"code": code, "meaning": code.title(), **extra})
        assert r.status_code == 201, r.text
    defs = [
        ("DEPARTMENT", "txt", {"data_type": "TEXT", "regex": r"^[A-Z]{3}-\d{3}$", "max_length": 7}),
        ("DEPARTMENT", "num", {"data_type": "NUMBER", "min_value": 1, "max_value": 100}),
        ("DEPARTMENT", "dt", {"data_type": "DATE"}),
        ("DEPARTMENT", "flag", {"data_type": "BOOLEAN"}),
        ("DEPARTMENT", "color", {"data_type": "LOOKUP", "lookup_type_code": lt}),
        ("DEPARTMENT", "ref", {"data_type": "REFERENCE", "ref_entity": "fnd.organization"}),
        ("DEPARTMENT", "req", {"data_type": "TEXT", "is_required": True}),
        ("DEPARTMENT", "dflt", {"data_type": "TEXT", "default_value": "D1"}),
        ("BRANCH", "branch_code", {"data_type": "TEXT", "is_required": True}),
        ("GLOBAL", "note", {"data_type": "TEXT", "max_length": 5}),
    ]
    ids = {}
    for ctx, code, extra in defs:
        r = await client.post("/flex/fields", headers=h, json={"entity_code": "fnd.organization", "context_code": ctx,
                                                                "field_code": code, "label": code, **extra})
        assert r.status_code == 201, r.text
        ids[code] = r.json()["id"]
    return ids


async def _org(client, h, org_type: str, attributes: dict | None):
    return await client.post("/orgs", headers=h, json={"org_type": org_type, "code": uniq("O"), "name": "x", "attributes": attributes})


VALID = {"txt": "ABC-123", "num": 42, "dt": "2027-03-01", "flag": True, "color": "RED",
         "ref": "7f1c4d2e-3b9a-4c1d-9e2f-0a1b2c3d4e5f", "req": "x"}


async def test_dff_valid_values_are_stored_and_coerced(client, flx, dff):
    r = await _org(client, flx["admin"], "DEPARTMENT", {**VALID, "num": "42", "flag": "yes"})
    assert r.status_code == 201, r.text
    a = r.json()["attributes"]
    assert a["num"] == 42 and a["flag"] is True and a["dt"] == "2027-03-01" and a["color"] == "RED"
    assert a["dflt"] == "D1"   # default applied


@pytest.mark.parametrize("field,value,fragment", [
    ("txt", "abc-123", "invalid format"),
    ("txt", "ABC-1234", "at most 7"),
    ("txt", 12, "invalid format"),
    ("txt", ["ABC-123"], "must be a string"),
    ("num", "abc", "must be a number"),
    ("num", "NaN", "must be a number"),
    ("num", "Infinity", "must be a number"),
    ("num", True, "must be a number"),
    ("num", 0, ">= 1"),
    ("num", 100.01, "<= 100"),
    ("dt", "2027-13-01", "must be a date"),
    ("dt", "01/03/2027", "must be a date"),
    ("flag", "maybe", "true or false"),
    ("color", "PURPLE", "not a valid value"),
    ("color", "GREEN", "not a valid value"),      # disabled lookup value
    ("color", "OLD", "not a valid value"),        # expired lookup value
    ("ref", "not-a-uuid", "UUID"),
    ("note", "toolong", "at most 5"),             # GLOBAL field also validated in a context
])
async def test_dff_invalid_values(client, flx, dff, field, value, fragment):
    r = await _org(client, flx["admin"], "DEPARTMENT", {**VALID, field: value})
    assert r.status_code == 422 and err(r) == "DFF_INVALID", r.text
    d = r.json()["error"]["details"]
    assert set(d["fields"]) == {field}
    assert fragment in d["fields"][field]
    assert d["entity_code"] == "fnd.organization" and d["context_code"] == "DEPARTMENT"


async def test_dff_required(client, flx, dff):
    body = {k: v for k, v in VALID.items() if k != "req"}
    r = await _org(client, flx["admin"], "DEPARTMENT", body)
    assert err(r) == "DFF_INVALID" and r.json()["error"]["details"]["fields"] == {"req": "is required"}
    r = await _org(client, flx["admin"], "DEPARTMENT", {**VALID, "req": ""})
    assert err(r) == "DFF_INVALID"


async def test_dff_unknown_key_rejected(client, flx, dff):
    r = await _org(client, flx["admin"], "DEPARTMENT", {**VALID, "hacker": "x"})
    assert err(r) == "DFF_INVALID" and r.json()["error"]["details"]["fields"] == {"hacker": "unknown field"}


async def test_dff_multiple_errors_reported_together(client, flx, dff):
    r = await _org(client, flx["admin"], "DEPARTMENT", {"num": 1000, "dt": "x"})
    assert set(r.json()["error"]["details"]["fields"]) == {"num", "dt", "req"}


async def test_dff_context_specific_fields(client, flx, dff):
    h = flx["admin"]
    r = await _org(client, h, "BRANCH", {})
    assert err(r) == "DFF_INVALID" and r.json()["error"]["details"]["fields"] == {"branch_code": "is required"}
    assert (await _org(client, h, "BRANCH", {"branch_code": "B1"})).status_code == 201
    # DEPARTMENT fields are unknown in the BRANCH context and vice versa
    r = await _org(client, h, "BRANCH", {"branch_code": "B1", "txt": "ABC-123"})
    assert r.json()["error"]["details"]["fields"] == {"txt": "unknown field"}
    r = await _org(client, h, "DEPARTMENT", {**VALID, "branch_code": "B1"})
    assert r.json()["error"]["details"]["fields"] == {"branch_code": "unknown field"}
    # a context without fields only gets GLOBAL ones
    assert (await _org(client, h, "LEGAL_ENTITY", None)).status_code == 201
    assert (await _org(client, h, "LEGAL_ENTITY", {"note": "ok"})).status_code == 201


async def test_dff_fields_endpoint_returns_global_plus_context(client, flx, dff, accountant):
    r = await client.get("/flex/fields", headers=flx["accountant"], params={"entity_code": "fnd.organization", "context_code": "BRANCH"})
    codes = [f["field_code"] for f in r.json()["items"]]
    assert codes[0] == "note" and "branch_code" in codes and "txt" not in codes   # GLOBAL first
    r = await client.get("/flex/fields", headers=flx["accountant"], params={"entity_code": "fnd.organization"})
    assert [f["field_code"] for f in r.json()["items"]] == ["note"]
    color = next(f for f in (await client.get("/flex/fields", headers=flx["admin"], params={
        "entity_code": "fnd.organization", "context_code": "DEPARTMENT"})).json()["items"] if f["field_code"] == "color")
    assert color["lookup_type_code"] == "COLOR"
    # DEMO users do not see FLX definitions
    r = await client.get("/flex/fields", headers=accountant, params={"entity_code": "fnd.organization", "context_code": "BRANCH"})
    assert r.json()["items"] == []


async def test_dff_patch_org_validates_attributes(client, flx, dff):
    h = flx["admin"]
    o = (await _org(client, h, "DEPARTMENT", VALID)).json()
    r = await client.patch(f"/orgs/{o['id']}", headers=h, json={"row_version": o["row_version"], "attributes": {**VALID, "num": 500}})
    assert err(r) == "DFF_INVALID"
    r = await client.patch(f"/orgs/{o['id']}", headers=h, json={"row_version": o["row_version"], "attributes": {**VALID, "num": 5}})
    assert r.status_code == 200 and r.json()["attributes"]["num"] == 5


async def test_dff_definition_validation(client, flx, dff):
    h = flx["admin"]
    base = {"entity_code": "fnd.organization", "label": "x"}
    r = await client.post("/flex/fields", headers=h, json={**base, "field_code": "bad_rx", "data_type": "TEXT", "regex": "(["})
    assert r.status_code == 422
    r = await client.post("/flex/fields", headers=h, json={**base, "field_code": "lk", "data_type": "LOOKUP"})
    assert r.status_code == 422
    r = await client.post("/flex/fields", headers=h, json={**base, "field_code": "lk2", "data_type": "LOOKUP", "lookup_type_code": "NOPE"})
    assert r.status_code == 422
    r = await client.post("/flex/fields", headers=h, json={**base, "field_code": "Bad-Code", "data_type": "TEXT"})
    assert r.status_code == 422
    r = await client.post("/flex/fields", headers=h, json={**base, "entity_code": "nope", "field_code": "x", "data_type": "TEXT"})
    assert r.status_code == 422
    r = await client.post("/flex/fields", headers=h, json={**base, "field_code": "note", "data_type": "TEXT"})
    assert r.status_code == 409 and err(r) == "DUPLICATE"


async def test_dff_disable_and_delete(client, flx, dff):
    h = flx["admin"]
    # field in use -> DELETE only disables it
    f1 = (await client.post("/flex/fields", headers=h, json={"entity_code": "fnd.organization", "context_code": "BUSINESS_UNIT",
                                                             "field_code": "used", "label": "u", "data_type": "TEXT"})).json()
    assert (await _org(client, h, "BUSINESS_UNIT", {"used": "v"})).status_code == 201
    assert (await client.delete(f"/flex/fields/{f1['id']}", headers=h)).status_code == 204
    allf = (await client.get("/flex/fields", headers=h, params={"entity_code": "fnd.organization", "context_code": "BUSINESS_UNIT",
                                                                "include_disabled": True})).json()["items"]
    assert next(f for f in allf if f["id"] == f1["id"])["is_enabled"] is False
    enabled = (await client.get("/flex/fields", headers=h, params={"entity_code": "fnd.organization", "context_code": "BUSINESS_UNIT"})).json()["items"]
    assert f1["id"] not in {f["id"] for f in enabled}
    # unused -> really deleted
    f2 = (await client.post("/flex/fields", headers=h, json={"entity_code": "fnd.organization", "context_code": "BUSINESS_UNIT",
                                                             "field_code": "unused", "label": "u", "data_type": "TEXT", "is_required": True})).json()
    assert err(await _org(client, h, "BUSINESS_UNIT", {})) == "DFF_INVALID"
    assert (await client.delete(f"/flex/fields/{f2['id']}", headers=h)).status_code == 204
    assert (await client.patch(f"/flex/fields/{f2['id']}", headers=h, json={"label": "x"})).status_code == 404
    assert (await _org(client, h, "BUSINESS_UNIT", {})).status_code == 201


async def test_dff_patch_required_takes_effect(client, flx, dff):
    h = flx["admin"]
    f = (await client.post("/flex/fields", headers=h, json={"entity_code": "fnd.organization", "context_code": "OPERATING_UNIT",
                                                            "field_code": "ou", "label": "ou", "data_type": "NUMBER"})).json()
    assert (await _org(client, h, "OPERATING_UNIT", {})).status_code == 201
    assert (await client.patch(f"/flex/fields/{f['id']}", headers=h, json={"is_required": True})).status_code == 200
    assert err(await _org(client, h, "OPERATING_UNIT", {})) == "DFF_INVALID"


# ---------------------------------------------------------------- DFF on journals (header context = category)
@pytest.fixture(scope="module")
async def flx_ledger(client, flx):
    h = flx["accountant"]
    led = (await client.get("/gl/ledgers", headers=h)).json()["items"][0]
    periods = (await client.get(f"/gl/ledgers/{led['id']}/periods", headers=h)).json()["items"]
    led["open_period"] = next(p for p in periods if p["status"] == "OPEN")
    return led


def _jbody(led, lines, **kw):
    return {"ledger_id": led["id"], "accounting_date": led["open_period"]["start_date"], "lines": lines, **kw}


async def test_dff_journal_header_context_and_line(client, flx, flx_ledger):
    h = flx["admin"]
    r = await client.post("/flex/fields", headers=h, json={"entity_code": "gl.journal_header", "context_code": "PAYROLL",
                                                           "field_code": "payroll_run", "label": "Run", "data_type": "NUMBER",
                                                           "is_required": True})
    assert r.status_code == 201
    r = await client.post("/flex/fields", headers=h, json={"entity_code": "gl.journal_line", "field_code": "project",
                                                           "label": "Project", "data_type": "TEXT", "regex": r"^P\d+$"})
    assert r.status_code == 201
    lines = [{"account": "01-1000-6100", "entered_dr": 5}, {"account": "01-0000-1000", "entered_cr": 5}]
    acc = flx["accountant"]
    r = await client.post("/gl/journals", headers=acc, json=_jbody(flx_ledger, lines, category_code="PAYROLL"))
    assert err(r) == "DFF_INVALID" and r.json()["error"]["details"]["fields"] == {"payroll_run": "is required"}
    r = await client.post("/gl/journals", headers=acc, json=_jbody(flx_ledger, lines, category_code="ADJUSTMENT"))
    assert r.status_code == 201
    r = await client.post("/gl/journals", headers=acc, json=_jbody(flx_ledger, lines, category_code="PAYROLL",
                                                                   attributes={"payroll_run": "7", "reference_no": "R1"}))
    assert r.status_code == 201 and r.json()["attributes"] == {"payroll_run": 7, "reference_no": "R1"}
    bad_lines = [{"account": "01-1000-6100", "entered_dr": 5, "attributes": {"project": "X1"}},
                 {"account": "01-0000-1000", "entered_cr": 5, "attributes": {"project": "P1"}}]
    r = await client.post("/gl/journals", headers=acc, json=_jbody(flx_ledger, bad_lines))
    assert err(r) == "INVALID_LINES"
    ln = r.json()["error"]["details"]["lines"]
    assert list(ln) == ["1"] and ln["1"]["code"] == "DFF_INVALID" and "project" in ln["1"]["details"]["fields"]


# ---------------------------------------------------------------- KFF
@pytest.fixture(scope="module")
async def coa(client, flx):
    s = (await client.get(f"/flex/kff/structures/{flx['coa_structure_id']}", headers=flx["admin"])).json()
    s["seg"] = {x["code"]: x["id"] for x in s["segments"]}
    return s


async def _combo(client, h, sid, segs):
    return await client.post(f"/flex/kff/structures/{sid}/combinations", headers=h, json={"segments": segs})


async def test_kff_structure_listing_includes_segments(client, flx, coa):
    items = (await client.get("/flex/kff/structures", headers=flx["accountant"])).json()["items"]
    s = next(i for i in items if i["id"] == coa["id"])
    assert [x["code"] for x in s["segments"]] == ["COMPANY", "COST_CENTER", "ACCOUNT"]


async def test_kff_combination_create_and_reuse(client, flx, coa):
    r = await _combo(client, flx["manager"], coa["id"], ["01", "1000", "1200"])
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["concatenated"] == "01-1000-1200" and c["account_type"] == "ASSET" and c["segments"] == ["01", "1000", "1200"]
    again = await _combo(client, flx["admin"], coa["id"], [" 01", "1000 ", "1200"])
    assert again.json()["id"] == c["id"]


@pytest.mark.parametrize("segs,where", [
    (["01", "1000"], "segments"),
    (["01", "1000", "9999"], "ACCOUNT"),
    (["1", "1000", "1000"], "COMPANY"),
    (["01", "", "1000"], "COST_CENTER"),
])
async def test_kff_invalid_segments(client, flx, coa, segs, where):
    r = await _combo(client, flx["admin"], coa["id"], segs)
    assert r.status_code == 422 and err(r) == "KFF_INVALID"
    assert where in r.json()["error"]["details"]["segments"] or where == "segments"


async def test_kff_disabled_and_not_yet_valid_values(client, flx, coa):
    h = flx["admin"]
    acct = coa["seg"]["ACCOUNT"]
    assert (await client.post(f"/flex/kff/segments/{acct}/values", headers=h,
                              json={"value": "7100", "description": "disabled", "is_enabled": False})).status_code == 201
    future = (date.today() + timedelta(days=30)).isoformat()
    assert (await client.post(f"/flex/kff/segments/{acct}/values", headers=h,
                              json={"value": "7200", "description": "future", "valid_from": future})).status_code == 201
    for v in ("7100", "7200"):
        r = await _combo(client, h, coa["id"], ["01", "1000", v])
        assert err(r) == "KFF_INVALID" and "disabled" in r.json()["error"]["details"]["segments"]["ACCOUNT"]


async def test_kff_summary_value_does_not_allow_posting(client, flx, coa, flx_ledger):
    h = flx["admin"]
    acct = coa["seg"]["ACCOUNT"]
    r = await client.post(f"/flex/kff/segments/{acct}/values", headers=h,
                          json={"value": "6000", "description": "Opex (parent)", "is_summary": True, "account_type": "EXPENSE"})
    assert r.status_code == 201 and r.json()["allow_posting"] is False
    r = await client.post(f"/flex/kff/segments/{acct}/values", headers=h,
                          json={"value": "6300", "description": "no posting", "allow_posting": False})
    assert r.status_code == 201
    for v in ("6000", "6300"):
        r = await _combo(client, h, coa["id"], ["01", "1000", v])
        assert err(r) == "KFF_INVALID" and "posting" in r.json()["error"]["details"]["segments"]["ACCOUNT"]
    r = await client.post("/gl/journals", headers=flx["accountant"], json=_jbody(
        flx_ledger, [{"account": "01-1000-6000", "entered_dr": 1}, {"account": "01-0000-1000", "entered_cr": 1}]))
    assert err(r) == "INVALID_LINES" and r.json()["error"]["details"]["lines"]["1"]["code"] == "KFF_INVALID"


async def test_kff_value_length_and_duplicates(client, flx, coa):
    h = flx["admin"]
    r = await client.post(f"/flex/kff/segments/{coa['seg']['ACCOUNT']}/values", headers=h, json={"value": "123", "description": "x"})
    assert r.status_code == 422
    r = await client.post(f"/flex/kff/segments/{coa['seg']['ACCOUNT']}/values", headers=h, json={"value": "1000", "description": "dup"})
    assert r.status_code == 409


async def test_kff_cross_validation_rules(client, flx, coa, flx_ledger):
    h = flx["admin"]
    r = await _combo(client, h, coa["id"], ["02", "2000", "1000"])     # seeded rule
    assert r.status_code == 422 and err(r) == "KFF_CROSS_VALIDATION"
    assert r.json()["error"]["details"]["rule"] == "CO02_NO_SALES_CC"
    assert (await _combo(client, h, coa["id"], ["02", "1000", "1000"])).status_code == 200
    # new rule with a range filter
    r = await client.post(f"/flex/kff/structures/{coa['id']}/cross-validation-rules", headers=h, json={
        "name": "ZZ_NO_COGS_HO", "exclude_filter": {"COMPANY": ["01"], "ACCOUNT": {"from": "5000", "to": "5999"}},
        "error_message": "Head office cannot book cost of sales"})
    assert r.status_code == 201
    r = await _combo(client, h, coa["id"], ["01", "0000", "5000"])
    assert err(r) == "KFF_CROSS_VALIDATION" and r.json()["error"]["message"] == "Head office cannot book cost of sales"
    assert (await _combo(client, h, coa["id"], ["02", "0000", "5000"])).status_code == 200
    rules = (await client.get(f"/flex/kff/structures/{coa['id']}/cross-validation-rules", headers=h)).json()["items"]
    assert {"CO02_NO_SALES_CC", "ZZ_NO_COGS_HO"} <= {x["name"] for x in rules}
    # enforced on journal lines too
    r = await client.post("/gl/journals", headers=flx["accountant"], json=_jbody(
        flx_ledger, [{"account": "01-0000-1000", "entered_dr": 1}, {"account": "02-2000-4000", "entered_cr": 1}]))
    assert err(r) == "INVALID_LINES"
    assert r.json()["error"]["details"]["lines"]["2"]["code"] == "KFF_CROSS_VALIDATION"


async def test_kff_include_filter(client, flx):
    h = flx["admin"]
    s = (await client.post("/flex/kff/structures", headers=h, json={"code": uniq("ST"), "name": "s", "delimiter": "."})).json()
    for n, code in ((1, "CO"), (2, "ACC")):
        r = await client.post(f"/flex/kff/structures/{s['id']}/segments", headers=h, json={"segment_num": n, "code": code, "name": code, "value_length": 2})
        assert r.status_code == 201, r.text
    s = (await client.get(f"/flex/kff/structures/{s['id']}", headers=h)).json()
    for seg in s["segments"]:
        for v in ("10", "20"):
            await client.post(f"/flex/kff/segments/{seg['id']}/values", headers=h, json={"value": v, "description": v})
    await client.post(f"/flex/kff/structures/{s['id']}/cross-validation-rules", headers=h, json={
        "name": "ONLY_CO10", "include_filter": {"CO": ["10"]}, "error_message": "only company 10"})
    assert (await _combo(client, h, s["id"], ["10", "20"])).json()["concatenated"] == "10.20"
    assert err(await _combo(client, h, s["id"], ["20", "20"])) == "KFF_CROSS_VALIDATION"
    # structure frozen once a combination exists
    r = await client.post(f"/flex/kff/structures/{s['id']}/segments", headers=h, json={"segment_num": 3, "code": "X", "name": "x", "value_length": 2})
    assert r.status_code == 409 and err(r) == "STRUCTURE_FROZEN"


async def test_kff_value_privileges(client, flx, coa):
    r = await client.post(f"/flex/kff/segments/{coa['seg']['ACCOUNT']}/values", headers=flx["accountant"], json={"value": "8100", "description": "x"})
    assert r.status_code == 403
    r = await client.post(f"/flex/kff/segments/{coa['seg']['ACCOUNT']}/values", headers=flx["manager"], json={"value": "8100", "description": "x"})
    assert r.status_code == 201   # gl.coa.manage
    vals = (await client.get(f"/flex/kff/segments/{coa['seg']['ACCOUNT']}/values", headers=flx["accountant"], params={"q": "81"})).json()
    assert [v["value"] for v in vals["items"]] == ["8100"]
