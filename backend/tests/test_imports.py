"""Spreadsheet imports: templates (with DFF columns), VALIDATE / LOAD modes, file checks."""
from __future__ import annotations

import io

import pytest
from openpyxl import Workbook, load_workbook

from tests.helpers import err, uniq

HEADER = ["journal_ref", "ledger_code", "accounting_date", "category_code", "currency_code", "account", "debit", "credit",
          "line_description"]


def _csv(rows: list[list], header=HEADER) -> bytes:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode()


async def _upload(client, h, content: bytes, name: str = "f.csv", template: str = "GL_JOURNALS", mode: str = "VALIDATE"):
    return await client.post("/imports", headers=h, data={"template_code": template, "mode": mode}, files={"file": (name, content)})


async def test_template_list_and_columns(client, accountant):
    r = await client.get("/imports/templates", headers=accountant)
    t = {x["code"]: x for x in r.json()["items"]}
    assert t["GL_JOURNALS"]["allowed"] is True and t["GL_ACCOUNT_VALUES"]["allowed"] is False
    names = [c["name"] for c in t["GL_JOURNALS"]["columns"]]
    assert names[:9] == HEADER and "attr.reference_no" in names


async def test_template_download_includes_new_dff_columns(client, flx):
    h = flx["admin"]
    for ctx, code, req in (("GLOBAL", "imp_global", True), ("ACCRUAL", "imp_accrual", True)):
        r = await client.post("/flex/fields", headers=h, json={"entity_code": "gl.journal_header", "context_code": ctx, "field_code": code,
                                                               "label": code, "data_type": "TEXT", "is_required": req})
        assert r.status_code == 201
    r = await client.get("/imports/templates/GL_JOURNALS/file", headers=h)
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    assert 'filename="GL_JOURNALS.xlsx"' in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    header = [c.value for c in wb.worksheets[0][1]]
    assert {"attr.imp_global", "attr.imp_accrual", "attr.reference_no"} <= set(header)
    readme = {row[0]: row for row in wb["README"].iter_rows(values_only=True)}
    assert readme["attr.imp_global"][2] == "yes"                       # GLOBAL required -> required column
    assert readme["attr.imp_accrual"][2] == "no" and "ACCRUAL" in readme["attr.imp_accrual"][3]
    assert (await client.get("/imports/templates/NOPE/file", headers=h)).status_code == 404


async def test_validate_mode_reports_row_errors_and_creates_nothing(client, accountant, ledger):
    d = ledger["open_period"]["start_date"]
    ref = uniq("VAL")
    rows = [
        [f"{ref}A", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-1000", "10", "", "ok"],      # 2  ok journal A
        [f"{ref}A", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-4000", "", "10", "ok"],      # 3
        [f"{ref}B", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-1000", "abc", "", ""],       # 4  bad number
        [f"{ref}B", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-4000", "", "5", ""],         # 5  sibling of a bad row
        [f"{ref}C", "", d, "ACCRUAL", "USD", "01-0000-1000", "5", "", ""],                   # 6  missing required ledger
        [f"{ref}D", "US_PRIMARY", "not-a-date", "ACCRUAL", "USD", "01-0000-1000", "5", "", ""],  # 7 bad date
        [f"{ref}E", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-9999", "5", "", ""],         # 8  unknown account (+ single line)
        [f"{ref}E", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-4000", "", "5", ""],         # 9
        [f"{ref}F", "NOPE", d, "ACCRUAL", "USD", "01-0000-1000", "5", "", ""],               # 10 unknown ledger
    ]
    r = await _upload(client, accountant, _csv(rows))
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "VALIDATED" and job["mode"] == "VALIDATE"
    assert (job["total_rows"], job["ok_rows"], job["error_rows"]) == (9, 2, 7)
    errs = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"status": "ERROR"})).json()["items"]
    by_row = {e["row_no"]: e["errors"] for e in errs}
    assert set(by_row) == {4, 5, 6, 7, 8, 9, 10}
    assert by_row[4] == {"debit": "must be NUMBER"}
    assert "has errors" in by_row[5]["_"]
    assert by_row[6] == {"ledger_code": "is required"}
    assert by_row[7] == {"accounting_date": "must be DATE"}
    assert by_row[8]["lines"]["1"]["code"] == "KFF_INVALID"
    assert by_row[10]["ledger_code"] == "unknown"
    oks = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"status": "OK"})).json()
    assert oks["total"] == 2 and oks["items"][0]["data"]["journal_ref"] == f"{ref}A"
    # validate never creates journals
    assert (await client.get("/gl/journals", headers=accountant, params={"q": ref})).json()["total"] == 0
    assert (await client.get(f"/imports/{job['id']}", headers=accountant)).json()["id"] == job["id"]
    assert job["id"] in {j["id"] for j in (await client.get("/imports", headers=accountant)).json()["items"]}


async def test_load_mode_creates_journals_and_rolls_back_failed_ones(client, accountant, ledger):
    d = ledger["open_period"]["start_date"]
    ref = uniq("LD")
    rows = [
        [f"{ref}1", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-1000", "60.5", "", "a"],
        [f"{ref}1", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-4000", "", "60.5", "b"],
        [f"{ref}2", "US_PRIMARY", d, "ACCRUAL", "USD", "02-2000-1000", "1", "", "cross-validation fails"],
        [f"{ref}2", "US_PRIMARY", d, "ACCRUAL", "USD", "01-0000-4000", "", "1", ""],
    ]
    r = await _upload(client, accountant, _csv(rows), mode="LOAD")
    job = r.json()
    assert job["status"] == "COMPLETED" and (job["ok_rows"], job["error_rows"]) == (2, 2)
    loaded = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"status": "LOADED"})).json()["items"]
    jid = loaded[0]["created_entity_id"]
    assert loaded[0]["created_entity_id"] == loaded[1]["created_entity_id"]
    j = (await client.get(f"/gl/journals/{jid}", headers=accountant)).json()
    assert j["name"] == f"{ref}1" and j["source_code"] == "IMPORT" and j["status"] == "DRAFT" and j["total_dr"] == 60.5
    assert [ln["description"] for ln in j["lines"]] == ["a", "b"]
    found = (await client.get("/gl/journals", headers=accountant, params={"q": ref})).json()
    assert found["total"] == 1     # the cross-validation failure created nothing (savepoint rolled back)


