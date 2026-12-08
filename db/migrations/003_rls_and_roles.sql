-- =====================================================================
-- Migration 003: Row-level security + database roles
--   erp_owner : owns objects, runs migrations (never used by the app)
--   erp_app   : the API/worker login; subject to RLS
--   erp_report: read-only BI/reporting login (read replica in production)
-- =====================================================================
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_app') THEN CREATE ROLE erp_app NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_report') THEN CREATE ROLE erp_report NOLOGIN; END IF;
END $$;

-- Enable tenant isolation on every table that has a tenant_id column
DO $$
DECLARE r record;
BEGIN
  FOR r IN
    SELECT c.table_schema, c.table_name
    FROM information_schema.columns c
    JOIN information_schema.tables t USING (table_schema, table_name)
    WHERE c.column_name = 'tenant_id'
      AND t.table_type = 'BASE TABLE'
      AND c.table_schema IN ('fnd','sec','wf','ntf','api','imp','gl')
      AND c.table_name NOT IN ('audit_log_default')
  LOOP
    EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', r.table_schema, r.table_name);
    EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', r.table_schema, r.table_name);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %I.%I
                     USING (tenant_id = fnd.current_tenant())
                     WITH CHECK (tenant_id = fnd.current_tenant())$p$, r.table_schema, r.table_name);
  END LOOP;
END $$;

-- Ledger data-access security on GL: a user only sees ledgers granted in sec.data_access
-- (users holding privilege 'gl.all_ledgers' bypass via app.all_ledgers = 'on')
CREATE OR REPLACE FUNCTION gl.can_see_ledger(p_ledger uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT current_setting('app.all_ledgers', true) = 'on'
      OR EXISTS (SELECT 1 FROM sec.data_access d
                 WHERE d.user_id = nullif(current_setting('app.user_id', true),'')::uuid
                   AND d.scope_type = 'LEDGER' AND d.scope_id = p_ledger)
$$;
CREATE POLICY ledger_access ON gl.journal_header AS RESTRICTIVE USING (gl.can_see_ledger(ledger_id));
CREATE POLICY ledger_access ON gl.balance        AS RESTRICTIVE USING (gl.can_see_ledger(ledger_id));

GRANT USAGE ON SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app, erp_report;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA fnd, sec, wf, ntf, api, imp, gl TO erp_app;
GRANT SELECT ON ALL TABLES IN SCHEMA fnd, gl, wf TO erp_report;
REVOKE SELECT ON sec.app_user, sec.refresh_token, sec.password_history FROM erp_report;
-- Audit log is append-only for the app
REVOKE UPDATE, DELETE ON fnd.audit_log FROM erp_app;
