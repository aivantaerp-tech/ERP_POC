-- =====================================================================
-- Migration 007: ledger data-access for journal lines (QA reviewer, day 1)
--  * gl.journal_line had only the tenant policy: lines of journals in a
--    ledger the user is not granted were readable/updatable in SQL. A
--    RESTRICTIVE policy now requires the header to be visible (the header
--    carries the ledger_access policy).
--  * gl.protect_posted_lines() read the header under the caller's RLS; a
--    hidden header gave status NULL and the posted-line guard did nothing.
--    It now runs as erp_resolver (BYPASSRLS, NOLOGIN, SELECT-only grant), so
--    it always sees the real status, and it fails closed if the header is
--    missing.
-- =====================================================================
CREATE POLICY ledger_access ON gl.journal_line AS RESTRICTIVE
  USING (EXISTS (SELECT 1 FROM gl.journal_header h WHERE h.id = header_id))
  WITH CHECK (EXISTS (SELECT 1 FROM gl.journal_header h WHERE h.id = header_id));

GRANT USAGE ON SCHEMA gl TO erp_resolver;
GRANT SELECT ON gl.journal_header TO erp_resolver;

CREATE OR REPLACE FUNCTION gl.protect_posted_lines() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE st text;
BEGIN
  SELECT h.status INTO st FROM gl.journal_header h WHERE h.id = coalesce(OLD.header_id, NEW.header_id);
  IF st IS NULL AND TG_OP <> 'DELETE' THEN
    RAISE EXCEPTION 'Journal header not found for line';
  END IF;
  IF st IN ('POSTED','REVERSED','PENDING_APPROVAL','APPROVED') THEN
    RAISE EXCEPTION 'Lines of a % journal cannot be changed', st;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$;

GRANT CREATE ON SCHEMA gl TO erp_resolver;
ALTER FUNCTION gl.protect_posted_lines() OWNER TO erp_resolver;
REVOKE CREATE ON SCHEMA gl FROM erp_resolver;
REVOKE ALL ON FUNCTION gl.protect_posted_lines() FROM PUBLIC;

-- A POSTED / REVERSED header is immutable except for the POSTED -> REVERSED status change
-- (amounts, period, ledger, dates ... were only protected by application code).
CREATE OR REPLACE FUNCTION gl.protect_posted_header() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  volatile_cols constant text[] := ARRAY['status','updated_at','updated_by','row_version'];
BEGIN
  IF OLD.status IN ('POSTED','REVERSED') THEN
    IF (to_jsonb(NEW) - volatile_cols) <> (to_jsonb(OLD) - volatile_cols) THEN
      RAISE EXCEPTION 'Posted journal % cannot be changed', OLD.journal_no;
    END IF;
    IF NEW.status <> OLD.status AND NOT (OLD.status = 'POSTED' AND NEW.status = 'REVERSED') THEN
      RAISE EXCEPTION 'Posted journal % cannot change status to %', OLD.journal_no, NEW.status;
    END IF;
  END IF;
  RETURN NEW;
END $$;
-- name sorts before trg_touch so it sees the row before the version bump (either order is correct)
CREATE TRIGGER trg_gl_posted_header BEFORE UPDATE ON gl.journal_header
  FOR EACH ROW EXECUTE FUNCTION gl.protect_posted_header();
