from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import EmailStr, Field

from app.core.context import Ctx, ctx_audit, paging, require_privilege
from app.core.crud import list_page, update_versioned
from app.core.errors import AppError
from app.core.schemas import Strict
from app.core.security import generate_password
from app.platform.auth import service as auth_service

router = APIRouter(prefix="/admin", tags=["admin"])
USERS = require_privilege("admin.user.manage")
ROLES = require_privilege("admin.role.manage")
AUDIT = require_privilege("admin.audit.view")

USER_COLS = """id, username::text AS username, email::text AS email, display_name, status, must_change_password,
               failed_logins, locked_until, last_login_at, phone, whatsapp_opt_in, locale, created_at, updated_at, row_version"""


class UserIn(Strict):
    username: str = Field(min_length=2, max_length=150, pattern=r"^[A-Za-z0-9._@-]+$")
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=200)
    password: str | None = Field(default=None, max_length=256)
    phone: str | None = Field(default=None, max_length=30)
    whatsapp_opt_in: bool = False
    locale: str = "en"
    role_ids: list[UUID] = []


class UserPatch(Strict):
    row_version: int
    email: EmailStr | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = None
    whatsapp_opt_in: bool | None = None
    locale: str | None = None
    status: Literal["ACTIVE", "DISABLED"] | None = None


class RoleIds(Strict):
    role_ids: list[UUID]


class RoleIn(Strict):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,49}$")
    name: str
    description: str | None = None
    inherits_role_ids: list[UUID] = []


class RolePatch(Strict):
    name: str | None = None
    description: str | None = None
    inherits_role_ids: list[UUID] | None = None


class PrivilegeCodes(Strict):
    privilege_codes: list[str]


async def _user(ctx: Ctx, user_id) -> dict:
    u = await ctx.db.one(f"SELECT {USER_COLS} FROM sec.app_user WHERE id = :id", id=user_id)
    if not u:
        raise AppError(404, "NOT_FOUND", "User not found")
    u["roles"] = await ctx.db.all("""SELECT r.id, r.code, r.name FROM sec.user_role ur JOIN sec.role r ON r.id = ur.role_id
                                     WHERE ur.user_id = :id ORDER BY r.code""", id=user_id)
    return u


async def _set_roles(ctx: Ctx, user_id, role_ids: list) -> None:
    ids = [str(r) for r in role_ids]
    found = await ctx.db.all("SELECT id FROM sec.role WHERE id = ANY(CAST(:ids AS uuid[]))", ids=ids)  # RLS: own tenant only
    if len(found) != len(set(ids)):
        raise AppError(422, "VALIDATION_ERROR", "Unknown role id(s)")
    await ctx.db.exec("DELETE FROM sec.user_role WHERE user_id = :u", u=user_id)
    for rid in set(ids):
        await ctx.db.exec("INSERT INTO sec.user_role (user_id, role_id, granted_by) VALUES (:u, :r, :g)",
                          u=user_id, r=rid, g=ctx.user_id)


@router.get("/users")
async def list_users(q: str | None = None, status: str | None = None, pg=Depends(paging), ctx: Ctx = USERS):
    return await list_page(ctx.db, f"""SELECT {USER_COLS} FROM sec.app_user
        WHERE (CAST(:q AS text) IS NULL OR username ILIKE '%' || :q || '%' OR display_name ILIKE '%' || :q || '%'
               OR email ILIKE '%' || :q || '%') AND (CAST(:s AS text) IS NULL OR status = :s)""",
                           {"q": q, "s": status}, *pg, "username")


@router.post("/users", status_code=201)
async def create_user(body: UserIn, ctx: Ctx = USERS):
    policy = await auth_service.load_policy(ctx.db)
    temp = None
    pw = body.password
    if not pw:
        pw = temp = generate_password(max(16, policy["min_length"]))
    row = await ctx.db.one("""INSERT INTO sec.app_user (tenant_id, username, email, display_name, phone, whatsapp_opt_in,
                                 locale, must_change_password, created_by)
                              VALUES (fnd.current_tenant(), :u, :e, :d, :ph, :wa, :lo, true, fnd.current_user_id())
                              RETURNING id""", u=body.username, e=str(body.email), d=body.display_name, ph=body.phone,
                           wa=body.whatsapp_opt_in, lo=body.locale)
    await auth_service.set_password(ctx.db, row["id"], pw, must_change=True, check_history=False, policy=policy)
    if body.role_ids:
        await _set_roles(ctx, row["id"], body.role_ids)
    await ctx_audit(ctx, "INSERT", "sec.app_user", row["id"], new=body.model_dump(mode="json", exclude={"password"}))
    out = await _user(ctx, row["id"])
    if temp:
        out["temporary_password"] = temp
    return out


@router.get("/users/{user_id}")
async def get_user(user_id: UUID, ctx: Ctx = USERS):
    return await _user(ctx, user_id)


