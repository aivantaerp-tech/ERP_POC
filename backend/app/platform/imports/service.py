"""Spreadsheet imports: templates, parsing, VALIDATE / LOAD through the same services as the API."""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import zipfile
from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.context import Ctx, ctx_audit
from app.core.db import DB, jsonb
from app.core.errors import AppError, _pg_error

log = logging.getLogger("erp.imports")
MAX_ROWS = 100_000
ATTR_PREFIX = "attr."
# XLSX is a zip: bound what openpyxl may inflate (zip-bomb guard)
XLSX_MAX_UNCOMPRESSED = 200 * 1024 * 1024
XLSX_MAX_RATIO = 200
XLSX_MAX_MEMBERS = 2_000
MAX_COLUMNS = 200


def _check_xlsx_zip(content: bytes) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise AppError(422, "IMPORT_BAD_FILE", "File is not a valid XLSX")
    with zf:
        infos = zf.infolist()
        if len(infos) > XLSX_MAX_MEMBERS:
            raise AppError(422, "IMPORT_BAD_FILE", "XLSX has too many parts")
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if total > XLSX_MAX_UNCOMPRESSED or total / packed > XLSX_MAX_RATIO:
            raise AppError(422, "IMPORT_BAD_FILE", "XLSX expands too much when decompressed (possible zip bomb)")
        if not any(i.filename == "[Content_Types].xml" for i in infos):
            raise AppError(422, "IMPORT_BAD_FILE", "File is not a valid XLSX")


async def get_template(db: DB, code: str) -> dict:
    t = await db.one("SELECT * FROM imp.template WHERE code = :c", c=code)
    if not t:
        raise AppError(404, "NOT_FOUND", "Import template not found")
    return t


async def template_columns(db: DB, template: dict) -> list[dict]:
    cols = list(template["columns"])
    dff = await db.all("""SELECT DISTINCT ON (f.field_code) f.field_code, f.label, f.data_type, f.is_required, f.context_code
                          FROM fnd.flex_field f JOIN fnd.flex_entity e ON e.id = f.flex_entity_id
                          WHERE e.entity_code = :e AND f.is_enabled ORDER BY f.field_code, f.context_code <> 'GLOBAL'""",
                       e=template["target_entity"])
    for f in dff:
        cols.append({"name": ATTR_PREFIX + f["field_code"], "type": f["data_type"], "label": f["label"],
                     "required": f["is_required"] and f["context_code"] == "GLOBAL", "dff": True,
                     "context_code": f["context_code"]})
    return cols


