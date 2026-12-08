from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import Field

from app.core.context import Ctx, CtxDep, ctx_audit, paging, require_any_privilege, require_privilege
from app.core.crud import list_page
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.schemas import Strict
from app.platform.flex import service

router = APIRouter(prefix="/flex", tags=["flexfields"])
MANAGE = require_privilege("fnd.flex.manage")
COA = require_any_privilege("gl.coa.manage", "fnd.flex.manage")


@router.get("/entities")
async def entities(ctx: Ctx = CtxDep):
    rows = await ctx.db.all("SELECT id, entity_code, table_name, context_column, description FROM fnd.flex_entity ORDER BY entity_code")
    return {"items": rows, "total": len(rows)}


@router.get("/fields")
async def fields(entity_code: str, context_code: str | None = None, include_disabled: bool = False, ctx: Ctx = CtxDep):
    rows = await service.get_fields(ctx.db, entity_code, context_code, enabled_only=not include_disabled)
    return {"items": rows, "total": len(rows)}


class FieldIn(Strict):
    entity_code: str
    context_code: str = "GLOBAL"
    field_code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    label: str = Field(min_length=1, max_length=200)
    data_type: Literal["TEXT", "NUMBER", "DATE", "BOOLEAN", "LOOKUP", "REFERENCE"]
    lookup_type_code: str | None = None
    ref_entity: str | None = None
    is_required: bool = False
    max_length: int | None = Field(default=None, ge=1, le=4000)
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    regex: str | None = Field(default=None, max_length=500)
    default_value: str | None = None
    display_order: int = 0
    is_enabled: bool = True
    is_searchable: bool = False


class FieldPatch(Strict):
    label: str | None = None
    is_required: bool | None = None
    max_length: int | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    regex: str | None = Field(default=None, max_length=500)
    default_value: str | None = None
    display_order: int | None = None
    is_enabled: bool | None = None


def _check_regex(rx: str | None):
    if rx:
        try:
            service.compile_user_regex(rx)
        except ValueError as e:
            raise AppError(422, "VALIDATION_ERROR", "Invalid regex", {"fields": {"regex": str(e)[:300]}})


@router.post("/fields", status_code=201)
async def create_field(body: FieldIn, ctx: Ctx = MANAGE):
    ent = await ctx.db.one("SELECT id FROM fnd.flex_entity WHERE entity_code = :e", e=body.entity_code)
    if not ent:
        raise AppError(422, "VALIDATION_ERROR", "Unknown entity_code", {"fields": {"entity_code": "unknown"}})
    _check_regex(body.regex)
    lt_id = None
    if body.data_type == "LOOKUP":
        if not body.lookup_type_code:
            raise AppError(422, "VALIDATION_ERROR", "lookup_type_code required for LOOKUP fields")
        lt_id = await ctx.db.val("SELECT id FROM fnd.lookup_type WHERE code = :c", c=body.lookup_type_code)
        if not lt_id:
            raise AppError(422, "VALIDATION_ERROR", "Unknown lookup type", {"fields": {"lookup_type_code": "unknown"}})
    row = await ctx.db.one(
        """INSERT INTO fnd.flex_field (tenant_id, flex_entity_id, context_code, field_code, label, data_type,
              lookup_type_id, ref_entity, is_required, max_length, min_value, max_value, regex, default_value,
              display_order, is_enabled, is_searchable, created_by)
           VALUES (fnd.current_tenant(), :ent, :ctxc, :fc, :label, :dt, :lt, :ref, :req, :ml, :mn, :mx, :rx, :dv,
                   :do, :en, :se, fnd.current_user_id()) RETURNING *""",
        ent=ent["id"], ctxc=body.context_code, fc=body.field_code, label=body.label, dt=body.data_type, lt=lt_id,
        ref=body.ref_entity, req=body.is_required, ml=body.max_length, mn=body.min_value, mx=body.max_value,
        rx=body.regex, dv=body.default_value, do=body.display_order, en=body.is_enabled, se=body.is_searchable)
    await ctx_audit(ctx, "INSERT", "fnd.flex_field", row["id"], new=body.model_dump(mode="json"))
    return row


