from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field

from app.core.context import Ctx, CtxDep, ctx_audit, paging, require_privilege
from app.core.crud import list_page, update_versioned
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.schemas import Strict
from app.platform.flex.service import validate_attributes

router = APIRouter(tags=["organizations", "lookups"])
OrgType = Literal["LEGAL_ENTITY", "BUSINESS_UNIT", "OPERATING_UNIT", "INVENTORY_ORG", "DEPARTMENT", "BRANCH"]


class OrgIn(Strict):
    parent_id: UUID | None = None
    org_type: OrgType
    code: str = Field(min_length=1, max_length=50)
    name: str
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    tax_reg_no: str | None = None
    is_active: bool = True
    attributes: dict | None = None


class OrgPatch(Strict):
    row_version: int
    parent_id: UUID | None = None
    name: str | None = None
    currency_code: str | None = None
    country_code: str | None = None
    tax_reg_no: str | None = None
    is_active: bool | None = None
    attributes: dict | None = None


@router.get("/orgs")
async def list_orgs(org_type: str | None = None, parent_id: UUID | None = None, pg=Depends(paging), ctx: Ctx = CtxDep):
    return await list_page(ctx.db, """SELECT * FROM fnd.organization WHERE (CAST(:t AS text) IS NULL OR org_type = :t)
                                      AND (CAST(:p AS uuid) IS NULL OR parent_id = :p)""",
                           {"t": org_type, "p": parent_id}, *pg, "code")


@router.post("/orgs", status_code=201)
async def create_org(body: OrgIn, ctx: Ctx = require_privilege("fnd.org.manage")):
    attrs = await validate_attributes(ctx.db, "fnd.organization", body.org_type, body.attributes)
    if body.parent_id and not await ctx.db.val("SELECT 1 FROM fnd.organization WHERE id = :id", id=body.parent_id):
        raise AppError(422, "VALIDATION_ERROR", "Unknown parent_id")
    row = await ctx.db.one("""INSERT INTO fnd.organization (tenant_id, parent_id, org_type, code, name, currency_code,
                                 country_code, tax_reg_no, is_active, attributes, created_by)
                              VALUES (fnd.current_tenant(), :p, :t, :c, :n, :cur, :cc, :tax, :a, CAST(:attrs AS jsonb),
                                      fnd.current_user_id()) RETURNING *""",
                           p=body.parent_id, t=body.org_type, c=body.code, n=body.name, cur=body.currency_code,
                           cc=body.country_code, tax=body.tax_reg_no, a=body.is_active, attrs=jsonb(attrs))
    await ctx_audit(ctx, "INSERT", "fnd.organization", row["id"], new=body.model_dump(mode="json"))
    return row


@router.get("/orgs/{org_id}")
async def get_org(org_id: UUID, ctx: Ctx = CtxDep):
    row = await ctx.db.one("SELECT * FROM fnd.organization WHERE id = :id", id=org_id)
    if not row:
        raise AppError(404, "NOT_FOUND", "Organization not found")
    return row


@router.patch("/orgs/{org_id}")
async def patch_org(org_id: UUID, body: OrgPatch, ctx: Ctx = require_privilege("fnd.org.manage")):
    old = await get_org(org_id, ctx)
    data = body.model_dump(exclude_unset=True, exclude={"row_version"})
    if "attributes" in data:
        data["attributes"] = (jsonb(await validate_attributes(ctx.db, "fnd.organization", old["org_type"], data["attributes"])),
                              "CAST(:attributes AS jsonb)")
    if data.get("parent_id"):
        # FK checks bypass RLS: the parent must be visible in this tenant, and must not be a descendant (cycle)
        cyc = await ctx.db.one("""WITH RECURSIVE up(id, parent_id) AS (
                                     SELECT id, parent_id FROM fnd.organization WHERE id = :p
                                     UNION SELECT o.id, o.parent_id FROM fnd.organization o JOIN up ON o.id = up.parent_id)
                                   SELECT count(*) AS n, bool_or(id = :me) AS cycle FROM up""", p=data["parent_id"], me=org_id)
        if not cyc or not cyc["n"]:
            raise AppError(422, "VALIDATION_ERROR", "Unknown parent_id")
        if cyc["cycle"]:
            raise AppError(422, "VALIDATION_ERROR", "An organization cannot be its own ancestor")
    row = await update_versioned(ctx.db, "fnd.organization", org_id, body.row_version, data, "Organization")
    await ctx_audit(ctx, "UPDATE", "fnd.organization", org_id, new=body.model_dump(mode="json", exclude_unset=True))
    return row


# ------------------------------------------------------------------ lookups
class LookupTypeIn(Strict):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,59}$")
    name: str


class LookupValueIn(Strict):
    code: str = Field(min_length=1, max_length=60)
    meaning: str
    parent_code: str | None = None
    sort_order: int = 0
    is_enabled: bool = True
    valid_from: date | None = None
    valid_to: date | None = None


@router.get("/lookups")
async def list_lookups(pg=Depends(paging), ctx: Ctx = CtxDep):
    return await list_page(ctx.db, "SELECT * FROM fnd.lookup_type", {}, *pg, "code")


@router.post("/lookups", status_code=201)
async def create_lookup(body: LookupTypeIn, ctx: Ctx = require_privilege("fnd.lookup.manage")):
    row = await ctx.db.one("INSERT INTO fnd.lookup_type (tenant_id, code, name) VALUES (fnd.current_tenant(), :c, :n) RETURNING *",
                           c=body.code, n=body.name)
    await ctx_audit(ctx, "INSERT", "fnd.lookup_type", row["id"], new=body.model_dump())
    return row


async def _lookup_type(ctx: Ctx, code: str) -> dict:
    lt = await ctx.db.one("SELECT * FROM fnd.lookup_type WHERE code = :c", c=code)
    if not lt:
        raise AppError(404, "NOT_FOUND", "Lookup type not found")
    return lt


@router.get("/lookups/{code}/values")
async def list_lookup_values(code: str, ctx: Ctx = CtxDep):
    lt = await _lookup_type(ctx, code)
    rows = await ctx.db.all("SELECT * FROM fnd.lookup_value WHERE lookup_type_id = :id ORDER BY sort_order, code", id=lt["id"])
    return {"items": rows, "total": len(rows)}


@router.post("/lookups/{code}/values", status_code=201)
async def create_lookup_value(code: str, body: LookupValueIn, ctx: Ctx = require_privilege("fnd.lookup.manage")):
    lt = await _lookup_type(ctx, code)
    row = await ctx.db.one("""INSERT INTO fnd.lookup_value (tenant_id, lookup_type_id, code, meaning, parent_code, sort_order,
                                 is_enabled, valid_from, valid_to)
                              VALUES (fnd.current_tenant(), :lt, :c, :m, :p, :s, :e, :vf, :vt) RETURNING *""",
                           lt=lt["id"], c=body.code, m=body.meaning, p=body.parent_code, s=body.sort_order,
                           e=body.is_enabled, vf=body.valid_from, vt=body.valid_to)
    await ctx_audit(ctx, "INSERT", "fnd.lookup_value", row["id"], new=body.model_dump(mode="json"))
    return row
