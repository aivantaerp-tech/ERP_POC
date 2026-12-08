"""Generic approval workflow engine.

Graph: {"steps":[{"code":"MGR","type":"APPROVAL","assignee":{"role":"GL_MANAGER"}|{"user_id":"..."}|
          {"field":"created_by.manager"},"due_hours":24,"condition":{...}}],"on_approve":"next","on_reject":"end"}
Condition: {"field":"total_dr","op":">","value":10000} | {"all":[...]} | {"any":[...]}
Modules register a completion callback per entity_code with `register_callback`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable

from app.core.context import Ctx, effective_role_ids
from app.core.db import DB, jsonb
from app.core.errors import AppError

Callback = Callable[[Ctx, str, str, str], Awaitable[None]]   # (ctx, entity_code, entity_id, outcome)
_callbacks: dict[str, Callback] = {}


def register_callback(entity_code: str, fn: Callback) -> None:
    _callbacks[entity_code] = fn


OPS = {
    "=": lambda a, b: a == b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    "in": lambda a, b: a in b, "not_in": lambda a, b: a not in b,
}


def _num(v):
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return v


def evaluate(cond: dict | None, context: dict) -> bool:
    if not cond:
        return True
    if "all" in cond:
        return all(evaluate(c, context) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, context) for c in cond["any"])
    field, op, value = cond.get("field"), cond.get("op", "="), cond.get("value")
    if op not in OPS:
        raise AppError(422, "WF_INVALID_CONDITION", f"Unsupported operator {op}")
    actual = context
    for part in str(field).split("."):
        actual = actual.get(part) if isinstance(actual, dict) else None
    if actual is None:
        return False
    if op in ("in", "not_in"):
        return OPS[op](str(actual), [str(v) for v in (value or [])])
    a, b = _num(actual), _num(value)
    try:
        return bool(OPS[op](a, b))
    except TypeError:
        return bool(OPS[op](str(actual), str(value)))


def validate_graph(graph: dict) -> None:
    steps = graph.get("steps") if isinstance(graph, dict) else None
    if not isinstance(steps, list) or not steps:
        raise AppError(422, "WF_INVALID_GRAPH", "graph.steps must be a non-empty list")
    seen = set()
    for s in steps:
        if not isinstance(s, dict) or not s.get("code") or s["code"] in seen:
            raise AppError(422, "WF_INVALID_GRAPH", "each step needs a unique code")
        seen.add(s["code"])
        if s.get("type", "APPROVAL") != "APPROVAL":
            raise AppError(422, "WF_INVALID_GRAPH", "only APPROVAL steps are supported")
        a = s.get("assignee") or {}
        if not any(k in a for k in ("role", "user_id", "field")):
            raise AppError(422, "WF_INVALID_GRAPH", f"step {s['code']}: assignee needs role, user_id or field")


async def find_version(db: DB, entity_code: str, context: dict) -> dict | None:
    versions = await db.all(
        """SELECT v.* FROM wf.definition_version v JOIN wf.definition d ON d.id = v.definition_id
           WHERE d.entity_code = :e AND v.status = 'ACTIVE' ORDER BY d.code""", e=entity_code)
    for v in versions:
        if evaluate(v["condition"], context):
            return v
    return None


async def _history(db: DB, instance_id, action: str, actor, task_id=None, comments=None):
    await db.exec("""INSERT INTO wf.history (tenant_id, instance_id, task_id, action, actor_id, comments)
                     VALUES (fnd.current_tenant(), :i, :t, :a, :u, :c)""",
                  i=instance_id, t=task_id, a=action, u=actor, c=comments)


async def _resolve_assignee(db: DB, step: dict, context: dict) -> tuple[Any, Any]:
    a = step.get("assignee") or {}
    if "role" in a:
        rid = await db.val("SELECT id FROM sec.role WHERE code = :c", c=a["role"])
        if not rid:
            raise AppError(422, "WF_ASSIGNEE_NOT_FOUND", f"Role {a['role']} not found")
        return None, rid
    if "user_id" in a:
        uid = await db.val("SELECT id FROM sec.app_user WHERE id = CAST(:u AS uuid)", u=str(a["user_id"]))
        if not uid:
            raise AppError(422, "WF_ASSIGNEE_NOT_FOUND", "Assignee user not found")
        return uid, None
    # {"field": "..."} — a user id taken from the document context. "created_by.manager" needs an HR
    # manager hierarchy which does not exist yet (phase 5): fail loudly instead of guessing.
    val = context
    for part in str(a["field"]).split("."):
        val = val.get(part) if isinstance(val, dict) else None
    if not val:
        raise AppError(422, "WF_ASSIGNEE_NOT_FOUND", f"Cannot resolve assignee field {a['field']}")
    return val, None


async def task_recipients(db: DB, user_id, role_id) -> list[str]:
    if user_id:
        return [str(user_id)]
    rows = await db.all("""SELECT DISTINCT u.id FROM sec.user_role ur JOIN sec.app_user u ON u.id = ur.user_id
                           WHERE ur.role_id = :r AND u.status = 'ACTIVE'
                             AND ur.valid_from <= current_date AND (ur.valid_to IS NULL OR ur.valid_to >= current_date)""",
                        r=role_id)
    return [str(r["id"]) for r in rows]


async def _create_task(db: DB, instance: dict, step: dict, user_id=None, role_id=None) -> dict:
    due = datetime.now(timezone.utc) + timedelta(hours=float(step["due_hours"])) if step.get("due_hours") else None
    task = await db.one("""INSERT INTO wf.task (tenant_id, instance_id, step_code, assignee_user_id, assignee_role_id, due_at)
                           VALUES (fnd.current_tenant(), :i, :s, :u, :r, :d) RETURNING *""",
                        i=instance["id"], s=step["code"], u=user_id, r=role_id, d=due)
    # Notification: domain event consumed by the worker (ntf.rule for 'wf.task.assigned')
    recipients = await task_recipients(db, user_id, role_id)
    ctxt = instance.get("context") or {}
    await db.exec(
        """INSERT INTO fnd.event_outbox (tenant_id, event_code, entity_code, entity_id, payload)
           VALUES (fnd.current_tenant(), 'wf.task.assigned', 'wf.task', :id, CAST(:p AS jsonb))""",
        id=task["id"], p=jsonb({"task_id": str(task["id"]), "instance_id": str(instance["id"]), "step_code": step["code"],
                                "entity_code": instance["entity_code"], "entity_id": str(instance["entity_id"]),
                                "document": ctxt, "assignees": recipients, "due_at": due}))
    return task


async def _advance(ctx: Ctx, instance: dict, after_step: str | None) -> None:
    """Create tasks for the next applicable step, or complete the instance."""
    version = await ctx.db.one("SELECT graph FROM wf.definition_version WHERE id = :id", id=instance["definition_version_id"])
    steps = version["graph"]["steps"]
    idx = 0
    if after_step is not None:
        idx = next(i for i, s in enumerate(steps) if s["code"] == after_step) + 1
    context = instance.get("context") or {}
    for step in steps[idx:]:
        if not evaluate(step.get("condition"), context):
            await _history(ctx.db, instance["id"], f"SKIP:{step['code']}", None)
            continue
        uid, rid = await _resolve_assignee(ctx.db, step, context)
        await ctx.db.exec("UPDATE wf.instance SET current_step = :s WHERE id = :id", s=step["code"], id=instance["id"])
        await _create_task(ctx.db, instance, step, uid, rid)
        return
    await _complete(ctx, instance, "APPROVED")


async def _complete(ctx: Ctx, instance: dict, outcome: str) -> None:
    await ctx.db.exec("""UPDATE wf.instance SET status = :s, completed_at = now(), current_step = NULL WHERE id = :id""",
                      s=outcome, id=instance["id"])
    await ctx.db.exec("""UPDATE wf.task SET status = 'CANCELLED' WHERE instance_id = :id AND status = 'OPEN'""",
                      id=instance["id"])
    await _history(ctx.db, instance["id"], outcome, ctx.user_id)
    cb = _callbacks.get(instance["entity_code"])
    if cb:
        await cb(ctx, instance["entity_code"], str(instance["entity_id"]), outcome)


async def start(ctx: Ctx, entity_code: str, entity_id, context: dict) -> dict | None:
    """Start a workflow if an ACTIVE version for entity_code matches `context`. Returns instance or None.
    `context` should include `created_by` (used for the self-approval check)."""
    version = await find_version(ctx.db, entity_code, context)
    if not version:
        return None
    instance = await ctx.db.one(
        """INSERT INTO wf.instance (tenant_id, definition_version_id, entity_code, entity_id, context, started_by)
           VALUES (fnd.current_tenant(), :v, :e, :eid, CAST(:c AS jsonb), :u) RETURNING *""",
        v=version["id"], e=entity_code, eid=entity_id, c=jsonb(context), u=ctx.user_id)
    await _history(ctx.db, instance["id"], "START", ctx.user_id)
    await _advance(ctx, instance, None)
    return await ctx.db.one("SELECT * FROM wf.instance WHERE id = :id", id=instance["id"])


async def _load_open_task(ctx: Ctx, task_id) -> tuple[dict, dict]:
    task = await ctx.db.one("SELECT * FROM wf.task WHERE id = :id FOR UPDATE", id=task_id)
    if not task:
        raise AppError(404, "NOT_FOUND", "Task not found")
    if task["status"] != "OPEN":
        raise AppError(409, "TASK_CLOSED", f"Task is already {task['status']}")
    instance = await ctx.db.one("SELECT * FROM wf.instance WHERE id = :id FOR UPDATE", id=task["instance_id"])
    if instance["status"] != "IN_PROGRESS":
        raise AppError(409, "INSTANCE_CLOSED", f"Workflow is {instance['status']}")
    my_roles = {str(r) for r in await effective_role_ids(ctx.db, ctx.user_id)}
    is_assignee = (task["assignee_user_id"] and str(task["assignee_user_id"]) == ctx.user_id) or \
                  (task["assignee_role_id"] and str(task["assignee_role_id"]) in my_roles)
    if not is_assignee:
        raise AppError(403, "NOT_ASSIGNEE", "You are not an assignee of this task")
    creator = (instance["context"] or {}).get("created_by") or instance["started_by"]
    if creator and str(creator) == ctx.user_id:
        raise AppError(403, "SELF_APPROVAL", "You cannot approve or reject your own document")
    return task, instance


async def approve(ctx: Ctx, task_id, comments: str | None) -> dict:
    task, instance = await _load_open_task(ctx, task_id)
    await ctx.db.exec("""UPDATE wf.task SET status = 'APPROVED', acted_by = :u, acted_at = now(), comments = :c
                         WHERE id = :id""", u=ctx.user_id, c=comments, id=task_id)
    await _history(ctx.db, instance["id"], "APPROVE", ctx.user_id, task_id, comments)
    await ctx.db.exec("""UPDATE wf.task SET status = 'CANCELLED' WHERE instance_id = :i AND step_code = :s
                         AND status = 'OPEN'""", i=instance["id"], s=task["step_code"])
    await _advance(ctx, instance, task["step_code"])
    return await get_instance(ctx.db, instance["id"])


async def reject(ctx: Ctx, task_id, comments: str | None) -> dict:
    task, instance = await _load_open_task(ctx, task_id)
    await ctx.db.exec("""UPDATE wf.task SET status = 'REJECTED', acted_by = :u, acted_at = now(), comments = :c
                         WHERE id = :id""", u=ctx.user_id, c=comments, id=task_id)
    await _history(ctx.db, instance["id"], "REJECT", ctx.user_id, task_id, comments)
    await _complete(ctx, instance, "REJECTED")
    return await get_instance(ctx.db, instance["id"])


async def delegate(ctx: Ctx, task_id, user_id, comments: str | None = None) -> dict:
    task, instance = await _load_open_task(ctx, task_id)
    target = await ctx.db.one("SELECT id, status FROM sec.app_user WHERE id = :id", id=user_id)
    if not target or target["status"] != "ACTIVE":
        raise AppError(422, "VALIDATION_ERROR", "Delegate user not found or inactive")
    creator = (instance["context"] or {}).get("created_by") or instance["started_by"]
    if creator and str(creator) == str(user_id):
        raise AppError(422, "SELF_APPROVAL", "Cannot delegate to the document creator")
    await ctx.db.exec("""UPDATE wf.task SET status = 'DELEGATED', acted_by = :u, acted_at = now(), comments = :c
                         WHERE id = :id""", u=ctx.user_id, c=comments, id=task_id)
    version = await ctx.db.one("SELECT graph FROM wf.definition_version WHERE id = :id", id=instance["definition_version_id"])
    step = next(s for s in version["graph"]["steps"] if s["code"] == task["step_code"])
    new_task = await _create_task(ctx.db, instance, step, user_id=user_id)
    await _history(ctx.db, instance["id"], f"DELEGATE:{user_id}", ctx.user_id, task_id, comments)
    return new_task


async def get_instance(db: DB, instance_id) -> dict:
    inst = await db.one("SELECT * FROM wf.instance WHERE id = :id", id=instance_id)
    if not inst:
        raise AppError(404, "NOT_FOUND", "Workflow instance not found")
    inst["tasks"] = await db.all("SELECT * FROM wf.task WHERE instance_id = :id ORDER BY created_at", id=instance_id)
    inst["history"] = await db.all("""SELECT h.*, u.display_name AS actor_name FROM wf.history h
                                      LEFT JOIN sec.app_user u ON u.id = h.actor_id
                                      WHERE h.instance_id = :id ORDER BY h.id""", id=instance_id)
    return inst