@router.patch("/fields/{field_id}")
async def patch_field(field_id: UUID, body: FieldPatch, ctx: Ctx = MANAGE):
    data = body.model_dump(exclude_unset=True)
    _check_regex(data.get("regex"))
    old = await ctx.db.one("SELECT * FROM fnd.flex_field WHERE id = :id", id=field_id)
    if not old:
        raise AppError(404, "NOT_FOUND", "Field not found")
    if not data:
        return old
    sets = ", ".join(f"{k} = :{k}" for k in data)   # keys come from the pydantic model, not user input
    row = await ctx.db.one(f"UPDATE fnd.flex_field SET {sets} WHERE id = :id RETURNING *", **data, id=field_id)
    await ctx_audit(ctx, "UPDATE", "fnd.flex_field", field_id, old={k: old[k] for k in data}, new=body.model_dump(mode="json", exclude_unset=True))
    return row


@router.delete("/fields/{field_id}", status_code=204)
async def delete_field(field_id: UUID, ctx: Ctx = MANAGE):
    f = await ctx.db.one("""SELECT f.*, e.entity_code FROM fnd.flex_field f JOIN fnd.flex_entity e ON e.id = f.flex_entity_id
                            WHERE f.id = :id""", id=field_id)
    if not f:
        raise AppError(404, "NOT_FOUND", "Field not found")
    table = service.ATTRIBUTE_TABLES.get(f["entity_code"])
    in_use = False
    if table:
        in_use = bool(await ctx.db.val(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE attributes ? :k)", k=f["field_code"]))
    if in_use:
        await ctx.db.exec("UPDATE fnd.flex_field SET is_enabled = false WHERE id = :id", id=field_id)
        await ctx_audit(ctx, "DISABLE", "fnd.flex_field", field_id)
    else:
        await ctx.db.exec("DELETE FROM fnd.flex_field WHERE id = :id", id=field_id)
        await ctx_audit(ctx, "DELETE", "fnd.flex_field", field_id, old={"field_code": f["field_code"]})
    return Response(status_code=204)


# ------------------------------------------------------------------ KFF
class StructureIn(Strict):
    kff_code: str = "GL#"
    code: str = Field(min_length=1, max_length=50)
    name: str
    delimiter: str = Field(default="-", min_length=1, max_length=1)


class SegmentIn(Strict):
    segment_num: int = Field(ge=1, le=30)
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,29}$")
    name: str
    qualifier: Literal["BALANCING", "NATURAL_ACCOUNT", "COST_CENTER"] | None = None
    value_length: int = Field(ge=1, le=25)
    is_required: bool = True


class ValueIn(Strict):
    value: str = Field(min_length=1, max_length=25)
    description: str
    parent_value: str | None = None
    is_summary: bool = False
    account_type: Literal["ASSET", "LIABILITY", "EQUITY", "REVENUE", "EXPENSE"] | None = None
    allow_posting: bool = True
    is_enabled: bool = True
    valid_from: date | None = None
    valid_to: date | None = None
    attributes: dict | None = None


class CombinationIn(Strict):
    segments: list[str]


class CvrIn(Strict):
    name: str
    include_filter: dict = {}
    exclude_filter: dict = {}
    error_message: str
    is_enabled: bool = True


@router.get("/kff/structures")
async def list_structures(kff_code: str | None = None, pg=Depends(paging), ctx: Ctx = CtxDep):
    res = await list_page(ctx.db, "SELECT * FROM fnd.kff_structure WHERE (CAST(:k AS text) IS NULL OR kff_code = :k)",
                          {"k": kff_code}, *pg, "code")
    for s in res["items"]:
        s["segments"] = await ctx.db.all("SELECT * FROM fnd.kff_segment WHERE structure_id = :id ORDER BY segment_num", id=s["id"])
    return res


@router.get("/kff/structures/{structure_id}")
async def get_structure(structure_id: UUID, ctx: Ctx = CtxDep):
    return await service.get_structure(ctx.db, structure_id)


@router.post("/kff/structures", status_code=201)
async def create_structure(body: StructureIn, ctx: Ctx = MANAGE):
    row = await ctx.db.one("""INSERT INTO fnd.kff_structure (tenant_id, kff_code, code, name, delimiter)
                              VALUES (fnd.current_tenant(), :k, :c, :n, :d) RETURNING *""",
                           k=body.kff_code, c=body.code, n=body.name, d=body.delimiter)
    await ctx_audit(ctx, "INSERT", "fnd.kff_structure", row["id"], new=body.model_dump())
    row["segments"] = []
    return row


