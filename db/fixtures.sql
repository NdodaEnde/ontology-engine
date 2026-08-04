-- ============================================================================
-- Ontology Engine — BASELINE FIXTURES (the per-tenant version anchor)
-- ----------------------------------------------------------------------------
-- This is the SAME SQL in every client database. The schema generator lays it
-- down BEFORE it reads any pack. It contains two things and nothing domain-
-- specific:
--   1. The registry — the 4 metadata tables describing the ontology as data.
--   2. The governance fixtures — audit_log + proposal store + role binding.
--
-- TENANCY: there is no client_id column anywhere. Isolation is database-per-
-- client (physical), so RLS only ever expresses intra-client role/PII concerns.
--
-- This file is idempotent: re-running against an unchanged DB is a no-op,
-- mirroring the generator's own idempotency contract.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()

-- ----------------------------------------------------------------------------
-- 1. REGISTRY  (Section 4 of the spec)
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS object_type (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name       text UNIQUE NOT NULL,
    display_name   text,
    backing_table  text NOT NULL,
    title_property text,
    pack_id        text,                 -- scopes DEFINITIONS (vertical), NOT tenancy
    description    text
);

CREATE TABLE IF NOT EXISTS property (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    object_type_id uuid NOT NULL REFERENCES object_type(id) ON DELETE CASCADE,
    api_name       text NOT NULL,
    data_type      text NOT NULL CHECK (data_type IN
                       ('text','integer','numeric','boolean','timestamp','date','uuid','jsonb')),
    required       boolean NOT NULL DEFAULT false,
    indexed        boolean NOT NULL DEFAULT false,
    pii_flag       boolean NOT NULL DEFAULT false,   -- drives RLS masking / POPIA
    validator_ref  text,
    UNIQUE (object_type_id, api_name)
);

CREATE TABLE IF NOT EXISTS link_type (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name       text NOT NULL,
    from_type      uuid NOT NULL REFERENCES object_type(id),
    to_type        uuid NOT NULL REFERENCES object_type(id),
    cardinality    text NOT NULL CHECK (cardinality IN ('one_to_one','one_to_many','many_to_many')),
    join_mechanism text NOT NULL CHECK (join_mechanism IN ('fk_column','join_table')),
    fk_property    text
);

CREATE TABLE IF NOT EXISTS action_type (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name         text UNIQUE NOT NULL,
    applies_to_type  uuid REFERENCES object_type(id),   -- null for create actions
    params_schema    jsonb NOT NULL,                    -- JSON Schema; also the LLM tool schema
    function_ref     text NOT NULL,                     -- registered pack function name
    requires_approval boolean NOT NULL DEFAULT true,    -- true => proposal, not mutation
    approver_role    text,                              -- THE escape valve: who may approve (declarative)
    proposer_role    text,                              -- who may INITIATE (propose/execute); null = unrestricted
    side_effect      text
);
-- migrate older baselines that predate action-level proposer authorization
ALTER TABLE action_type ADD COLUMN IF NOT EXISTS proposer_role text;

-- ----------------------------------------------------------------------------
-- 2. GOVERNANCE FIXTURES
-- ----------------------------------------------------------------------------

