-- =====================================================================
-- Migration 006: QA hardening (QA reviewer, day 1)
--  1. Login bookkeeping must not bump sec.app_user.row_version.
--     Every login wrote failed_logins/locked_until/last_login_at, the generic
--     fnd.touch_row() trigger bumped row_version, and an admin editing that
--     user got a spurious 409 STALE_ROW. sec.app_user now uses its own touch
--     trigger that ignores changes limited to those bookkeeping columns.
--  2. Tables without tenant_id were isolated only by application joins.
--     They now get RLS policies that require the PARENT row to be visible
--     (the parent is itself tenant-scoped by RLS, so EXISTS(...) is false for
--     another tenant's rows). Each check is a primary-key lookup.
--     The SECURITY DEFINER resolver functions of 005 are owned by
--     erp_resolver (BYPASSRLS) and keep working before the tenant is known.
-- =====================================================================

-- ---------------------------------------------------------------- 1
CREATE OR REPLACE FUNCTION sec.touch_app_user() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  -- columns written by login / lockout bookkeeping only
  bookkeeping constant text[] := ARRAY['failed_logins','locked_until','last_login_at',
                                       'updated_at','updated_by','row_version'];
BEGIN
  IF (to_jsonb(NEW) - bookkeeping) = (to_jsonb(OLD) - bookkeeping) THEN
    RETURN NEW;            -- nothing an editor cares about changed: keep row_version
  END IF;
  NEW.updated_at := now();
  NEW.updated_by := fnd.current_user_id();
  NEW.row_version := OLD.row_version + 1;
  RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_touch ON sec.app_user;
CREATE TRIGGER trg_touch BEFORE UPDATE ON sec.app_user FOR EACH ROW EXECUTE FUNCTION sec.touch_app_user();

-- ---------------------------------------------------------------- 2
ALTER TABLE sec.user_role ENABLE ROW LEVEL SECURITY;
ALTER TABLE sec.user_role FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON sec.user_role
  USING (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id))
  WITH CHECK (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id)
              AND EXISTS (SELECT 1 FROM sec.role r WHERE r.id = role_id));

ALTER TABLE sec.role_privilege ENABLE ROW LEVEL SECURITY;
ALTER TABLE sec.role_privilege FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON sec.role_privilege
  USING (EXISTS (SELECT 1 FROM sec.role r WHERE r.id = role_id))
  WITH CHECK (EXISTS (SELECT 1 FROM sec.role r WHERE r.id = role_id));

ALTER TABLE sec.role_inheritance ENABLE ROW LEVEL SECURITY;
ALTER TABLE sec.role_inheritance FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON sec.role_inheritance
  USING (EXISTS (SELECT 1 FROM sec.role r WHERE r.id = parent_role_id))
  WITH CHECK (EXISTS (SELECT 1 FROM sec.role r WHERE r.id = parent_role_id)
              AND EXISTS (SELECT 1 FROM sec.role r WHERE r.id = child_role_id));

ALTER TABLE sec.password_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE sec.password_history FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON sec.password_history
  USING (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id))
  WITH CHECK (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id));

ALTER TABLE sec.refresh_token ENABLE ROW LEVEL SECURITY;
ALTER TABLE sec.refresh_token FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON sec.refresh_token
  USING (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id))
  WITH CHECK (EXISTS (SELECT 1 FROM sec.app_user u WHERE u.id = user_id));

ALTER TABLE api.key ENABLE ROW LEVEL SECURITY;
ALTER TABLE api.key FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON api.key
  USING (EXISTS (SELECT 1 FROM api.client c WHERE c.id = client_id))
  WITH CHECK (EXISTS (SELECT 1 FROM api.client c WHERE c.id = client_id));

ALTER TABLE api.webhook_delivery ENABLE ROW LEVEL SECURITY;
ALTER TABLE api.webhook_delivery FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON api.webhook_delivery
  USING (EXISTS (SELECT 1 FROM api.webhook_subscription s WHERE s.id = subscription_id))
  WITH CHECK (EXISTS (SELECT 1 FROM api.webhook_subscription s WHERE s.id = subscription_id));

ALTER TABLE imp.job_row ENABLE ROW LEVEL SECURITY;
ALTER TABLE imp.job_row FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_via_parent ON imp.job_row
  USING (EXISTS (SELECT 1 FROM imp.job j WHERE j.id = job_id))
  WITH CHECK (EXISTS (SELECT 1 FROM imp.job j WHERE j.id = job_id));

-- Supporting index for the role_inheritance child lookups
CREATE INDEX IF NOT EXISTS role_inheritance_child_idx ON sec.role_inheritance (child_role_id);
CREATE INDEX IF NOT EXISTS refresh_token_user_idx ON sec.refresh_token (user_id);
CREATE INDEX IF NOT EXISTS api_key_client_idx ON api.key (client_id);
