"""Background worker: event outbox -> notifications/webhooks, message delivery, job queue.

Every claim uses FOR UPDATE SKIP LOCKED so several workers can run in parallel.
All tables are RLS-protected, so the worker iterates tenants and sets app.tenant_id per transaction.
Run:  python -m app.worker
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import signal
import socket
from datetime import datetime, timezone

import httpx

from app.core.config import get_settings
from app.core.context import Ctx, effective_privileges, system_tx
from app.core.db import dispose_engine, jsonb
from app.core.logging import setup_logging
from app.core.netguard import UnsafeTarget, pinned_request_args
from app.core.security import decrypt
from app.platform.notifications import service as ntf

log = logging.getLogger("erp.worker")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
MAX_ATTEMPTS = 5


def _backoff(attempts: int) -> float:
    """Retry delay in seconds (bound as a parameter: make_interval(secs => :b))."""
    return float(min(2 ** attempts * 30, 3600))


async def tenants() -> list[str]:
    async with system_tx() as db:
        return [str(r["id"]) for r in await db.all("SELECT id FROM fnd.tenant WHERE status = 'ACTIVE' ORDER BY code")]


async def process_outbox(tenant_id: str, batch: int = 50) -> int:
    async with system_tx(tenant_id, all_ledgers=True) as db:
        events = await db.all("""SELECT * FROM fnd.event_outbox WHERE processed_at IS NULL ORDER BY id
                                 LIMIT :n FOR UPDATE SKIP LOCKED""", n=batch)
        for ev in events:
            n = await ntf.process_event(db, ev)
            subs = await db.all("""SELECT id FROM api.webhook_subscription WHERE event_code = :e AND is_enabled""", e=ev["event_code"])
            for s in subs:
                await db.exec("INSERT INTO api.webhook_delivery (subscription_id, event_id) VALUES (:s, :e)", s=s["id"], e=ev["id"])
            await db.exec("UPDATE fnd.event_outbox SET processed_at = now() WHERE id = :id", id=ev["id"])
            log.info("event %s %s -> %d messages, %d webhooks", ev["id"], ev["event_code"], n, len(subs))
        return len(events)


async def deliver_messages(tenant_id: str, batch: int = 20) -> int:
    async with system_tx(tenant_id) as db:
        msgs = await db.all("""SELECT * FROM ntf.message WHERE status = 'PENDING' AND channel_type <> 'IN_APP'
                               AND next_attempt_at <= now() ORDER BY next_attempt_at LIMIT :n FOR UPDATE SKIP LOCKED""", n=batch)
        for m in msgs:
            provider = ntf.PROVIDERS.get(m["channel_type"])
            attempts = m["attempts"] + 1
            try:
                if provider is None:
                    raise ntf.DeliveryError(f"No provider for channel {m['channel_type']}", permanent=True)
                await provider.send(m["recipient_address"], m["subject"], m["body"])
                await db.exec("UPDATE ntf.message SET status = 'SENT', sent_at = now(), attempts = :a, last_error = NULL WHERE id = :id",
                              a=attempts, id=m["id"])
            except ntf.DeliveryError as e:
                final = e.permanent or attempts >= MAX_ATTEMPTS
                await db.exec("""UPDATE ntf.message SET status = :s, attempts = :a, last_error = :err,
                                 next_attempt_at = now() + make_interval(secs => :b) WHERE id = :id""",
                              s="FAILED" if final else "PENDING", a=attempts, err=str(e)[:500], b=_backoff(attempts), id=m["id"])
                log.warning("message %s %s: %s", m["id"], "FAILED" if final else "retry", e)
        return len(msgs)


async def deliver_webhooks(tenant_id: str, batch: int = 20) -> int:
    async with system_tx(tenant_id) as db:
        # api.webhook_delivery has no tenant_id; the join to webhook_subscription applies tenant RLS
        rows = await db.all("""SELECT d.*, s.target_url, s.secret_enc, s.event_code, e.payload, e.entity_code, e.entity_id
                               FROM api.webhook_delivery d JOIN api.webhook_subscription s ON s.id = d.subscription_id
                               JOIN fnd.event_outbox e ON e.id = d.event_id
                               WHERE d.status = 'PENDING' AND d.next_attempt_at <= now()
                               ORDER BY d.id LIMIT :n FOR UPDATE OF d SKIP LOCKED""", n=batch)
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            for d in rows:
                body = json.dumps({"event": d["event_code"], "event_id": d["event_id"], "entity_code": d["entity_code"],
                                   "entity_id": str(d["entity_id"]), "data": d["payload"]}, default=str).encode()
                ts = str(int(datetime.now(timezone.utc).timestamp()))
                sig = hmac.new(decrypt(d["secret_enc"]).encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
                attempts = d["attempts"] + 1
                try:
                    # SSRF guard: resolve + vet + pin the IP (Host/SNI keep the name); redirects are not followed
                    url, extra_headers, extensions = await pinned_request_args(d["target_url"])
                    r = await client.post(url, content=body, extensions=extensions, headers={
                        "Content-Type": "application/json", "X-ERP-Event": d["event_code"], "X-ERP-Timestamp": ts,
                        "X-ERP-Signature": f"sha256={sig}", **extra_headers})
                    ok, code, excerpt = 200 <= r.status_code < 300, r.status_code, r.text[:300]
                except UnsafeTarget as e:
                    ok, code, excerpt = False, None, f"blocked: {e}"[:300]
                    attempts = MAX_ATTEMPTS   # permanent
                except (httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
                    ok, code, excerpt = False, None, str(e)[:300]
                status = "DELIVERED" if ok else ("FAILED" if attempts >= MAX_ATTEMPTS else "PENDING")
                await db.exec("""UPDATE api.webhook_delivery SET status = :s, http_status = :c, attempts = :a,
                                 response_excerpt = :x, next_attempt_at = now() + make_interval(secs => :b) WHERE id = :id""",
                              s=status, c=code, a=attempts, x=excerpt, b=_backoff(attempts), id=d["id"])
        return len(rows)


async def run_jobs(tenant_id: str, batch: int = 5) -> int:
    async with system_tx(tenant_id) as db:
        jobs = await db.all("""UPDATE fnd.job SET status = 'RUNNING', locked_by = :w, locked_at = now(), attempts = attempts + 1
                               WHERE id IN (SELECT id FROM fnd.job WHERE status = 'QUEUED' AND run_after <= now()
                                            ORDER BY priority, run_after LIMIT :n FOR UPDATE SKIP LOCKED)
                               RETURNING *""", w=WORKER_ID, n=batch)
    for job in jobs:
        err = None
        try:
            await _run_job(tenant_id, job)
        except Exception as e:  # noqa: BLE001 - recorded on the job
            log.exception("job %s failed", job["id"])
            err = f"{type(e).__name__}: {getattr(e, 'message', str(e))}"[:500]
        async with system_tx(tenant_id) as db:
            if err is None:
                await db.exec("UPDATE fnd.job SET status = 'DONE', finished_at = now(), last_error = NULL WHERE id = :id", id=job["id"])
            else:
                retry = job["attempts"] < job["max_attempts"]
                await db.exec("""UPDATE fnd.job SET status = :s, last_error = :e, locked_by = NULL,
                                 run_after = now() + make_interval(secs => :b),
                                 finished_at = CASE WHEN :s = 'FAILED' THEN now() END WHERE id = :id""",
                              s="QUEUED" if retry else "FAILED", e=err, b=_backoff(job["attempts"]), id=job["id"])
                if not retry and job["job_type"] == "import.run":
                    await db.exec("UPDATE imp.job SET status = 'FAILED', finished_at = now() WHERE id = CAST(:id AS uuid)",
                                  id=job["payload"].get("import_job_id"))
    return len(jobs)


async def _run_job(tenant_id: str, job: dict) -> None:
    if job["job_type"] == "import.run":
        from app.platform.imports.service import run_job as run_import
        user_id = job["payload"]["user_id"]
        async with system_tx(tenant_id, user_id) as db:
            active = await db.val("""SELECT status = 'ACTIVE' AND (locked_until IS NULL OR locked_until <= now())
                                     FROM sec.app_user WHERE id = :id""", id=user_id)
            if not active:
                raise RuntimeError("uploader is no longer active")
            privs = await effective_privileges(db, user_id)   # the uploader's privileges, evaluated now
            if "gl.all_ledgers" in privs:
                await db.set_context(tenant_id, user_id, True)
            ctx = Ctx(db=db, tenant_id=tenant_id, user_id=user_id, username="worker", privileges=frozenset(privs))
            await run_import(ctx, job["payload"]["import_job_id"])
    else:
        raise RuntimeError(f"unknown job type {job['job_type']}")


async def tick() -> int:
    work = 0
    for t in await tenants():
        for fn in (process_outbox, deliver_messages, deliver_webhooks, run_jobs):
            try:
                work += await fn(t)
            except Exception:  # noqa: BLE001 - keep the loop alive
                log.exception("%s failed for tenant %s", fn.__name__, t)
    return work


async def main() -> None:
    s = get_settings()
    setup_logging(s.log_level)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    log.info("worker %s started", WORKER_ID)
    while not stop.is_set():
        did = await tick()
        if not did:
            try:
                await asyncio.wait_for(stop.wait(), timeout=s.worker_poll_seconds)
            except asyncio.TimeoutError:
                pass
    await dispose_engine()
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