-- Minimal role binding. The registry/pack NAMES the required role (action_type
-- .approver_role); the deployment BINDS users to roles here. One role model
-- serves both RLS visibility and approval routing.
CREATE TABLE IF NOT EXISTS app_user (
    username text PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS user_role (
    username text NOT NULL REFERENCES app_user(username) ON DELETE CASCADE,
    role     text NOT NULL,
    PRIMARY KEY (username, role)
);

-- AUDIT LOG — records MUTATIONS. Append-only. One row per affected object,
-- rows sharing an invocation_id reconstruct a multi-object action.
-- The (target_type, target_id) reference is POLYMORPHIC: the target could be
-- any generated object table, so it CANNOT carry a real FK. It is a soft
-- reference enforced by the action engine, not by a DB constraint.
CREATE TABLE IF NOT EXISTS audit_log (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invocation_id    uuid NOT NULL,
    action_api_name  text NOT NULL,
    actor            text NOT NULL,
    target_type      text NOT NULL,        -- polymorphic soft ref (no FK)
    target_id        text NOT NULL,        -- text to admit any pk type
    before_state     jsonb,                -- null for create
    after_state      jsonb,                -- null for delete
    params           jsonb NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_log_invocation_idx ON audit_log (invocation_id);
CREATE INDEX IF NOT EXISTS audit_log_target_idx     ON audit_log (target_type, target_id);

-- Append-only enforced, NOT by convention. Defense in depth: in a real
-- deployment the app role is additionally REVOKEd UPDATE/DELETE/TRUNCATE on
-- audit_log; this trigger guarantees immutability even for the table owner.
CREATE OR REPLACE FUNCTION audit_log_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not permitted', TG_OP;
END;
$$;
DROP TRIGGER IF EXISTS audit_log_no_mutate ON audit_log;
CREATE TRIGGER audit_log_no_mutate
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_immutable();

-- PROPOSAL STORE — records DECISIONS (the decided_* fields are the decision's
-- audit). A proposal links to a mutation's audit rows (resulting_invocation_id)
-- ONLY when it was approved and executed. A REJECTION is a real auditable event
-- that lives here with NO audit_log row at all: "no audit row" != "nothing
-- happened".
CREATE TABLE IF NOT EXISTS proposal (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    action_api_name        text NOT NULL,
    target_type            text,                 -- null for create actions
    target_id              text,
    proposed_params        jsonb NOT NULL,
    status                 text NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending','approved','rejected')),
    proposed_by            text NOT NULL,
    proposed_at            timestamptz NOT NULL DEFAULT now(),
    decided_by             text,
    decided_at             timestamptz,
    decision_note          text,
    resulting_invocation_id uuid,                -- set only when approved & executed
    -- decided fields are set iff the proposal has left 'pending'
    CONSTRAINT proposal_decided_consistency
        CHECK ((status = 'pending') = (decided_by IS NULL))
);
CREATE INDEX IF NOT EXISTS proposal_status_idx ON proposal (status);

-- ----------------------------------------------------------------------------
-- 3. GENERATOR BOOKKEEPING
-- ----------------------------------------------------------------------------

-- The set of object tables the schema generator OWNS. Scopes the generator to
-- exactly its own tables: it never introspects, alters, or drops a fixture or
-- any hand-made table. Drop detection = a row here whose backing_table is no
-- longer in the registry's desired state.
CREATE TABLE IF NOT EXISTS generated_table (
    backing_table        text PRIMARY KEY,
    object_type_api_name text NOT NULL,   -- object api_name, or link api_name for joins
    kind                 text NOT NULL DEFAULT 'object',  -- 'object' | 'join'
    created_at           timestamptz NOT NULL DEFAULT now()
);
-- migrate older baselines that predate the kind column
ALTER TABLE generated_table ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'object';

-- Append-history of applied DDL deltas — the migration audit trail. Idempotency
-- does NOT depend on this (the generator is state-based: a re-run against an
-- unchanged registry yields an empty diff and a no-op). This is the human-
-- readable record of what schema change was applied, when, and the exact SQL.
CREATE TABLE IF NOT EXISTS schema_migration (
    version    text PRIMARY KEY,        -- checksum of the applied SQL
    applied_at timestamptz NOT NULL DEFAULT now(),
    sql_text   text NOT NULL,
    risk_max   text NOT NULL            -- highest risk class in this delta
);

-- ----------------------------------------------------------------------------
-- 4. RLS APPLICATION ROLES
-- ----------------------------------------------------------------------------
-- Two database roles drive row-level security + column-level PII masking on
-- generated tables. Roles are CLUSTER-global, so they are created idempotently
-- and shared across every tenant database in the cluster.
--   app_read = general intra-client access; CANNOT read PII columns.
--   app_pii  = PII-cleared; can read PII columns.
-- (database-per-client tenancy means RLS never needs a client_id predicate —
-- these express only intra-client role/PII concerns.)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_read') THEN
        CREATE ROLE app_read NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_pii') THEN
        CREATE ROLE app_pii NOLOGIN;
    END IF;
    -- Let the connecting (admin) user assume these roles via SET ROLE, so the
    -- application/tests can act AS a role and have RLS + column masking apply.
    EXECUTE format('GRANT app_read, app_pii TO %I', current_user);
END $$;
GRANT USAGE ON SCHEMA public TO app_read, app_pii;
