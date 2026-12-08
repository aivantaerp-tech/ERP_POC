-- =====================================================================
-- ERP Platform - Migration 001: platform core (Lead deliverable)
-- PostgreSQL 15+ . All tables are tenant-scoped and protected by RLS.
-- The API sets per transaction:  SET LOCAL app.tenant_id = '<uuid>';
--                                SET LOCAL app.user_id   = '<uuid>';
-- =====================================================================
CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS citext;     -- case-insensitive usernames/emails

CREATE SCHEMA IF NOT EXISTS fnd;   -- foundation: tenants, orgs, lookups, flexfields, sequences, audit
CREATE SCHEMA IF NOT EXISTS sec;   -- security: users, roles, privileges, sessions
CREATE SCHEMA IF NOT EXISTS wf;    -- workflow engine
CREATE SCHEMA IF NOT EXISTS ntf;   -- notifications (email, in-app, SMS, WhatsApp)
CREATE SCHEMA IF NOT EXISTS api;   -- integration hub: API clients, keys, webhooks
CREATE SCHEMA IF NOT EXISTS imp;   -- spreadsheet import jobs

-- Helper: current tenant / user from the session (NULL-safe)
CREATE OR REPLACE FUNCTION fnd.current_tenant() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;
CREATE OR REPLACE FUNCTION fnd.current_user_id() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;

-- Generic updated_at / version trigger (optimistic locking)
CREATE OR REPLACE FUNCTION fnd.touch_row() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  NEW.updated_by := fnd.current_user_id();
  NEW.row_version := OLD.row_version + 1;
  RETURN NEW;
END $$;