@router.patch("/users/{user_id}")
async def patch_user(user_id: UUID, body: UserPatch, ctx: Ctx = USERS):
    data = body.model_dump(exclude_unset=True, exclude={"row_version"})
    if "email" in data:
        data["email"] = str(data["email"])
    if data.get("status") == "DISABLED" and str(user_id) == ctx.user_id:
        raise AppError(422, "VALIDATION_ERROR", "You cannot disable yourself")
    old = await _user(ctx, user_id)
    await update_versioned(ctx.db, "sec.app_user", user_id, body.row_version, data, "User")
    if data.get("status") == "DISABLED":
        await auth_service.revoke_user_tokens(ctx.db, user_id)
    await ctx_audit(ctx, "UPDATE", "sec.app_user", user_id, old={k: old.get(k) for k in data}, new=data)
    return await _user(ctx, user_id)


@router.post("/users/{user_id}/lock")
async def lock_user(user_id: UUID, ctx: Ctx = USERS):
    if str(user_id) == ctx.user_id:
        raise AppError(422, "VALIDATION_ERROR", "You cannot lock yourself")
    if not await ctx.db.exec("UPDATE sec.app_user SET status = 'LOCKED' WHERE id = :id", id=user_id):
        raise AppError(404, "NOT_FOUND", "User not found")
    await auth_service.revoke_user_tokens(ctx.db, user_id)
    await ctx_audit(ctx, "LOCK", "sec.app_user", user_id)
    return await _user(ctx, user_id)


@router.post("/users/{user_id}/unlock")
async def unlock_user(user_id: UUID, ctx: Ctx = USERS):
    if not await ctx.db.exec("""UPDATE sec.app_user SET status = 'ACTIVE', failed_logins = 0, locked_until = NULL
                                WHERE id = :id AND status <> 'DISABLED'""", id=user_id):
        raise AppError(404, "NOT_FOUND", "User not found or disabled")
    await ctx_audit(ctx, "UNLOCK", "sec.app_user", user_id)
    return await _user(ctx, user_id)


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: UUID, ctx: Ctx = USERS):
    await _user(ctx, user_id)
    policy = await auth_service.load_policy(ctx.db)
    temp = generate_password(max(16, policy["min_length"]))
    await auth_service.set_password(ctx.db, user_id, temp, must_change=True, check_history=False, policy=policy)
    await auth_service.revoke_user_tokens(ctx.db, user_id)
    await ctx_audit(ctx, "RESET_PASSWORD", "sec.app_user", user_id)
    return {"temporary_password": temp}


@router.put("/users/{user_id}/roles")
async def put_user_roles(user_id: UUID, body: RoleIds, ctx: Ctx = USERS):
    old = await _user(ctx, user_id)
    await _set_roles(ctx, user_id, body.role_ids)
    await ctx_audit(ctx, "ASSIGN_ROLES", "sec.app_user", user_id, old={"roles": [r["code"] for r in old["roles"]]},
                    new={"role_ids": [str(r) for r in body.role_ids]})
    return await _user(ctx, user_id)


# ------------------------------------------------------------------ roles
async def _role(ctx: Ctx, role_id) -> dict:
    r = await ctx.db.one("SELECT * FROM sec.role WHERE id = :id", id=role_id)
    if not r:
        raise AppError(404, "NOT_FOUND", "Role not found")
    r["privileges"] = [x["privilege_code"] for x in await ctx.db.all(
        "SELECT privilege_code FROM sec.role_privilege WHERE role_id = :id ORDER BY 1", id=role_id)]
    r["inherits"] = await ctx.db.all("""SELECT r.id, r.code, r.name FROM sec.role_inheritance ri JOIN sec.role r
                                        ON r.id = ri.child_role_id WHERE ri.parent_role_id = :id ORDER BY r.code""", id=role_id)
    return r


async def _set_inherits(ctx: Ctx, role_id, child_ids: list) -> None:
    ids = {str(c) for c in child_ids}
    if str(role_id) in ids:
        raise AppError(422, "VALIDATION_ERROR", "A role cannot inherit itself")
    found = await ctx.db.all("SELECT id FROM sec.role WHERE id = ANY(CAST(:ids AS uuid[]))", ids=list(ids))
    if len(found) != len(ids):
        raise AppError(422, "VALIDATION_ERROR", "Unknown role id(s)")
    # cycle check: role_id must not be reachable from any child
    cyc = await ctx.db.val("""WITH RECURSIVE r(id) AS (SELECT unnest(CAST(:ids AS uuid[]))
                                UNION SELECT ri.child_role_id FROM sec.role_inheritance ri JOIN r ON ri.parent_role_id = r.id)
                              SELECT EXISTS (SELECT 1 FROM r WHERE id = :rid)""", ids=list(ids), rid=role_id)
    if cyc:
        raise AppError(422, "VALIDATION_ERROR", "Role inheritance would create a cycle")
    await ctx.db.exec("DELETE FROM sec.role_inheritance WHERE parent_role_id = :r", r=role_id)
    for c in ids:
        await ctx.db.exec("INSERT INTO sec.role_inheritance (parent_role_id, child_role_id) VALUES (:p, :c)", p=role_id, c=c)