@router.post("/kff/structures/{structure_id}/segments", status_code=201)
async def create_segment(structure_id: UUID, body: SegmentIn, ctx: Ctx = MANAGE):
    s = await service.get_structure(ctx.db, structure_id)
    if s["is_frozen"] or await ctx.db.val("SELECT EXISTS(SELECT 1 FROM fnd.code_combination WHERE structure_id = :s)", s=structure_id):
        raise AppError(409, "STRUCTURE_FROZEN", "Segments cannot be added once combinations exist")
    row = await ctx.db.one("""INSERT INTO fnd.kff_segment (tenant_id, structure_id, segment_num, code, name, qualifier,
                                 value_length, is_required)
                              VALUES (fnd.current_tenant(), :s, :n, :c, :nm, :q, :l, :r) RETURNING *""",
                           s=structure_id, n=body.segment_num, c=body.code, nm=body.name, q=body.qualifier,
                           l=body.value_length, r=body.is_required)
    await ctx_audit(ctx, "INSERT", "fnd.kff_segment", row["id"], new=body.model_dump())
    return row


@router.get("/kff/segments/{segment_id}/values")
async def list_values(segment_id: UUID, q: str | None = None, pg=Depends(paging), ctx: Ctx = CtxDep):
    return await list_page(ctx.db, """SELECT * FROM fnd.kff_segment_value WHERE segment_id = :s
                                      AND (CAST(:q AS text) IS NULL OR value ILIKE :q || '%' OR description ILIKE '%' || :q || '%')""",
                           {"s": segment_id, "q": q}, *pg, "value")


async def create_segment_value(ctx: Ctx, segment_id, body: ValueIn) -> dict:
    seg = await ctx.db.one("SELECT * FROM fnd.kff_segment WHERE id = :id", id=segment_id)
    if not seg:
        raise AppError(404, "NOT_FOUND", "Segment not found")
    if len(body.value) != seg["value_length"]:
        raise AppError(422, "VALIDATION_ERROR", f"Value must be {seg['value_length']} characters",
                       {"fields": {"value": f"length must be {seg['value_length']}"}})
    attrs = await service.validate_attributes(ctx.db, "fnd.kff_segment_value", None, body.attributes)
    row = await ctx.db.one(
        """INSERT INTO fnd.kff_segment_value (tenant_id, segment_id, value, description, parent_value, is_summary,
              account_type, allow_posting, is_enabled, valid_from, valid_to, attributes)
           VALUES (fnd.current_tenant(), :s, :v, :d, :p, :sum, :at, :ap, :en, :vf, :vt, CAST(:attrs AS jsonb)) RETURNING *""",
        s=segment_id, v=body.value, d=body.description, p=body.parent_value, sum=body.is_summary,
        at=body.account_type, ap=body.allow_posting and not body.is_summary, en=body.is_enabled,
        vf=body.valid_from, vt=body.valid_to, attrs=jsonb(attrs))
    await ctx_audit(ctx, "INSERT", "fnd.kff_segment_value", row["id"], new=body.model_dump(mode="json"))
    return row


@router.post("/kff/segments/{segment_id}/values", status_code=201)
async def create_value(segment_id: UUID, body: ValueIn, ctx: Ctx = COA):
    return await create_segment_value(ctx, segment_id, body)


@router.post("/kff/structures/{structure_id}/combinations")
async def combination(structure_id: UUID, body: CombinationIn, ctx: Ctx = COA):
    return await service.get_or_create_combination(ctx.db, structure_id, body.segments)


@router.get("/kff/structures/{structure_id}/cross-validation-rules")
async def list_cvr(structure_id: UUID, ctx: Ctx = CtxDep):
    rows = await ctx.db.all("SELECT * FROM fnd.kff_cross_validation_rule WHERE structure_id = :s ORDER BY name", s=structure_id)
    return {"items": rows, "total": len(rows)}


@router.post("/kff/structures/{structure_id}/cross-validation-rules", status_code=201)
async def create_cvr(structure_id: UUID, body: CvrIn, ctx: Ctx = MANAGE):
    await service.get_structure(ctx.db, structure_id)
    row = await ctx.db.one("""INSERT INTO fnd.kff_cross_validation_rule (tenant_id, structure_id, name, include_filter,
                                 exclude_filter, error_message, is_enabled)
                              VALUES (fnd.current_tenant(), :s, :n, CAST(:i AS jsonb), CAST(:e AS jsonb), :m, :en) RETURNING *""",
                           s=structure_id, n=body.name, i=jsonb(body.include_filter), e=jsonb(body.exclude_filter),
                           m=body.error_message, en=body.is_enabled)
    await ctx_audit(ctx, "INSERT", "fnd.kff_cross_validation_rule", row["id"], new=body.model_dump())
    return row