-- ---------------------------------------------------------------------
-- FND: tenants and organization structure
-- ---------------------------------------------------------------------
CREATE TABLE fnd.tenant (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code          text NOT NULL UNIQUE,
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','SUSPENDED')),
  settings      jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- Organization tree: legal entity > business unit > operating unit / inventory org / department
CREATE TABLE fnd.organization (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  parent_id     uuid REFERENCES fnd.organization(id),
  org_type      text NOT NULL CHECK (org_type IN ('LEGAL_ENTITY','BUSINESS_UNIT','OPERATING_UNIT','INVENTORY_ORG','DEPARTMENT','BRANCH')),
  code          text NOT NULL,
  name          text NOT NULL,
  currency_code char(3),
  country_code  char(2),
  tax_reg_no    text,
  is_active     boolean NOT NULL DEFAULT true,
  attributes    jsonb NOT NULL DEFAULT '{}',          -- DFF values
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  updated_by    uuid,
  row_version   int NOT NULL DEFAULT 1,
  UNIQUE (tenant_id, code)
);

CREATE TABLE fnd.currency (
  code          char(3) PRIMARY KEY,
  name          text NOT NULL,
  precision     smallint NOT NULL DEFAULT 2
);

-- Lookups (value lists) - used for statuses, types, and DFF/KFF validation
CREATE TABLE fnd.lookup_type (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,
  name          text NOT NULL,
  is_system     boolean NOT NULL DEFAULT false,
  UNIQUE (tenant_id, code)
);
CREATE TABLE fnd.lookup_value (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  lookup_type_id uuid NOT NULL REFERENCES fnd.lookup_type(id) ON DELETE CASCADE,
  code          text NOT NULL,
  meaning       text NOT NULL,
  parent_code   text,                                  -- hierarchical values
  sort_order    int NOT NULL DEFAULT 0,
  is_enabled    boolean NOT NULL DEFAULT true,
  valid_from    date,
  valid_to      date,
  UNIQUE (lookup_type_id, code)
);

-- ---------------------------------------------------------------------
-- FND: Descriptive Flexfields (DFF) - add fields to any entity at runtime.
-- Values are stored in the entity's `attributes` jsonb column (GIN indexed).
-- ---------------------------------------------------------------------
CREATE TABLE fnd.flex_entity (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entity_code   text NOT NULL UNIQUE,      -- e.g. 'gl.journal_header', 'fnd.organization'
  table_name    text NOT NULL,             -- physical table holding the attributes column
  context_column text,                     -- column that selects the DFF context (e.g. journal_category)
  description   text
);
CREATE TABLE fnd.flex_field (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  flex_entity_id uuid NOT NULL REFERENCES fnd.flex_entity(id),
  context_code  text NOT NULL DEFAULT 'GLOBAL',        -- GLOBAL = always shown
  field_code    text NOT NULL CHECK (field_code ~ '^[a-z][a-z0-9_]{0,62}$'),
  label         text NOT NULL,
  data_type     text NOT NULL CHECK (data_type IN ('TEXT','NUMBER','DATE','BOOLEAN','LOOKUP','REFERENCE')),
  lookup_type_id uuid REFERENCES fnd.lookup_type(id),  -- when data_type = LOOKUP
  ref_entity    text,                                  -- when data_type = REFERENCE
  is_required   boolean NOT NULL DEFAULT false,
  max_length    int,
  min_value     numeric,
  max_value     numeric,
  regex         text,
  default_value text,
  display_order int NOT NULL DEFAULT 0,
  is_enabled    boolean NOT NULL DEFAULT true,
  is_searchable boolean NOT NULL DEFAULT false,        -- creates an expression index when true
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid,
  UNIQUE (tenant_id, flex_entity_id, context_code, field_code)
);

-- ---------------------------------------------------------------------
-- FND: Key Flexfields (KFF) - segmented codes (chart of accounts, item category, etc.)
-- ---------------------------------------------------------------------
CREATE TABLE fnd.kff_structure (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  kff_code      text NOT NULL,                         -- 'GL#', 'ITEM_CAT', 'ASSET_KEY'
  code          text NOT NULL,                         -- structure code, e.g. 'CORP_COA'
  name          text NOT NULL,
  delimiter     char(1) NOT NULL DEFAULT '-',
  is_frozen     boolean NOT NULL DEFAULT false,        -- frozen once combinations exist
  UNIQUE (tenant_id, kff_code, code)
);
CREATE TABLE fnd.kff_segment (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  structure_id  uuid NOT NULL REFERENCES fnd.kff_structure(id) ON DELETE CASCADE,
  segment_num   smallint NOT NULL CHECK (segment_num BETWEEN 1 AND 30),
  code          text NOT NULL,                         -- 'COMPANY','COST_CENTER','ACCOUNT'
  name          text NOT NULL,
  qualifier     text,                                  -- 'BALANCING','NATURAL_ACCOUNT','COST_CENTER'
  value_length  smallint NOT NULL,
  is_required   boolean NOT NULL DEFAULT true,
  UNIQUE (structure_id, segment_num),
  UNIQUE (structure_id, code)
);
CREATE TABLE fnd.kff_segment_value (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  segment_id    uuid NOT NULL REFERENCES fnd.kff_segment(id) ON DELETE CASCADE,
  value         text NOT NULL,
  description   text NOT NULL,
  parent_value  text,                                  -- rollup hierarchy
  is_summary    boolean NOT NULL DEFAULT false,        -- parent values cannot be posted to
  account_type  text CHECK (account_type IN ('ASSET','LIABILITY','EQUITY','REVENUE','EXPENSE')),
  allow_posting boolean NOT NULL DEFAULT true,
  is_enabled    boolean NOT NULL DEFAULT true,
  valid_from    date,
  valid_to      date,
  attributes    jsonb NOT NULL DEFAULT '{}',
  UNIQUE (segment_id, value)
);
-- Cross-validation rules: block invalid segment combinations
CREATE TABLE fnd.kff_cross_validation_rule (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  structure_id  uuid NOT NULL REFERENCES fnd.kff_structure(id) ON DELETE CASCADE,
  name          text NOT NULL,
  include_filter jsonb NOT NULL,                       -- {"COMPANY":["01"],"ACCOUNT":{"from":"4000","to":"4999"}}
  exclude_filter jsonb NOT NULL,
  error_message text NOT NULL,
  is_enabled    boolean NOT NULL DEFAULT true
);
CREATE TABLE fnd.code_combination (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  structure_id  uuid NOT NULL REFERENCES fnd.kff_structure(id),
  concatenated  text NOT NULL,                         -- '01-1000-4100-000'
  segments      text[] NOT NULL,                       -- one element per segment_num
  account_type  text,
  is_enabled    boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (structure_id, concatenated)
);

-- Document sequences (gapless where legally required)
CREATE TABLE fnd.doc_sequence (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,                         -- 'GL_JOURNAL','AR_INVOICE'
  prefix        text NOT NULL DEFAULT '',
  next_value    bigint NOT NULL DEFAULT 1,
  pad_length    smallint NOT NULL DEFAULT 6,
  is_gapless    boolean NOT NULL DEFAULT true,
  UNIQUE (tenant_id, code)
);

-- Attachments (files live in S3-compatible object storage: MinIO on-prem, S3/Blob in cloud)
CREATE TABLE fnd.attachment (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  entity_code   text NOT NULL,
  entity_id     uuid NOT NULL,
  file_name     text NOT NULL,
  content_type  text NOT NULL,
  size_bytes    bigint NOT NULL,
  storage_key   text NOT NULL,
  sha256        text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid
);

-- Barcode / QR / RFID registry: any document or item can carry one or more tags
CREATE TABLE fnd.tag (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  tag_type      text NOT NULL CHECK (tag_type IN ('QR','BARCODE_128','EAN13','RFID_EPC')),
  tag_value     text NOT NULL,
  entity_code   text NOT NULL,
  entity_id     uuid NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, tag_type, tag_value)
);