@router.get("/roles")
async def list_roles(pg=Depends(paging), ctx: Ctx = ROLES):
    res = await list_page(ctx.db, "SELECT * FROM sec.role", {}, *pg, "code")
    for r in res["items"]:
        r["privileges"] = [x["privilege_code"] for x in await ctx.db.all(
            "SELECT privilege_code FROM sec.role_privilege WHERE role_id = :id ORDER BY 1", id=r["id"])]
    return res


@router.post("/roles", status_code=201)
async def create_role(body: RoleIn, ctx: Ctx = ROLES):
    row = await ctx.db.one("""INSERT INTO sec.role (tenant_id, code, name, description) VALUES (fnd.current_tenant(), :c, :n, :d)
                              RETURNING id""", c=body.code, n=body.name, d=body.description)
    if body.inherits_role_ids:
        await _set_inherits(ctx, row["id"], body.inherits_role_ids)
    await ctx_audit(ctx, "INSERT", "sec.role", row["id"], new=body.model_dump(mode="json"))
    return await _role(ctx, row["id"])


@router.get("/roles/{role_id}")
async def get_role(role_id: UUID, ctx: Ctx = ROLES):
    return await _role(ctx, role_id)


@router.patch("/roles/{role_id}")
async def patch_role(role_id: UUID, body: RolePatch, ctx: Ctx = ROLES):
    old = await _role(ctx, role_id)
    data = body.model_dump(exclude_unset=True, exclude={"inherits_role_ids"})
    if data:
        sets = ", ".join(f"{k} = :{k}" for k in data)
        await ctx.db.exec(f"UPDATE sec.role SET {sets} WHERE id = :id", **data, id=role_id)
    if body.inherits_role_ids is not None:
        await _set_inherits(ctx, role_id, body.inherits_role_ids)
    await ctx_audit(ctx, "UPDATE", "sec.role", role_id, old={k: old.get(k) for k in data}, new=body.model_dump(mode="json", exclude_unset=True))
    return await _role(ctx, role_id)


@router.put("/roles/{role_id}/privileges")
async def put_role_privileges(role_id: UUID, body: PrivilegeCodes, ctx: Ctx = ROLES):
    old = await _role(ctx, role_id)
    codes = sorted(set(body.privilege_codes))
    known = {r["code"] for r in await ctx.db.all("SELECT code FROM sec.privilege WHERE code = ANY(CAST(:c AS text[]))", c=codes)}
    unknown = [c for c in codes if c not in known]
    if unknown:
        raise AppError(422, "VALIDATION_ERROR", "Unknown privilege code(s)", {"unknown": unknown})
    await ctx.db.exec("DELETE FROM sec.role_privilege WHERE role_id = :r", r=role_id)
    for c in codes:
        await ctx.db.exec("INSERT INTO sec.role_privilege (role_id, privilege_code) VALUES (:r, :c)", r=role_id, c=c)
    await ctx_audit(ctx, "SET_PRIVILEGES", "sec.role", role_id, old={"privileges": old["privileges"]}, new={"privileges": codes})
    return await _role(ctx, role_id)


@router.get("/privileges")
async def list_privileges(ctx: Ctx = ROLES):
    rows = await ctx.db.all("SELECT code, module, description FROM sec.privilege ORDER BY module, code")
    return {"items": rows, "total": len(rows)}


@router.get("/audit")
async def audit_query(entity_code: str | None = None, entity_id: str | None = None, user_id: UUID | None = None,
                      action: str | None = None, from_: datetime | None = Query(default=None, alias="from"),
                      to: datetime | None = None, pg=Depends(paging), ctx: Ctx = AUDIT):
    return await list_page(ctx.db, """SELECT id, occurred_at, user_id, action, entity_code, entity_id, old_values, new_values,
                                             host(ip_address) AS ip_address, request_id
        FROM fnd.audit_log
        WHERE (CAST(:e AS text) IS NULL OR entity_code = :e) AND (CAST(:eid AS text) IS NULL OR entity_id = :eid)
          AND (CAST(:u AS uuid) IS NULL OR user_id = :u) AND (CAST(:a AS text) IS NULL OR action = :a)
          AND (CAST(:f AS timestamptz) IS NULL OR occurred_at >= :f) AND (CAST(:t AS timestamptz) IS NULL OR occurred_at < :t)""",
        {"e": entity_code, "eid": entity_id, "u": user_id, "a": action, "f": from_, "t": to}, *pg, "occurred_at DESC, id DESC")