def template_xlsx(template: dict, cols: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = template["code"][:31]
    ws.append([c["name"] for c in cols])
    for i, c in enumerate(cols, start=1):
        ws.cell(row=1, column=i).font = Font(bold=True)
    info = wb.create_sheet("README")
    info.append(["column", "type", "required", "notes"])
    for c in cols:
        info.append([c["name"], c.get("type"), "yes" if c.get("required") else "no",
                     ("DFF field, context " + c["context_code"]) if c.get("dff") else ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def parse_file(content: bytes, filename: str) -> list[dict]:
    name = filename.lower()
    rows: list[dict] = []
    if name.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AppError(422, "IMPORT_BAD_FILE", "CSV must be UTF-8 encoded")
        try:
            reader = csv.DictReader(io.StringIO(text))
            if reader.fieldnames and len(reader.fieldnames) > MAX_COLUMNS:
                raise AppError(422, "IMPORT_BAD_FILE", f"More than {MAX_COLUMNS} columns")
            for r in reader:
                rows.append({(k or "").strip(): (v.strip() if isinstance(v, str) else v) for k, v in r.items() if k})
                if len(rows) > MAX_ROWS:
                    raise AppError(422, "IMPORT_TOO_LARGE", f"More than {MAX_ROWS} rows")
        except csv.Error as e:
            raise AppError(422, "IMPORT_BAD_FILE", f"Malformed CSV: {str(e)[:200]}")
    elif name.endswith(".xlsx"):
        _check_xlsx_zip(content)
        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise AppError(422, "IMPORT_BAD_FILE", "Could not read the XLSX file")
        try:
            ws = wb.worksheets[0]
            it = ws.iter_rows(values_only=True, max_col=MAX_COLUMNS)
            header = next(it, None)
            if not header:
                return []
            keys = [str(h).strip() if h is not None else "" for h in header]
            for vals in it:
                if vals is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in vals):
                    continue
                rows.append({k: (v.strip() if isinstance(v, str) else v) for k, v in zip(keys, vals) if k})
                if len(rows) > MAX_ROWS:
                    raise AppError(422, "IMPORT_TOO_LARGE", f"More than {MAX_ROWS} rows")
        except AppError:
            raise
        except Exception:
            raise AppError(422, "IMPORT_BAD_FILE", "Could not read the XLSX file")
        finally:
            wb.close()
    else:
        raise AppError(422, "IMPORT_BAD_FILE", "Only .xlsx and .csv files are accepted")
    return rows


def _coerce_row(cols: list[dict], row: dict) -> tuple[dict, dict]:
    out, errs = {}, {}
    known = {c["name"] for c in cols} | {"structure_code"}
    for k in row:
        if k not in known:
            errs[k] = "unknown column"
    for c in cols:
        v = row.get(c["name"])
        if v is None or v == "":
            if c.get("required"):
                errs[c["name"]] = "is required"
            continue
        t = c.get("type", "TEXT")
        try:
            if t == "NUMBER":
                v = Decimal(str(v))
                if not v.is_finite():
                    raise InvalidOperation
            elif t == "DATE":
                v = v.date() if isinstance(v, datetime) else v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
            elif t == "BOOLEAN":
                if not isinstance(v, bool):
                    s = str(v).strip().lower()
                    if s not in ("true", "false", "1", "0", "yes", "no", "y", "n"):
                        raise ValueError
                    v = s in ("true", "1", "yes", "y")
            else:
                v = str(v)
        except (ValueError, InvalidOperation):
            errs[c["name"]] = f"must be {t}"
            continue
        out[c["name"]] = v
    if row.get("structure_code"):
        out["structure_code"] = str(row["structure_code"])
    return out, errs


def _attrs(data: dict) -> dict:
    return {k[len(ATTR_PREFIX):]: (str(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v)
            for k, v in data.items() if k.startswith(ATTR_PREFIX)}


# ------------------------------------------------------------------ loaders (reuse API services)
async def _load_account_value(ctx: Ctx, data: dict) -> str:
    from app.platform.flex.router import ValueIn, create_segment_value
    if data.get("structure_code"):
        structs = await ctx.db.all("SELECT id FROM fnd.kff_structure WHERE kff_code = 'GL#' AND code = :c", c=data["structure_code"])
    else:
        structs = await ctx.db.all("SELECT id FROM fnd.kff_structure WHERE kff_code = 'GL#'")
    if len(structs) != 1:
        raise AppError(422, "IMPORT_ROW", "Chart of accounts is ambiguous or missing; add a structure_code column")
    seg = await ctx.db.one("SELECT id FROM fnd.kff_segment WHERE structure_id = :s AND code = :c",
                           s=structs[0]["id"], c=data["segment_code"])
    if not seg:
        raise AppError(422, "IMPORT_ROW", f"Unknown segment {data['segment_code']}", {"segment_code": "unknown"})
    body = ValueIn(value=data["value"], description=data["description"], parent_value=data.get("parent_value"),
                   account_type=data.get("account_type"), allow_posting=data.get("allow_posting", True),
                   attributes=_attrs(data) or None)
    row = await create_segment_value(ctx, seg["id"], body)
    return row["id"]


async def _load_journal(ctx: Ctx, rows: list[dict]) -> str:
    from app.modules.gl import service as gl
    first = rows[0]
    ledger = await gl.ledger_by_code(ctx.db, first["ledger_code"])
    if not ledger:
        raise AppError(422, "IMPORT_ROW", f"Unknown ledger {first['ledger_code']}", {"ledger_code": "unknown"})
    for r in rows[1:]:
        for k in ("ledger_code", "accounting_date", "category_code", "currency_code"):
            if r.get(k) != first.get(k):
                raise AppError(422, "IMPORT_ROW", f"All rows of journal {first['journal_ref']} must share {k}", {k: "differs"})
    data = {"ledger_id": ledger["id"], "name": first["journal_ref"], "description": f"Imported {first['journal_ref']}",
            "category_code": first["category_code"], "accounting_date": first["accounting_date"],
            "currency_code": first["currency_code"], "attributes": _attrs(first) or None,
            "lines": [{"account": r["account"], "entered_dr": r.get("debit"), "entered_cr": r.get("credit"),
                       "description": r.get("line_description")} for r in rows]}
    j = await gl.create_journal(ctx, data, source_code="IMPORT")
    return j["id"]


async def _attempt(ctx: Ctx, fn, validate_only: bool):
    """Run fn inside a SAVEPOINT; VALIDATE mode always rolls back. Returns (entity_id, error_dict)."""
    sp = await ctx.db.conn.begin_nested()
    try:
        result = await fn()
    except AppError as e:
        await sp.rollback()
        err = {"_": e.message}
        for k, v in (e.details or {}).items():
            err[k] = v
        return None, err
    except DBAPIError as e:
        await sp.rollback()
        mapped = _pg_error(e)
        return None, {"_": mapped[2] if mapped else "database error"}
    if validate_only:
        await sp.rollback()
    else:
        await sp.commit()
    return result, None


async def run_job(ctx: Ctx, job_id) -> dict:
    db = ctx.db
    job = await db.one("SELECT * FROM imp.job WHERE id = :id FOR UPDATE", id=job_id)
    template = await get_template(db, job["template_code"])
    ctx.require(template["privilege_code"])
    validate_only = job["mode"] == "VALIDATE"
    await db.exec("UPDATE imp.job SET status = :s WHERE id = :id", s="VALIDATING" if validate_only else "LOADING", id=job_id)
    att = await db.one("SELECT * FROM fnd.attachment WHERE id = :id", id=job["attachment_id"])
    content = read_storage(att["storage_key"])
    rows = parse_file(content, job["file_name"])
    cols = await template_columns(db, template)
    await db.exec("DELETE FROM imp.job_row WHERE job_id = :id", id=job_id)
    results: dict[int, tuple[str, dict | None, str | None]] = {}
    parsed: dict[int, dict] = {}
    for n, raw in enumerate(rows, start=2):   # row 1 = header
        data, errs = _coerce_row(cols, raw)
        parsed[n] = data
        if errs:
            results[n] = ("ERROR", errs, None)
    ok_status = "OK" if validate_only else "LOADED"
    if template["code"] == "GL_ACCOUNT_VALUES":
        for n, data in parsed.items():
            if n in results:
                continue
            eid, err = await _attempt(ctx, lambda d=data: _load_account_value(ctx, d), validate_only)
            results[n] = ("ERROR", err, None) if err else (ok_status, None, eid)
    elif template["code"] == "GL_JOURNALS":
        groups: "OrderedDict[str, list[int]]" = OrderedDict()
        for n, data in parsed.items():
            groups.setdefault(str(data.get("journal_ref") or f"row{n}"), []).append(n)
        for ref, nums in groups.items():
            if any(n in results for n in nums):
                for n in nums:
                    results.setdefault(n, ("ERROR", {"_": f"another row of journal {ref} has errors"}, None))
                continue
            eid, err = await _attempt(ctx, lambda ns=nums: _load_journal(ctx, [parsed[n] for n in ns]), validate_only)
            for n in nums:
                results[n] = ("ERROR", err, None) if err else (ok_status, None, eid)
    else:
        raise AppError(422, "IMPORT_UNSUPPORTED", f"Template {template['code']} has no loader yet")
    for n in sorted(results):
        st, err, eid = results[n]
        await db.exec("""INSERT INTO imp.job_row (job_id, row_no, data, status, errors, created_entity_id)
                         VALUES (:j, :n, CAST(:d AS jsonb), :s, CAST(:e AS jsonb), :eid)""",
                      j=job_id, n=n, d=jsonb(rows[n - 2]), s=st, e=jsonb(err) if err else None, eid=eid)
    errors = sum(1 for v in results.values() if v[0] == "ERROR")
    final = "VALIDATED" if validate_only else "COMPLETED"
    job = await db.one("""UPDATE imp.job SET status = :s, total_rows = :t, ok_rows = :ok, error_rows = :er, finished_at = now()
                          WHERE id = :id RETURNING *""", s=final, t=len(rows), ok=len(rows) - errors, er=errors, id=job_id)
    await ctx_audit(ctx, f"IMPORT_{job['mode']}", "imp.job", job_id, new={"total": len(rows), "errors": errors})
    return job


# ------------------------------------------------------------------ storage (local disk; S3/MinIO later)
def write_storage(tenant_id: str, content: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(content).hexdigest()
    key = f"{tenant_id}/{digest}"
    path = Path(get_settings().storage_dir) / key
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(content)
    return key, digest


def read_storage(key: str) -> bytes:
    base = Path(get_settings().storage_dir).resolve()
    path = (base / key).resolve()
    if base not in path.parents:
        raise AppError(500, "INTERNAL_ERROR", "Invalid storage key")
    return path.read_bytes()
