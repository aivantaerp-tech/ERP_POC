-- =====================================================================
-- Migration 005: backend support (Backend engineer)
-- Why: a few lookups must happen BEFORE the tenant is known, but the
-- tables involved are tenant-scoped with FORCE RLS:
--   * X-API-Key  -> api.key (no tenant_id) joins api.client (RLS)
--   * /auth/refresh -> sec.refresh_token (no tenant_id) joins sec.app_user (RLS)
--   * login failures for an unknown tenant code must still reach fnd.audit_log
-- We expose three narrow SECURITY DEFINER functions owned by a dedicated
-- NOLOGIN BYPASSRLS role (erp_resolver, created by scripts/setup_db.sh) that
-- only has the grants these functions need. The app role itself never bypasses RLS.
-- Also: the audit_log default partition is not RLS-protected (excluded in 003), so
-- direct access to it is revoked; the app reads the parent table only.
-- =====================================================================
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_resolver') THEN
    RAISE EXCEPTION 'role erp_resolver missing: run scripts/setup_db.sh (it is created by a superuser)';
  END IF;
END $$;

GRANT USAGE ON SCHEMA fnd, sec, api TO erp_resolver;
GRANT SELECT ON api.key, api.client, sec.refresh_token, sec.app_user TO erp_resolver;
GRANT INSERT ON fnd.audit_log TO erp_resolver;

CREATE OR REPLACE FUNCTION api.resolve_key(p_prefix text)
RETURNS TABLE (key_id uuid, client_id uuid, tenant_id uuid, key_hash text, scopes text[],
               expires_at timestamptz, revoked_at timestamptz, run_as_user_id uuid,
               client_enabled boolean, allowed_ips cidr[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT k.id, k.client_id, c.tenant_id, k.key_hash, k.scopes, k.expires_at, k.revoked_at,
         c.run_as_user_id, c.is_enabled, c.allowed_ips
  FROM api.key k JOIN api.client c ON c.id = k.client_id
  WHERE k.key_prefix = p_prefix
$$;

CREATE OR REPLACE FUNCTION sec.resolve_refresh_token(p_hash text)
RETURNS TABLE (token_id uuid, user_id uuid, tenant_id uuid, family_id uuid,
               expires_at timestamptz, revoked_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT t.id, t.user_id, u.tenant_id, t.family_id, t.expires_at, t.revoked_at
  FROM sec.refresh_token t JOIN sec.app_user u ON u.id = t.user_id
  WHERE t.token_hash = p_hash
$$;

-- Tenant-less audit entries (e.g. LOGIN_FAILED for an unknown tenant code)
CREATE OR REPLACE FUNCTION fnd.audit_unscoped(p_action text, p_entity_code text, p_new jsonb,
                                              p_ip inet, p_request_id text)
RETURNS void LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
  INSERT INTO fnd.audit_log (tenant_id, action, entity_code, new_values, ip_address, request_id)
  VALUES (NULL, p_action, p_entity_code, p_new, p_ip, p_request_id)
$$;

-- erp_resolver needs CREATE on the schema to own objects there; granted only for the ALTER
GRANT CREATE ON SCHEMA fnd, sec, api TO erp_resolver;
ALTER FUNCTION api.resolve_key(text) OWNER TO erp_resolver;
ALTER FUNCTION sec.resolve_refresh_token(text) OWNER TO erp_resolver;
ALTER FUNCTION fnd.audit_unscoped(text, text, jsonb, inet, text) OWNER TO erp_resolver;
REVOKE CREATE ON SCHEMA fnd, sec, api FROM erp_resolver;
REVOKE ALL ON FUNCTION api.resolve_key(text), sec.resolve_refresh_token(text),
              fnd.audit_unscoped(text, text, jsonb, inet, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.resolve_key(text), sec.resolve_refresh_token(text),
              fnd.audit_unscoped(text, text, jsonb, inet, text) TO erp_app;

-- The default audit partition has no RLS (003 excludes it): block direct reads.
REVOKE ALL ON fnd.audit_log_default FROM erp_app, erp_report;

-- Lines must be read per header; helps the worker and trial balance
CREATE INDEX IF NOT EXISTS journal_line_header_idx ON gl.journal_line (header_id);
CREATE INDEX IF NOT EXISTS event_outbox_tenant_pending_idx ON fnd.event_outbox (tenant_id, id) WHERE processed_at IS NULL;
