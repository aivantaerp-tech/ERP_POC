"""Authentication service: login, refresh-token rotation, password changes."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.core.config import get_settings
from app.core.context import audit, effective_privileges
from app.core.db import DB
from app.core.errors import AppError
from app.core.security import (DEFAULT_POLICY, create_access_token, hash_password, new_opaque_token,
                               policy_violations, sha256_hex, verify_password)


async def load_policy(db: DB) -> dict:
    row = await db.one("SELECT * FROM sec.password_policy WHERE tenant_id = fnd.current_tenant()")
    if not row:
        return dict(DEFAULT_POLICY)
    return {k: row[k] for k in DEFAULT_POLICY}


async def user_payload(db: DB, user_id) -> dict:
    u = await db.one("""SELECT id, username::text AS username, display_name, email::text AS email,
                               must_change_password, locale FROM sec.app_user WHERE id = :id""", id=user_id)
    privs = await effective_privileges(db, user_id)
    return {"id": str(u["id"]), "username": u["username"], "display_name": u["display_name"],
            "email": u["email"], "locale": u["locale"],
            "must_change_password": u["must_change_password"], "privileges": sorted(privs)}


async def issue_tokens(db: DB, user_id, tenant_id, family_id=None, user_agent=None, ip=None) -> dict:
    s = get_settings()
    access, exp = create_access_token(str(user_id), str(tenant_id))
    refresh = new_opaque_token()
    await db.exec(
        """INSERT INTO sec.refresh_token (user_id, token_hash, family_id, expires_at, user_agent, ip_address)
           VALUES (:u, :h, :f, :e, :ua, CAST(:ip AS inet))""",
        u=user_id, h=sha256_hex(refresh), f=family_id or uuid.uuid4(),
        e=datetime.now(timezone.utc) + timedelta(days=s.refresh_token_days), ua=(user_agent or "")[:300], ip=ip)
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": exp,
            "user": await user_payload(db, user_id)}


async def set_password(db: DB, user_id, new_password: str, *, must_change: bool, check_history: bool,
                       policy: dict) -> None:
    errs = policy_violations(new_password, policy)
    if errs:
        raise AppError(422, "PASSWORD_POLICY", "Password does not meet the policy", {"password": errs})
    if check_history:
        cur = await db.val("SELECT password_hash FROM sec.app_user WHERE id = :id", id=user_id)
        hist = await db.all("""SELECT password_hash FROM sec.password_history WHERE user_id = :id
                               ORDER BY changed_at DESC LIMIT :n""", id=user_id, n=policy["history_count"])
        hashes = [cur] + [h["password_hash"] for h in hist]
        if any(h and verify_password(new_password, h) for h in hashes):
            raise AppError(422, "PASSWORD_REUSED",
                           f"Password was used recently (last {policy['history_count']} passwords)")
    new_hash = hash_password(new_password)
    await db.exec("""UPDATE sec.app_user SET password_hash = :h, password_changed_at = now(),
                     must_change_password = :m, failed_logins = 0, locked_until = NULL WHERE id = :id""",
                  h=new_hash, m=must_change, id=user_id)
    await db.exec("INSERT INTO sec.password_history (user_id, password_hash) VALUES (:id, :h)", id=user_id, h=new_hash)


async def revoke_user_tokens(db: DB, user_id) -> None:
    await db.exec("UPDATE sec.refresh_token SET revoked_at = now() WHERE user_id = :u AND revoked_at IS NULL",
                  u=user_id)