-- Audit log: append-only, monthly partitions
CREATE TABLE fnd.audit_log (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  tenant_id     uuid,
  occurred_at   timestamptz NOT NULL DEFAULT now(),
  user_id       uuid,
  action        text NOT NULL,                         -- INSERT/UPDATE/DELETE/LOGIN/LOGIN_FAILED/APPROVE/...
  entity_code   text NOT NULL,
  entity_id     text,
  old_values    jsonb,
  new_values    jsonb,
  ip_address    inet,
  request_id    text,
  PRIMARY KEY (id, occurred_at)
) PARTITION BY RANGE (occurred_at);
CREATE TABLE fnd.audit_log_default PARTITION OF fnd.audit_log DEFAULT;

-- ---------------------------------------------------------------------
-- SEC: users, roles, privileges, data access
-- ---------------------------------------------------------------------
CREATE TABLE sec.app_user (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  username      citext NOT NULL,
  email         citext NOT NULL,
  display_name  text NOT NULL,
  password_hash text,                                  -- argon2id; NULL when SSO-only
  password_changed_at timestamptz,
  must_change_password boolean NOT NULL DEFAULT true,
  mfa_secret_enc bytea,                                -- TOTP secret, encrypted with app key
  status        text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','LOCKED','DISABLED')),
  failed_logins int NOT NULL DEFAULT 0,
  locked_until  timestamptz,
  last_login_at timestamptz,
  employee_id   uuid,                                  -- link to HCM person (phase 5)
  phone         text,
  whatsapp_opt_in boolean NOT NULL DEFAULT false,
  locale        text NOT NULL DEFAULT 'en',
  created_at    timestamptz NOT NULL DEFAULT now(),
  created_by    uuid,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  updated_by    uuid,
  row_version   int NOT NULL DEFAULT 1,
  UNIQUE (tenant_id, username),
  UNIQUE (tenant_id, email)
);
CREATE TABLE sec.password_history (
  user_id       uuid NOT NULL REFERENCES sec.app_user(id) ON DELETE CASCADE,
  password_hash text NOT NULL,
  changed_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, changed_at)
);
-- Privileges are defined by code (shipped with each module), e.g. 'gl.journal.create'
CREATE TABLE sec.privilege (
  code          text PRIMARY KEY,
  module        text NOT NULL,
  description   text NOT NULL
);
CREATE TABLE sec.role (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,
  name          text NOT NULL,
  description   text,
  is_system     boolean NOT NULL DEFAULT false,
  UNIQUE (tenant_id, code)
);
CREATE TABLE sec.role_privilege (
  role_id       uuid NOT NULL REFERENCES sec.role(id) ON DELETE CASCADE,
  privilege_code text NOT NULL REFERENCES sec.privilege(code),
  PRIMARY KEY (role_id, privilege_code)
);
-- Composite roles (role inherits role) for job-role / duty-role design
CREATE TABLE sec.role_inheritance (
  parent_role_id uuid NOT NULL REFERENCES sec.role(id) ON DELETE CASCADE,
  child_role_id  uuid NOT NULL REFERENCES sec.role(id) ON DELETE CASCADE,
  PRIMARY KEY (parent_role_id, child_role_id),
  CHECK (parent_role_id <> child_role_id)
);
CREATE TABLE sec.user_role (
  user_id       uuid NOT NULL REFERENCES sec.app_user(id) ON DELETE CASCADE,
  role_id       uuid NOT NULL REFERENCES sec.role(id) ON DELETE CASCADE,
  valid_from    date NOT NULL DEFAULT current_date,
  valid_to      date,
  granted_by    uuid,
  granted_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, role_id)
);
-- Data access: which organizations / ledgers a user can see (feeds RLS)
CREATE TABLE sec.data_access (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  user_id       uuid NOT NULL REFERENCES sec.app_user(id) ON DELETE CASCADE,
  scope_type    text NOT NULL CHECK (scope_type IN ('ORGANIZATION','LEDGER')),
  scope_id      uuid NOT NULL,
  UNIQUE (user_id, scope_type, scope_id)
);
CREATE TABLE sec.refresh_token (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES sec.app_user(id) ON DELETE CASCADE,
  token_hash    text NOT NULL UNIQUE,                  -- sha256 of the opaque token
  family_id     uuid NOT NULL,                         -- rotation family; reuse => revoke family
  expires_at    timestamptz NOT NULL,
  revoked_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  user_agent    text,
  ip_address    inet
);
CREATE TABLE sec.password_policy (
  tenant_id     uuid PRIMARY KEY REFERENCES fnd.tenant(id),
  min_length    int NOT NULL DEFAULT 12,
  require_upper boolean NOT NULL DEFAULT true,
  require_lower boolean NOT NULL DEFAULT true,
  require_digit boolean NOT NULL DEFAULT true,
  require_symbol boolean NOT NULL DEFAULT true,
  history_count int NOT NULL DEFAULT 5,
  max_age_days  int NOT NULL DEFAULT 90,
  lockout_threshold int NOT NULL DEFAULT 5,
  lockout_minutes int NOT NULL DEFAULT 15
);

