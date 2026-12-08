from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile

from app.core.config import get_settings
from app.core.context import Ctx, paging, require_privilege
from app.core.crud import list_page
from app.core.db import jsonb
from app.core.errors import AppError
from app.platform.imports import service

router = APIRouter(prefix="/imports", tags=["imports"])
RUN = require_privilege("imp.run")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/templates")
async def list_templates(ctx: Ctx = RUN):
    rows = await ctx.db.all("SELECT code, target_entity, privilege_code FROM imp.template ORDER BY code")
    for r in rows:
        r["allowed"] = ctx.has(r["privilege_code"])
        r["columns"] = await service.template_columns(ctx.db, await service.get_template(ctx.db, r["code"]))
    return {"items": rows, "total": len(rows)}


@router.get("/templates/{code}/file", response_class=Response, responses={200: {"content": {XLSX: {}}}})
async def template_file(code: str, ctx: Ctx = RUN):
    t = await service.get_template(ctx.db, code)
    data = service.template_xlsx(t, await service.template_columns(ctx.db, t))
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{t["code"]}.xlsx"'})


# Import rows hold document data (e.g. journal lines of ledgers other users may not see): users see their
# own jobs; auditors (admin.audit.view) see all jobs of the tenant.
_JOB_SCOPE = "(CAST(:all_jobs AS boolean) OR created_by = CAST(:me AS uuid))"


@router.get("")
async def list_jobs(pg=Depends(paging), ctx: Ctx = RUN):
    return await list_page(ctx.db, f"SELECT * FROM imp.job WHERE {_JOB_SCOPE}",
                           {"all_jobs": ctx.has("admin.audit.view"), "me": ctx.user_id}, *pg, "created_at DESC")


@router.post("", status_code=201)
async def upload(template_code: str = Form(...), mode: Literal["VALIDATE", "LOAD"] = Form("VALIDATE"),
                 file: UploadFile = File(...), ctx: Ctx = RUN):
    s = get_settings()
    t = await service.get_template(ctx.db, template_code)
    ctx.require(t["privilege_code"])
    fname = (file.filename or "upload").replace("/", "_").replace("\\", "_")[:200]
    if not fname.lower().endswith((".xlsx", ".csv")):
        raise AppError(422, "IMPORT_BAD_FILE", "Only .xlsx and .csv files are accepted")
    content = await file.read(s.import_max_bytes + 1)
    if len(content) > s.import_max_bytes:
        raise AppError(413, "FILE_TOO_LARGE", f"File exceeds {s.import_max_bytes // (1024 * 1024)} MB")
    if fname.lower().endswith(".xlsx") and not content.startswith(b"PK"):
        raise AppError(422, "IMPORT_BAD_FILE", "File is not a valid XLSX")
    rows = service.parse_file(content, fname)   # validates format early
    job = await ctx.db.one("""INSERT INTO imp.job (tenant_id, template_code, file_name, mode, status, total_rows, created_by)
                              VALUES (fnd.current_tenant(), :t, :f, :m, 'QUEUED', :n, fnd.current_user_id()) RETURNING *""",
                           t=template_code, f=fname, m=mode, n=len(rows))
    key, digest = service.write_storage(ctx.tenant_id, content)
    att = await ctx.db.val("""INSERT INTO fnd.attachment (tenant_id, entity_code, entity_id, file_name, content_type, size_bytes,
                                 storage_key, sha256, created_by)
                              VALUES (fnd.current_tenant(), 'imp.job', :j, :f, :ct, :sz, :k, :h, fnd.current_user_id()) RETURNING id""",
                           j=job["id"], f=fname, ct=XLSX if fname.lower().endswith(".xlsx") else "text/csv",
                           sz=len(content), k=key, h=digest)
    await ctx.db.exec("UPDATE imp.job SET attachment_id = :a WHERE id = :id", a=att, id=job["id"])
    if len(rows) < s.import_sync_row_limit:
        return await service.run_job(ctx, job["id"])
    await ctx.db.exec("""INSERT INTO fnd.job (tenant_id, job_type, payload) VALUES (fnd.current_tenant(), 'import.run', CAST(:p AS jsonb))""",
                      p=jsonb({"import_job_id": str(job["id"]), "user_id": ctx.user_id}))
    return await ctx.db.one("SELECT * FROM imp.job WHERE id = :id", id=job["id"])


@router.get("/{job_id}")
async def get_job(job_id: UUID, ctx: Ctx = RUN):
    job = await ctx.db.one(f"SELECT * FROM imp.job WHERE id = :id AND {_JOB_SCOPE}", id=job_id,
                           all_jobs=ctx.has("admin.audit.view"), me=ctx.user_id)
    if not job:
        raise AppError(404, "NOT_FOUND", "Import job not found")
    return job


@router.get("/{job_id}/rows")
async def job_rows(job_id: UUID, status: str | None = None, pg=Depends(paging), ctx: Ctx = RUN):
    await get_job(job_id, ctx)   # RLS check on imp.job (imp.job_row has no tenant_id)
    return await list_page(ctx.db, """SELECT * FROM imp.job_row WHERE job_id = :j AND (CAST(:s AS text) IS NULL OR status = :s)""",
                           {"j": job_id, "s": status}, *pg, "row_no")
