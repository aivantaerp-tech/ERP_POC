-- =====================================================================
-- Migration 002: General Ledger (first business module)
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS gl;

CREATE TABLE gl.calendar (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,
  name          text NOT NULL,
  UNIQUE (tenant_id, code)
);
CREATE TABLE gl.ledger (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,
  name          text NOT NULL,
  ledger_type   text NOT NULL DEFAULT 'PRIMARY' CHECK (ledger_type IN ('PRIMARY','SECONDARY','REPORTING')),
  coa_structure_id uuid NOT NULL REFERENCES fnd.kff_structure(id),   -- chart of accounts (KFF)
  calendar_id   uuid NOT NULL REFERENCES gl.calendar(id),
  currency_code char(3) NOT NULL REFERENCES fnd.currency(code),
  legal_entity_id uuid REFERENCES fnd.organization(id),
  retained_earnings_ccid uuid REFERENCES fnd.code_combination(id),
  suspense_ccid uuid REFERENCES fnd.code_combination(id),
  attributes    jsonb NOT NULL DEFAULT '{}',
  UNIQUE (tenant_id, code)
);
CREATE TABLE gl.period (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  calendar_id   uuid NOT NULL REFERENCES gl.calendar(id) ON DELETE CASCADE,
  name          text NOT NULL,                         -- 'JAN-27'
  fiscal_year   int NOT NULL,
  period_num    smallint NOT NULL,
  start_date    date NOT NULL,
  end_date      date NOT NULL,
  is_adjusting  boolean NOT NULL DEFAULT false,
  UNIQUE (calendar_id, name),
  CHECK (end_date >= start_date)
);
-- Period status is per ledger (one calendar shared by many ledgers)
CREATE TABLE gl.period_status (
  ledger_id     uuid NOT NULL REFERENCES gl.ledger(id) ON DELETE CASCADE,
  period_id     uuid NOT NULL REFERENCES gl.period(id) ON DELETE CASCADE,
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  status        text NOT NULL DEFAULT 'NEVER_OPENED' CHECK (status IN ('NEVER_OPENED','FUTURE','OPEN','CLOSED','PERMANENTLY_CLOSED')),
  changed_by    uuid,
  changed_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ledger_id, period_id)
);
CREATE TABLE gl.journal_source   (code text PRIMARY KEY, name text NOT NULL);   -- MANUAL, AP, AR, FA, CM, IMPORT
CREATE TABLE gl.journal_category (code text PRIMARY KEY, name text NOT NULL);   -- ADJUSTMENT, ACCRUAL, PAYROLL...

CREATE TABLE gl.exchange_rate (
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  from_currency char(3) NOT NULL REFERENCES fnd.currency(code),
  to_currency   char(3) NOT NULL REFERENCES fnd.currency(code),
  rate_type     text NOT NULL DEFAULT 'CORPORATE',
  rate_date     date NOT NULL,
  rate          numeric(28,10) NOT NULL CHECK (rate > 0),
  PRIMARY KEY (tenant_id, from_currency, to_currency, rate_type, rate_date)
);