-- ---------------------------------------------------------------------
-- WF: workflow engine (approval chains on any document)
-- ---------------------------------------------------------------------
CREATE TABLE wf.definition (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,
  name          text NOT NULL,
  entity_code   text NOT NULL,                         -- document type it applies to
  UNIQUE (tenant_id, code)
);
-- Each change creates a new version; running instances keep the version they started on
CREATE TABLE wf.definition_version (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  definition_id uuid NOT NULL REFERENCES wf.definition(id) ON DELETE CASCADE,
  version_no    int NOT NULL,
  status        text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','ACTIVE','RETIRED')),
  condition     jsonb,                                 -- when this workflow applies, e.g. {"field":"total_dr","op":">","value":10000}
  graph         jsonb NOT NULL,                        -- steps + transitions (see technical doc)
  activated_at  timestamptz,
  created_by    uuid,
  UNIQUE (definition_id, version_no)
);
CREATE TABLE wf.instance (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  definition_version_id uuid NOT NULL REFERENCES wf.definition_version(id),
  entity_code   text NOT NULL,
  entity_id     uuid NOT NULL,
  status        text NOT NULL DEFAULT 'IN_PROGRESS' CHECK (status IN ('IN_PROGRESS','APPROVED','REJECTED','CANCELLED','ERROR')),
  current_step  text,
  context       jsonb NOT NULL DEFAULT '{}',           -- snapshot of document fields used for routing
  started_by    uuid,
  started_at    timestamptz NOT NULL DEFAULT now(),
  completed_at  timestamptz
);
CREATE TABLE wf.task (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  instance_id   uuid NOT NULL REFERENCES wf.instance(id) ON DELETE CASCADE,
  step_code     text NOT NULL,
  assignee_user_id uuid REFERENCES sec.app_user(id),
  assignee_role_id uuid REFERENCES sec.role(id),
  status        text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','APPROVED','REJECTED','DELEGATED','EXPIRED','CANCELLED')),
  due_at        timestamptz,
  acted_by      uuid REFERENCES sec.app_user(id),
  acted_at      timestamptz,
  comments      text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (assignee_user_id IS NOT NULL OR assignee_role_id IS NOT NULL)
);
CREATE TABLE wf.history (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     uuid NOT NULL,
  instance_id   uuid NOT NULL REFERENCES wf.instance(id) ON DELETE CASCADE,
  task_id       uuid REFERENCES wf.task(id),
  action        text NOT NULL,
  actor_id      uuid,
  comments      text,
  occurred_at   timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- NTF: notifications - transactional outbox, delivered by background workers
-- ---------------------------------------------------------------------
CREATE TABLE ntf.channel (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  channel_type  text NOT NULL CHECK (channel_type IN ('EMAIL','IN_APP','SMS','WHATSAPP','WEBHOOK')),
  provider      text NOT NULL,                         -- 'smtp','twilio','meta_cloud_api', ...
  config_enc    bytea,                                 -- provider credentials, encrypted
  is_enabled    boolean NOT NULL DEFAULT true,
  UNIQUE (tenant_id, channel_type, provider)
);
CREATE TABLE ntf.template (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  code          text NOT NULL,                         -- 'WF_TASK_ASSIGNED','JOURNAL_POSTED'
  channel_type  text NOT NULL,
  locale        text NOT NULL DEFAULT 'en',
  subject       text,
  body          text NOT NULL,                         -- Jinja2 sandboxed template
  UNIQUE (tenant_id, code, channel_type, locale)
);
-- Event -> notification rules (the automation hook for alerts)
CREATE TABLE ntf.rule (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  event_code    text NOT NULL,                         -- 'gl.journal.posted'
  condition     jsonb,
  template_code text NOT NULL,
  channel_types text[] NOT NULL,
  recipients    jsonb NOT NULL,                        -- {"roles":["GL_MANAGER"],"users":[],"field":"created_by"}
  is_enabled    boolean NOT NULL DEFAULT true
);
CREATE TABLE ntf.message (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  channel_type  text NOT NULL,
  recipient_user_id uuid REFERENCES sec.app_user(id),
  recipient_address text,                              -- email / phone
  subject       text,
  body          text NOT NULL,
  entity_code   text,
  entity_id     uuid,
  status        text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SENDING','SENT','FAILED','READ')),
  attempts      int NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  last_error    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  sent_at       timestamptz,
  read_at       timestamptz
);

-- ---------------------------------------------------------------------
-- Events + jobs: domain event outbox and background job queue (SKIP LOCKED)
-- ---------------------------------------------------------------------
CREATE TABLE fnd.event_outbox (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     uuid NOT NULL,
  event_code    text NOT NULL,                         -- 'gl.journal.posted'
  entity_code   text NOT NULL,
  entity_id     uuid NOT NULL,
  payload       jsonb NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  processed_at  timestamptz
);
CREATE TABLE fnd.job (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid,
  job_type      text NOT NULL,                         -- 'import.run','ntf.send','webhook.deliver','report.render'
  payload       jsonb NOT NULL,
  status        text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','RUNNING','DONE','FAILED')),
  priority      smallint NOT NULL DEFAULT 5,
  attempts      int NOT NULL DEFAULT 0,
  max_attempts  int NOT NULL DEFAULT 5,
  run_after     timestamptz NOT NULL DEFAULT now(),
  locked_by     text,
  locked_at     timestamptz,
  last_error    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);
-- Scheduled automations (cron) - e.g. nightly recurring journals, reminders
CREATE TABLE fnd.schedule (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  name          text NOT NULL,
  cron          text NOT NULL,
  job_type      text NOT NULL,
  payload       jsonb NOT NULL DEFAULT '{}',
  is_enabled    boolean NOT NULL DEFAULT true,
  last_run_at   timestamptz,
  next_run_at   timestamptz
);

-- ---------------------------------------------------------------------
-- API: integration hub
-- ---------------------------------------------------------------------
CREATE TABLE api.client (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  name          text NOT NULL,
  run_as_user_id uuid NOT NULL REFERENCES sec.app_user(id), -- integration acts with this user's roles
  is_enabled    boolean NOT NULL DEFAULT true,
  rate_limit_per_min int NOT NULL DEFAULT 600,
  allowed_ips   cidr[],
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, name)
);
CREATE TABLE api.key (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  client_id     uuid NOT NULL REFERENCES api.client(id) ON DELETE CASCADE,
  key_prefix    text NOT NULL UNIQUE,                  -- first 8 chars shown in UI
  key_hash      text NOT NULL,                         -- sha256; the full key is shown only once
  scopes        text[] NOT NULL DEFAULT '{}',          -- subset of privileges
  expires_at    timestamptz,
  revoked_at    timestamptz,
  last_used_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE api.webhook_subscription (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  client_id     uuid REFERENCES api.client(id) ON DELETE CASCADE,
  event_code    text NOT NULL,
  target_url    text NOT NULL CHECK (target_url ~ '^https://'),
  secret_enc    bytea NOT NULL,                        -- HMAC-SHA256 signing secret
  is_enabled    boolean NOT NULL DEFAULT true
);
CREATE TABLE api.webhook_delivery (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subscription_id uuid NOT NULL REFERENCES api.webhook_subscription(id) ON DELETE CASCADE,
  event_id      bigint NOT NULL,
  status        text NOT NULL DEFAULT 'PENDING',
  http_status   int,
  attempts      int NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  response_excerpt text,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- IMP: spreadsheet upload (master data + transactions)
-- ---------------------------------------------------------------------
CREATE TABLE imp.template (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code          text NOT NULL UNIQUE,                  -- 'GL_ACCOUNTS','GL_JOURNALS','SUPPLIERS'
  target_entity text NOT NULL,
  columns       jsonb NOT NULL,                        -- [{name, type, required, maps_to}] + DFF columns appended at runtime
  privilege_code text NOT NULL REFERENCES sec.privilege(code)
);
CREATE TABLE imp.job (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES fnd.tenant(id),
  template_code text NOT NULL REFERENCES imp.template(code),
  file_name     text NOT NULL,
  attachment_id uuid REFERENCES fnd.attachment(id),
  mode          text NOT NULL DEFAULT 'VALIDATE' CHECK (mode IN ('VALIDATE','LOAD')),
  status        text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','VALIDATING','VALIDATED','LOADING','COMPLETED','FAILED')),
  total_rows    int NOT NULL DEFAULT 0,
  ok_rows       int NOT NULL DEFAULT 0,
  error_rows    int NOT NULL DEFAULT 0,
  created_by    uuid,
  created_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);
CREATE TABLE imp.job_row (
  job_id        uuid NOT NULL REFERENCES imp.job(id) ON DELETE CASCADE,
  row_no        int NOT NULL,
  data          jsonb NOT NULL,
  status        text NOT NULL CHECK (status IN ('OK','ERROR','LOADED')),
  errors        jsonb,
  created_entity_id uuid,
  PRIMARY KEY (job_id, row_no)
);

-- ---------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------
CREATE INDEX ON fnd.organization (tenant_id, parent_id);
CREATE INDEX ON fnd.organization USING gin (attributes jsonb_path_ops);
CREATE INDEX ON fnd.attachment (tenant_id, entity_code, entity_id);
CREATE INDEX ON fnd.tag (tenant_id, entity_code, entity_id);
CREATE INDEX ON fnd.audit_log (tenant_id, entity_code, entity_id, occurred_at DESC);
CREATE INDEX ON sec.user_role (role_id);
CREATE INDEX ON sec.refresh_token (user_id) WHERE revoked_at IS NULL;
CREATE INDEX ON wf.instance (tenant_id, entity_code, entity_id);
CREATE INDEX ON wf.task (tenant_id, assignee_user_id) WHERE status = 'OPEN';
CREATE INDEX ON wf.task (tenant_id, assignee_role_id) WHERE status = 'OPEN';
CREATE INDEX ON ntf.message (status, next_attempt_at) WHERE status IN ('PENDING','FAILED');
CREATE INDEX ON ntf.message (recipient_user_id, created_at DESC) WHERE channel_type = 'IN_APP';
CREATE INDEX ON fnd.event_outbox (id) WHERE processed_at IS NULL;
CREATE INDEX ON fnd.job (priority, run_after) WHERE status = 'QUEUED';

-- updated_at / row_version triggers
CREATE TRIGGER trg_touch BEFORE UPDATE ON fnd.organization FOR EACH ROW EXECUTE FUNCTION fnd.touch_row();
CREATE TRIGGER trg_touch BEFORE UPDATE ON sec.app_user     FOR EACH ROW EXECUTE FUNCTION fnd.touch_row();
