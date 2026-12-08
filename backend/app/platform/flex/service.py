"""Flexfields: DFF validation and KFF code-combination management."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import regex  # third-party `regex`: same syntax as `re` but supports a match timeout (ReDoS guard)

from app.core.db import DB
from app.core.errors import AppError

REGEX_MAX_LEN = 500          # pattern length limit (definition time)
REGEX_TIMEOUT_S = 0.05       # per-match budget; a pathological pattern fails closed instead of pinning a CPU
REGEX_MAX_INPUT = 4000


def compile_user_regex(rx: str):
    """Validate a user-defined DFF regex at definition time. Raises ValueError with a readable reason."""
    if len(rx) > REGEX_MAX_LEN:
        raise ValueError(f"regex must be at most {REGEX_MAX_LEN} characters")
    try:
        compiled = regex.compile(rx)
    except regex.error as e:
        raise ValueError(str(e)) from e
    # Probe with adversarial-ish inputs: a catastrophic pattern usually blows the budget here already.
    for probe in ("a" * 64 + "!", "0" * 64 + "x", " " * 64 + "\n", "aA0_-. " * 16 + "!"):
        try:
            compiled.fullmatch(probe, timeout=REGEX_TIMEOUT_S)
        except TimeoutError:
            raise ValueError("regex is too expensive to evaluate (possible catastrophic backtracking)")
    return compiled


def regex_fullmatch(rx: str, value: str) -> bool | None:
    """True/False, or None when the pattern is invalid or exceeded the time budget."""
    try:
        return regex.fullmatch(rx, value, timeout=REGEX_TIMEOUT_S) is not None
    except (regex.error, TimeoutError):
        return None

# Physical tables that may hold DFF attributes (whitelist; never interpolate user input)
ATTRIBUTE_TABLES = {
    "fnd.organization": "fnd.organization",
    "gl.journal_header": "gl.journal_header",
    "gl.journal_line": "gl.journal_line",
    "gl.ledger": "gl.ledger",
    "fnd.kff_segment_value": "fnd.kff_segment_value",
}


async def get_fields(db: DB, entity_code: str, context_code: str | None, enabled_only: bool = True) -> list[dict]:
    return await db.all(
        """SELECT f.*, lt.code AS lookup_type_code FROM fnd.flex_field f
           JOIN fnd.flex_entity e ON e.id = f.flex_entity_id
           LEFT JOIN fnd.lookup_type lt ON lt.id = f.lookup_type_id
           WHERE e.entity_code = :e AND (f.context_code = 'GLOBAL' OR f.context_code = :c)
             AND (f.is_enabled OR NOT :eo)
           ORDER BY f.context_code <> 'GLOBAL', f.display_order, f.field_code""",
        e=entity_code, c=context_code or "GLOBAL", eo=enabled_only)


def _coerce(field: dict, value: Any) -> tuple[Any, str | None]:
    t = field["data_type"]
    if t in ("TEXT", "LOOKUP", "REFERENCE"):
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            return None, "must be a string"
        value = str(value)
        if t == "REFERENCE":
            try:
                uuid.UUID(value)
            except ValueError:
                return None, "must be a UUID reference"
        if field["max_length"] and len(value) > field["max_length"]:
            return None, f"must be at most {field['max_length']} characters"
        if field["regex"] and t == "TEXT":
            if len(value) > REGEX_MAX_INPUT:
                return None, "too long"
            ok = regex_fullmatch(field["regex"], value)
            if ok is None:
                return None, "field regex is misconfigured or too expensive to evaluate"
            if not ok:
                return None, "has an invalid format"
        return value, None
    if t == "NUMBER":
        if isinstance(value, bool):
            return None, "must be a number"
        try:
            num = Decimal(str(value))
            if not num.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            return None, "must be a number"
        if field["min_value"] is not None and num < field["min_value"]:
            return None, f"must be >= {field['min_value']}"
        if field["max_value"] is not None and num > field["max_value"]:
            return None, f"must be <= {field['max_value']}"
        return (int(num) if num == num.to_integral_value() and abs(num) < 2**53 else float(num)), None
    if t == "DATE":
        try:
            return date.fromisoformat(str(value)).isoformat(), None
        except ValueError:
            return None, "must be a date (YYYY-MM-DD)"
    if t == "BOOLEAN":
        if isinstance(value, bool):
            return value, None
        if str(value).lower() in ("true", "1", "yes", "y"):
            return True, None
        if str(value).lower() in ("false", "0", "no", "n"):
            return False, None
        return None, "must be true or false"
    return None, "unsupported type"


async def validate_attributes(db: DB, entity_code: str, context_code: str | None,
                              attributes: dict | None, *, raise_error: bool = True) -> dict | tuple[dict, dict]:
    """Validate DFF values against definitions (GLOBAL + context).
    Returns cleaned attributes; raises 422 DFF_INVALID with per-field details."""
    attributes = dict(attributes or {})
    fields = await get_fields(db, entity_code, context_code)
    by_code = {f["field_code"]: f for f in fields}
    errors: dict[str, str] = {}
    cleaned: dict[str, Any] = {}
    for key in attributes:
        if key not in by_code:
            errors[key] = "unknown field"
    for code, f in by_code.items():
        raw = attributes.get(code)
        if raw is None or raw == "":
            if f["default_value"] is not None:
                raw = f["default_value"]
            elif f["is_required"]:
                errors[code] = "is required"
                continue
            else:
                continue
        val, err = _coerce(f, raw)
        if err:
            errors[code] = err
            continue
        if f["data_type"] == "LOOKUP":
            ok = await db.val("""SELECT 1 FROM fnd.lookup_value WHERE lookup_type_id = :lt AND code = :c AND is_enabled
                                 AND (valid_from IS NULL OR valid_from <= current_date)
                                 AND (valid_to IS NULL OR valid_to >= current_date)""", lt=f["lookup_type_id"], c=val)
            if not ok:
                errors[code] = "is not a valid value"
                continue
        cleaned[code] = val
    if errors:
        if raise_error:
            raise AppError(422, "DFF_INVALID", "Invalid extra field values",
                           {"entity_code": entity_code, "context_code": context_code, "fields": errors})
        return cleaned, errors
    return cleaned if raise_error else (cleaned, {})


# ---------------------------------------------------------------- KFF
async def get_structure(db: DB, structure_id) -> dict:
    s = await db.one("SELECT * FROM fnd.kff_structure WHERE id = :id", id=structure_id)
    if not s:
        raise AppError(404, "NOT_FOUND", "KFF structure not found")
    s["segments"] = await db.all("SELECT * FROM fnd.kff_segment WHERE structure_id = :id ORDER BY segment_num",
                                 id=structure_id)
    return s


def _filter_matches(flt: dict, by_code: dict[str, str]) -> bool:
    """{"COMPANY":["01"],"ACCOUNT":{"from":"4000","to":"4999"}} -> all listed segments must match."""
    for seg_code, cond in (flt or {}).items():
        v = by_code.get(seg_code)
        if v is None:
            return False
        if isinstance(cond, list):
            if v not in [str(c) for c in cond]:
                return False
        elif isinstance(cond, dict):
            lo, hi = cond.get("from"), cond.get("to")
            if (lo is not None and v < str(lo)) or (hi is not None and v > str(hi)):
                return False
        elif v != str(cond):
            return False
    return True


async def get_or_create_combination(db: DB, structure_id, segments: list[str]) -> dict:
    """Validate segment values + cross-validation rules, return existing or new fnd.code_combination."""
    s = await get_structure(db, structure_id)
    segs = s["segments"]
    if not isinstance(segments, list) or len(segments) != len(segs):
        raise AppError(422, "KFF_INVALID", f"Expected {len(segs)} segments",
                       {"segments": f"expected {len(segs)} values"})
    segments = [str(v).strip() for v in segments]
    concatenated = s["delimiter"].join(segments)
    existing = await db.one("SELECT * FROM fnd.code_combination WHERE structure_id = :s AND concatenated = :c",
                            s=structure_id, c=concatenated)
    if existing:
        if not existing["is_enabled"]:
            raise AppError(422, "KFF_INVALID", f"Account {concatenated} is disabled")
        return existing
    errors: dict[str, str] = {}
    account_type = None
    for seg, val in zip(segs, segments):
        if not val:
            if seg["is_required"]:
                errors[seg["code"]] = "is required"
            continue
        if len(val) != seg["value_length"]:
            errors[seg["code"]] = f"must be {seg['value_length']} characters"
            continue
        v = await db.one("""SELECT * FROM fnd.kff_segment_value WHERE segment_id = :sid AND value = :v""",
                         sid=seg["id"], v=val)
        if not v:
            errors[seg["code"]] = f"value {val} does not exist"
        elif not v["is_enabled"] or (v["valid_from"] and v["valid_from"] > date.today()) or \
                (v["valid_to"] and v["valid_to"] < date.today()):
            errors[seg["code"]] = f"value {val} is disabled"
        elif not v["allow_posting"] or v["is_summary"]:
            errors[seg["code"]] = f"value {val} does not allow posting"
        elif seg["qualifier"] == "NATURAL_ACCOUNT" or (account_type is None and v["account_type"]):
            account_type = v["account_type"] or account_type
    if errors:
        raise AppError(422, "KFF_INVALID", f"Invalid account {concatenated}", {"segments": errors})
    by_code = {seg["code"]: val for seg, val in zip(segs, segments)}
    rules = await db.all("""SELECT * FROM fnd.kff_cross_validation_rule WHERE structure_id = :s AND is_enabled
                            ORDER BY name""", s=structure_id)
    for r in rules:
        inc = r["include_filter"] or {}
        exc = r["exclude_filter"] or {}
        if not _filter_matches(inc, by_code) or (exc and _filter_matches(exc, by_code)):
            raise AppError(422, "KFF_CROSS_VALIDATION", r["error_message"], {"rule": r["name"], "account": concatenated})
    row = await db.one(
        """INSERT INTO fnd.code_combination (tenant_id, structure_id, concatenated, segments, account_type)
           VALUES (fnd.current_tenant(), :s, :c, :segs, :t)
           ON CONFLICT (structure_id, concatenated) DO NOTHING RETURNING *""",
        s=structure_id, c=concatenated, segs=segments, t=account_type)
    if row is None:  # created concurrently
        row = await db.one("SELECT * FROM fnd.code_combination WHERE structure_id = :s AND concatenated = :c",
                           s=structure_id, c=concatenated)
    return row


async def resolve_account(db: DB, structure_id, account: str | None = None, ccid=None) -> dict:
    """Account given either as concatenated string or ccid."""
    if ccid:
        row = await db.one("SELECT * FROM fnd.code_combination WHERE id = :id AND structure_id = :s",
                           id=ccid, s=structure_id)
        if not row or not row["is_enabled"]:
            raise AppError(422, "KFF_INVALID", "Unknown or disabled account combination", {"ccid": str(ccid)})
        return row
    if not account:
        raise AppError(422, "KFF_INVALID", "account or ccid is required")
    s = await db.one("SELECT delimiter FROM fnd.kff_structure WHERE id = :id", id=structure_id)
    return await get_or_create_combination(db, structure_id, account.split(s["delimiter"]))