CREATE TABLE gl.journal_header (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  ledger_id     uuid NOT NULL REFERENCES gl.ledger(id),
  period_id     uuid NOT NULL REFERENCES gl.period(id),
  journal_no    text NOT NULL,                         -- from fnd.doc_sequence 'GL_JOURNAL'
  name          text NOT NULL,
  description   text,
  source_code   text NOT NULL REFERENCES gl.journal_source(code),
  category_code text NOT NULL REFERENCES gl.journal_category(code),
  accounting_date date NOT NULL,
  currency_code char(3) NOT NULL REFERENCES fnd.currency(code),
  rate_type     text,
  exchange_rate numeric(28,10) NOT NULL DEFAULT 1,
  status        text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PENDING_APPROVAL','APPROVED','REJECTED','POSTED','REVERSED')),
  total_dr      numeric(20,2) NOT NULL DEFAULT 0,      -- in entered currency
  total_cr      numeric(20,2) NOT NULL DEFAULT 0,
  reversal_of_id uuid REFERENCES gl.journal_header(id),
  source_entity_code text,                             -- drill-back to subledger document
  source_entity_id uuid,
  wf_instance_id uuid REFERENCES wf.instance(id),
  posted_at     timestamptz,
  posted_by     uuid,
  attributes    jsonb NOT NULL DEFAULT '{}',           -- DFF
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  updated_by    uuid,
  row_version   int NOT NULL DEFAULT 1,
  UNIQUE (tenant_id, journal_no)
);
CREATE TABLE gl.journal_line (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  header_id     uuid NOT NULL REFERENCES gl.journal_header(id) ON DELETE CASCADE,
  line_no       int NOT NULL,
  ccid          uuid NOT NULL REFERENCES fnd.code_combination(id),
  entered_dr    numeric(20,2) CHECK (entered_dr >= 0),
  entered_cr    numeric(20,2) CHECK (entered_cr >= 0),
  accounted_dr  numeric(20,2) CHECK (accounted_dr >= 0),   -- in ledger currency
  accounted_cr  numeric(20,2) CHECK (accounted_cr >= 0),
  description   text,
  attributes    jsonb NOT NULL DEFAULT '{}',
  UNIQUE (header_id, line_no),
  CHECK ((coalesce(entered_dr,0) = 0) <> (coalesce(entered_cr,0) = 0))   -- exactly one side
);
-- Balances: one row per ledger/account/period/currency, updated at posting
CREATE TABLE gl.balance (
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  ledger_id     uuid NOT NULL REFERENCES gl.ledger(id),
  ccid          uuid NOT NULL REFERENCES fnd.code_combination(id),
  period_id     uuid NOT NULL REFERENCES gl.period(id),
  currency_code char(3) NOT NULL,
  period_dr     numeric(20,2) NOT NULL DEFAULT 0,
  period_cr     numeric(20,2) NOT NULL DEFAULT 0,
  begin_balance numeric(20,2) NOT NULL DEFAULT 0,
  PRIMARY KEY (ledger_id, ccid, period_id, currency_code)
);

-- Journal header must balance before it leaves DRAFT
CREATE OR REPLACE FUNCTION gl.check_balanced() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status IN ('PENDING_APPROVAL','APPROVED','POSTED') AND NEW.total_dr <> NEW.total_cr THEN
    RAISE EXCEPTION 'Journal % is not balanced (Dr % / Cr %)', NEW.journal_no, NEW.total_dr, NEW.total_cr
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.status = 'POSTED' AND NEW.status NOT IN ('POSTED','REVERSED') THEN
    RAISE EXCEPTION 'Posted journal % cannot change status to %', NEW.journal_no, NEW.status;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_gl_balanced BEFORE UPDATE OF status ON gl.journal_header
  FOR EACH ROW EXECUTE FUNCTION gl.check_balanced();
CREATE TRIGGER trg_touch BEFORE UPDATE ON gl.journal_header FOR EACH ROW EXECUTE FUNCTION fnd.touch_row();

-- Posted lines are immutable
CREATE OR REPLACE FUNCTION gl.protect_posted_lines() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE st text;
BEGIN
  SELECT status INTO st FROM gl.journal_header WHERE id = coalesce(OLD.header_id, NEW.header_id);
  IF st IN ('POSTED','REVERSED','PENDING_APPROVAL','APPROVED') THEN
    RAISE EXCEPTION 'Lines of a % journal cannot be changed', st;
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER trg_gl_line_lock BEFORE INSERT OR UPDATE OR DELETE ON gl.journal_line
  FOR EACH ROW EXECUTE FUNCTION gl.protect_posted_lines();

CREATE INDEX ON gl.journal_header (tenant_id, ledger_id, period_id, status);
CREATE INDEX ON gl.journal_header USING gin (attributes jsonb_path_ops);
CREATE INDEX ON gl.journal_line (ccid);
CREATE INDEX ON gl.balance (tenant_id, ledger_id, period_id);

-- Trial balance view (respects RLS of underlying tables)
CREATE OR REPLACE VIEW gl.v_trial_balance WITH (security_invoker = true) AS
SELECT b.tenant_id, b.ledger_id, p.name AS period_name, p.fiscal_year, p.period_num,
       cc.concatenated AS account, cc.account_type, b.currency_code,
       b.begin_balance, b.period_dr, b.period_cr,
       b.begin_balance + b.period_dr - b.period_cr AS end_balance
FROM gl.balance b
JOIN gl.period p ON p.id = b.period_id
JOIN fnd.code_combination cc ON cc.id = b.ccid;