async def test_load_xlsx_with_dff_column(client, accountant, ledger):
    t = await client.get("/imports/templates/GL_JOURNALS/file", headers=accountant)
    header = [c.value for c in load_workbook(io.BytesIO(t.content)).active[1]]
    wb = Workbook()
    ws = wb.active
    ws.append(header)
    ref = uniq("X")
    base = dict.fromkeys(header)
    base.update({"journal_ref": ref, "ledger_code": "US_PRIMARY", "accounting_date": ledger["open_period"]["start_date"],
                 "category_code": "ADJUSTMENT", "currency_code": "USD", "attr.reference_no": "INV-77"})
    ws.append([{**base, "account": "01-0000-1000", "debit": 3}[h] for h in header])
    ws.append([{**base, "account": "01-0000-4000", "credit": 3}[h] for h in header])
    buf = io.BytesIO()
    wb.save(buf)
    job = (await _upload(client, accountant, buf.getvalue(), name="j.xlsx", mode="LOAD")).json()
    assert job["ok_rows"] == 2, job
    j = (await client.get("/gl/journals", headers=accountant, params={"q": ref})).json()["items"][0]
    full = (await client.get(f"/gl/journals/{j['id']}", headers=accountant)).json()
    assert full["attributes"] == {"reference_no": "INV-77"}


async def test_load_account_values_requires_coa_privilege(client, manager):
    v = "7" + uniq("")[:3].translate(str.maketrans("abcdef", "123456"))
    content = _csv([["ACCOUNT", v, "Imported account", "", "EXPENSE", "true"], ["NOPE", "1", "bad seg", "", "", ""]],
                   header=["segment_code", "value", "description", "parent_value", "account_type", "allow_posting"])
    job = (await _upload(client, manager, content, template="GL_ACCOUNT_VALUES", mode="LOAD")).json()
    assert (job["ok_rows"], job["error_rows"]) == (1, 1), job
    led = (await client.get("/gl/ledgers", headers=manager)).json()["items"][0]
    s = (await client.get(f"/flex/kff/structures/{led['coa_structure_id']}", headers=manager)).json()
    acct = next(x for x in s["segments"] if x["code"] == "ACCOUNT")
    vals = (await client.get(f"/flex/kff/segments/{acct['id']}/values", headers=manager, params={"q": v})).json()["items"]
    assert [x["value"] for x in vals] == [v] and vals[0]["account_type"] == "EXPENSE"


async def test_unknown_column_is_a_row_error(client, accountant, ledger):
    content = _csv([["R", "US_PRIMARY", ledger["open_period"]["start_date"], "ACCRUAL", "USD", "01-0000-1000", "1", "", "", "x"]],
                   header=HEADER + ["evil_column"])
    job = (await _upload(client, accountant, content)).json()
    errs = (await client.get(f"/imports/{job['id']}/rows", headers=accountant, params={"status": "ERROR"})).json()["items"]
    assert errs[0]["errors"]["evil_column"] == "unknown column"


async def test_oversize_file_rejected(client, accountant):
    from app.core.config import get_settings
    limit = get_settings().import_max_bytes
    big = _csv([]) + b"x" * (limit + 1)
    r = await _upload(client, accountant, big)
    assert r.status_code == 413 and err(r) == "FILE_TOO_LARGE"


@pytest.mark.parametrize("name,content", [
    ("evil.exe", b"MZ\x90\x00"),
    ("data.txt", b"journal_ref\nA\n"),
    ("no_extension", b"journal_ref\nA\n"),
    ("fake.xlsx", b"journal_ref,ledger_code\nA,B\n"),           # not a zip
    ("zip.xlsx", b"PK\x03\x04garbage-not-a-workbook"),         # zip magic but not an xlsx
    ("../../etc/passwd.csv.exe", b"x"),
])
async def test_wrong_file_type_rejected(client, accountant, name, content):
    r = await _upload(client, accountant, content, name=name)
    assert r.status_code == 422 and err(r) == "IMPORT_BAD_FILE", (name, r.status_code, r.text)


async def test_non_utf8_csv_rejected_cleanly(client, accountant):
    r = await _upload(client, accountant, "journal_ref\nCaf\xe9\n".encode("latin-1"))
    assert r.status_code == 422 and err(r) == "IMPORT_BAD_FILE", (r.status_code, r.text)


async def test_unknown_template_and_bad_mode(client, accountant):
    r = await _upload(client, accountant, b"a\n1\n", template="NOPE")
    assert r.status_code == 404
    r = await _upload(client, accountant, b"a\n1\n", mode="DELETE_ALL")
    assert r.status_code == 422


async def test_empty_file_gives_empty_job(client, accountant):
    job = (await _upload(client, accountant, b"")).json()
    assert job["total_rows"] == 0 and job["status"] == "VALIDATED"


async def test_imported_filename_is_sanitised(client, accountant, ledger):
    r = await _upload(client, accountant, _csv([]), name="..\\..\\x/../evil.csv")
    assert r.status_code == 201
    assert "/" not in r.json()["file_name"] and "\\" not in r.json()["file_name"]
