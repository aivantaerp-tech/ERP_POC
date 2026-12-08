from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.context import Ctx, CtxDep, ctx_audit, effective_role_ids, paging, require_privilege
from app.core.crud import list_page
from app.core.db import jsonb
from app.core.errors import AppError
from app.core.schemas import Strict
from app.platform.workflow import engine

router = APIRouter(prefix="/wf", tags=["workflow"])
MANAGE = require_privilege("wf.definition.manage")
ACT = require_privilege("wf.task.act")


class DefinitionIn(Strict):
    code: str
    name: str
    entity_code: str


class VersionIn(Strict):
    condition: dict | None = None
    graph: dict


class ActIn(Strict):
    comments: str | None = None


class DelegateIn(Strict):
    user_id: UUID
    comments: str | None = None


@router.get("/definitions")
async def list_definitions(pg=Depends(paging), ctx: Ctx = CtxDep):
    res = await list_page(ctx.db, "SELECT * FROM wf.definition", {}, *pg, "code")
    for d in res["items"]:
        d["versions"] = await ctx.db.all("SELECT * FROM wf.definition_version WHERE definition_id = :id ORDER BY version_no", id=d["id"])
    return res


@router.post("/definitions", status_code=201)
async def create_definition(body: DefinitionIn, ctx: Ctx = MANAGE):
    row = await ctx.db.one("""INSERT INTO wf.definition (tenant_id, code, name, entity_code)
                              VALUES (fnd.current_tenant(), :c, :n, :e) RETURNING *""", c=body.code, n=body.name, e=body.entity_code)
    await ctx_audit(ctx, "INSERT", "wf.definition", row["id"], new=body.model_dump())
    return row


@router.post("/definitions/{definition_id}/versions", status_code=201)
async def create_version(definition_id: UUID, body: VersionIn, ctx: Ctx = MANAGE):
    if not await ctx.db.val("SELECT 1 FROM wf.definition WHERE id = :id", id=definition_id):
        raise AppError(404, "NOT_FOUND", "Definition not found")
    engine.validate_graph(body.graph)
    engine.evaluate(body.condition, {})  # syntax check of operators
    row = await ctx.db.one(
        """INSERT INTO wf.definition_version (tenant_id, definition_id, version_no, condition, graph, created_by)
           VALUES (fnd.current_tenant(), :d,
                   (SELECT coalesce(max(version_no),0)+1 FROM wf.definition_version WHERE definition_id = :d),
                   CAST(:c AS jsonb), CAST(:g AS jsonb), fnd.current_user_id()) RETURNING *""",
        d=definition_id, c=jsonb(body.condition) if body.condition is not None else None, g=jsonb(body.graph))
    await ctx_audit(ctx, "INSERT", "wf.definition_version", row["id"], new=body.model_dump())
    return row


@router.post("/versions/{version_id}/activate")
async def activate(version_id: UUID, ctx: Ctx = MANAGE):
    v = await ctx.db.one("SELECT * FROM wf.definition_version WHERE id = :id FOR UPDATE", id=version_id)
    if not v:
        raise AppError(404, "NOT_FOUND", "Version not found")
    await ctx.db.exec("""UPDATE wf.definition_version SET status = 'RETIRED'
                         WHERE definition_id = :d AND status = 'ACTIVE' AND id <> :id""", d=v["definition_id"], id=version_id)
    row = await ctx.db.one("""UPDATE wf.definition_version SET status = 'ACTIVE', activated_at = now() WHERE id = :id
                              RETURNING *""", id=version_id)
    await ctx_audit(ctx, "ACTIVATE", "wf.definition_version", version_id)
    return row


@router.get("/tasks/mine")
async def my_tasks(status: str = "OPEN", pg=Depends(paging), ctx: Ctx = CtxDep):
    roles = [str(r) for r in await effective_role_ids(ctx.db, ctx.user_id)]
    return await list_page(ctx.db, """
        SELECT t.*, i.entity_code, i.entity_id, i.context AS document, r.code AS assignee_role_code
        FROM wf.task t JOIN wf.instance i ON i.id = t.instance_id
        LEFT JOIN sec.role r ON r.id = t.assignee_role_id
        WHERE t.status = :st AND (t.assignee_user_id = :u OR t.assignee_role_id = ANY(CAST(:roles AS uuid[])))""",
        {"st": status, "u": ctx.user_id, "roles": roles}, *pg, "t.created_at DESC")


@router.post("/tasks/{task_id}/approve")
async def approve(task_id: UUID, body: ActIn | None = None, ctx: Ctx = ACT):
    res = await engine.approve(ctx, task_id, body.comments if body else None)
    await ctx_audit(ctx, "APPROVE", "wf.task", task_id, new={"comments": body.comments if body else None})
    return res


@router.post("/tasks/{task_id}/reject")
async def reject(task_id: UUID, body: ActIn | None = None, ctx: Ctx = ACT):
    res = await engine.reject(ctx, task_id, body.comments if body else None)
    await ctx_audit(ctx, "REJECT", "wf.task", task_id, new={"comments": body.comments if body else None})
    return res


@router.post("/tasks/{task_id}/delegate")
async def delegate(task_id: UUID, body: DelegateIn, ctx: Ctx = ACT):
    res = await engine.delegate(ctx, task_id, body.user_id, body.comments)
    await ctx_audit(ctx, "DELEGATE", "wf.task", task_id, new={"to": str(body.user_id)})
    return res


# Who may read an instance (its context is a snapshot of the document): workflow designers, the starter,
# current/past assignees (user or one of their roles) and anyone who acted on it; for GL journals also
# users who can see the journal itself (gl.journal.view + ledger data access via RLS).
_ENTITY_VISIBILITY = {
    "gl.journal_header": ("gl.journal.view", "SELECT 1 FROM gl.journal_header WHERE id = :id"),
}


async def _can_read_instance(ctx: Ctx, inst: dict) -> bool:
    if ctx.has("wf.definition.manage") or str(inst["started_by"]) == ctx.user_id:
        return True
    roles = [str(r) for r in await effective_role_ids(ctx.db, ctx.user_id)]
    if await ctx.db.val("""SELECT 1 FROM wf.task WHERE instance_id = :i AND (assignee_user_id = CAST(:u AS uuid)
                             OR acted_by = CAST(:u AS uuid) OR assignee_role_id = ANY(CAST(:roles AS uuid[]))) LIMIT 1""",
                        i=inst["id"], u=ctx.user_id, roles=roles):
        return True
    rule = _ENTITY_VISIBILITY.get(inst["entity_code"])
    return bool(rule and ctx.has(rule[0]) and await ctx.db.val(rule[1], id=inst["entity_id"]))


@router.get("/instances/{instance_id}")
async def get_instance(instance_id: UUID, ctx: Ctx = CtxDep):
    inst = await engine.get_instance(ctx.db, instance_id)
    if not await _can_read_instance(ctx, inst):
        raise AppError(404, "NOT_FOUND", "Workflow instance not found")
    return inst
