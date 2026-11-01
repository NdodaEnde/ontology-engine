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
    -- Parameter names that carry PERSONAL INFORMATION. Cannot be derived from
    -- properties: an action's inputs are not necessarily an object's columns.
    -- Drives redaction of proposal.proposed_params for callers without PII
    -- clearance — the proposal store would otherwise expose exactly what column
    -- masking removes from the object tables.
    pii_params       jsonb NOT NULL DEFAULT '[]',
    side_effect      text
);
-- migrate older baselines that predate action-level proposer authorization
ALTER TABLE action_type ADD COLUMN IF NOT EXISTS proposer_role text;
ALTER TABLE action_type ADD COLUMN IF NOT EXISTS pii_params jsonb NOT NULL DEFAULT '[]';

-- ----------------------------------------------------------------------------
-- 2. GOVERNANCE FIXTURES
-- ----------------------------------------------------------------------------

-- Minimal role binding. The registry/pack NAMES the required role (action_type
-- .approver_role); the deployment BINDS users to roles here. One role model
-- serves both RLS visibility and approval routing.
CREATE TABLE IF NOT EXISTS app_user (
    username text PRIMARY KEY
);
-- Credentials. password_hash is scrypt (see ontology_engine/auth.py); a NULL
-- means the account cannot log in at all, which is the correct default for a
-- row created by a role grant rather than by provisioning a person.
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS password_hash text;
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS disabled boolean NOT NULL DEFAULT false;
-- Credential lifecycle. token_version is the revocation lever: every issued
-- token (access and refresh) carries the version it was minted under, and a
-- mismatch is a dead token — so a password change ends every session the old
-- password guarded, immediately, without a token blacklist to operate.
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS email text;
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS password_changed_at timestamptz;
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS token_version integer NOT NULL DEFAULT 1;
-- Self-service reset: the nonce is half of the signed link's subject, so a
-- re-request rotates it and the previous link dies; redeeming clears it
-- atomically, which is what makes the link single-use.
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS reset_nonce text;
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS reset_expires_at timestamptz;
-- Sign in with SurgiScan (ontology_engine/sso.py): the Supabase user id an
-- admin linked to this engine user. Identity only — authority stays in
-- user_role. One SurgiScan account maps to at most one engine user.
ALTER TABLE app_user ADD COLUMN IF NOT EXISTS surgiscan_subject text;
CREATE UNIQUE INDEX IF NOT EXISTS app_user_surgiscan_subject_uq
    ON app_user (surgiscan_subject) WHERE surgiscan_subject IS NOT NULL;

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
-- 4. INGEST  (reading from the client's existing systems)
-- ----------------------------------------------------------------------------
-- The Operating Enterprise sits ABOVE existing systems; ingest is how it reads
-- them. Declarative, exactly like the rest of the registry: a source system
-- names an ADAPTER, and a mapping says how one feed populates one object type.
-- The adapter is the ONLY part that varies per source — everything downstream
-- (mapping, coercion, natural-key upsert, provenance, rejects) is one shared
-- path, so adding an adapter costs days rather than weeks.

CREATE TABLE IF NOT EXISTS source_system (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name    text UNIQUE NOT NULL,       -- 'hospital_pas', 'gp_billing_export'
    adapter     text NOT NULL,              -- registered adapter name ('flat_file', ...)
    config      jsonb NOT NULL DEFAULT '{}',-- adapter-specific (path, delimiter, ...)
    description text
);

-- One feed from one source populates one object type.
-- natural_key: the property api_names that IDENTIFY a source record. This is
--   what makes re-running a feed idempotent — the same source row updates its
--   existing object instead of duplicating it. Without it, every nightly sync
--   would double the table.
-- field_map: {source field -> property api_name}. Unmapped source fields are
--   ignored, so a client adding a column to their export cannot break ingest.
CREATE TABLE IF NOT EXISTS source_mapping (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_system_id uuid NOT NULL REFERENCES source_system(id) ON DELETE CASCADE,
    object_type_id   uuid NOT NULL REFERENCES object_type(id) ON DELETE CASCADE,
    feed             text NOT NULL,          -- stream / file / message type
    natural_key      jsonb NOT NULL,         -- ["property_api_name", ...]
    field_map        jsonb NOT NULL,         -- {"SOURCE_COL": "property_api_name"}
    -- link_map: how a source field RESOLVES to a related object.
    --   {"PID-3.1": {"link": "patient_encounters", "match": "file_number"}}
    -- reads as: look up the object at the far end of `patient_encounters` whose
    -- `file_number` equals this source value, and set the link's FK column to it.
    -- Without this, a feed can only ever produce disconnected islands of objects
    -- — and an ontology whose whole claim is relationships would be importing
    -- exactly the fragmentation it exists to remove.
    -- Add "optional": true to null the FK instead of rejecting when no match is
    -- found (an admission whose patient has not arrived in the patient feed yet).
    link_map         jsonb NOT NULL DEFAULT '{}',
    -- update_mode: what an UPDATE does with a mapped field that arrived empty.
    --   replace (default) — write the NULL. Correct for a FULL EXPORT: a value
    --     cleared at the source must clear here, or the ontology keeps asserting
    --     something the source no longer says.
    --   merge — leave the existing value alone. Correct for EVENT STREAMS, where
    --     each message is a partial view: an HL7 A03 discharge carries no admit
    --     time, and replace semantics would blank the admission it is completing.
    -- Getting this wrong destroys data quietly, which is why it is declared per
    -- feed rather than guessed from the adapter.
    update_mode      text NOT NULL DEFAULT 'replace'
                         CHECK (update_mode IN ('replace','merge')),
    UNIQUE (source_system_id, feed)
);
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS link_map jsonb NOT NULL DEFAULT '{}';
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS update_mode text NOT NULL DEFAULT 'replace';
-- 'append' is the telemetry mode (roadmap §3g): each record is a NEW FACT, so
-- there is no update path, no change-detection hash, and no last_seen churn —
-- but the ledger row per reading STAYS, because it is what makes a re-run
-- converge instead of duplicate, and "run it twice, get the same world" is
-- not negotiable in this pipeline. Existing tenants carry the two-mode CHECK,
-- so it is re-made idempotently.
ALTER TABLE source_mapping DROP CONSTRAINT IF EXISTS source_mapping_update_mode_check;
ALTER TABLE source_mapping DROP CONSTRAINT IF EXISTS source_mapping_update_mode_ck;
DO $$ BEGIN
    ALTER TABLE source_mapping ADD CONSTRAINT source_mapping_update_mode_ck
        CHECK (update_mode IN ('replace','merge','append'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- PROVENANCE + IDEMPOTENCY LEDGER. One row per source record we have ever seen.
-- (target_table, target_id) is a polymorphic soft ref, same convention as
-- audit_log: the target is any generated table, so it cannot carry a real FK.
--
-- WHY THIS IS NOT audit_log: audit_log answers "who DECIDED to change this?" —
-- it is the record of governed, human- or model-initiated mutations. Ingest is
-- machine synchronisation, not a decision. Writing 100k nightly sync rows into
-- audit_log would drown the governance trail it exists to provide. Both remain
-- queryable for a subject-access request; they answer different questions.
CREATE TABLE IF NOT EXISTS ingest_record (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_system text NOT NULL,
    feed          text NOT NULL,
    natural_key   text NOT NULL,             -- canonical serialization of the NK values
    target_table  text NOT NULL,             -- polymorphic soft ref (no FK)
    target_id     text NOT NULL,
    source_hash   text NOT NULL,             -- change detection: same hash => no write
    first_seen    timestamptz NOT NULL DEFAULT now(),
    last_seen     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_system, feed, natural_key)
);
CREATE INDEX IF NOT EXISTS ingest_record_target_idx ON ingest_record (target_table, target_id);

-- REJECT QUEUE. A record that fails mapping or validation must NOT vanish
-- silently — at a pilot you have to be able to say "1,204 rows arrived without
-- a file number, here they are". Silent drops are how ingest loses trust.
CREATE TABLE IF NOT EXISTS ingest_reject (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id        uuid,
    source_system text NOT NULL,
    feed          text NOT NULL,
    natural_key   text,                      -- null when the NK itself was unusable
    payload       jsonb NOT NULL,            -- the raw source record, as received
    reason        text NOT NULL,
    rejected_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ingest_reject_run_idx ON ingest_reject (run_id);

-- RUN LEDGER — did last night's sync run, and what did it do?
CREATE TABLE IF NOT EXISTS ingest_run (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_system text NOT NULL,
    feed          text NOT NULL,
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    status        text NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running','succeeded','failed')),
    counts        jsonb NOT NULL DEFAULT '{}',  -- read/inserted/updated/unchanged/rejected
    error         text
);

-- ----------------------------------------------------------------------------
-- 5. RLS APPLICATION ROLES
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

-- ── Governance redaction, enforced by the database ───────────────────────────
-- audit_log.before_state / after_state snapshot object rows, and BOTH params
-- columns (audit_log.params, proposal.proposed_params) carry action inputs —
-- the very values column masking withholds from app_read on the object tables.
-- Python-side redaction (runtime/governance.py) is opt-in per call site: the
-- next reader — an LLM tool, an ops script, a report — is safe only if it
-- remembers. These views make it safe by construction:
--   * redaction uses the SAME registry flags the schema generator enforces
--     (property.pii_flag per target_type; action_type.pii_params per action),
--     so the view and the column masking cannot disagree;
--   * app_read may SELECT only the view — SELECT on the base table is refused
--     by Postgres, not by convention;
--   * app_pii reads the *_cleared views: unredacted, but row-scoped.
-- Values are replaced and KEYS ARE KEPT: "this field changed and you may not
-- see it" is a usable audit trail; a dropped key reads as "never touched",
-- which would make the redaction itself misleading.

CREATE OR REPLACE FUNCTION governance_redact(state jsonb, pii_keys text[])
RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN state IS NULL OR pii_keys IS NULL THEN state
        ELSE (SELECT COALESCE(
                  jsonb_object_agg(e.key,
                      CASE WHEN e.key = ANY (pii_keys)
                           THEN '"[redacted]"'::jsonb
                           ELSE e.value END),
                  '{}'::jsonb)
                FROM jsonb_each(state) AS e)
    END
$$;


-- ── Declarative views ────────────────────────────────────────────────────────
-- Screens as registry rows, exactly as tables are: a pack (or a deployment, or
-- eventually an analyst) DECLARES a view; the console renders any declared
-- view generically. The layout vocabulary is deliberately closed — four
-- opinionated layouts, not a canvas (roadmap §Phase 2, "the layout decision").
-- Views are METADATA ONLY: the data behind a panel flows through the same
-- /objects reads as everything else, so RLS, column masking and row scoping
-- are inherited by construction — there is no way to declare a view that sees
-- more than its viewer may.
CREATE TABLE IF NOT EXISTS view_type (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name    text UNIQUE NOT NULL,
    title       text NOT NULL,
    layout      text NOT NULL CHECK (layout IN ('queue','board','timeline','detail')),
    pack_id     text,
    description text
);

-- Saved views: a user's own screen is the SAME kind of row a pack ships —
-- owner NULL means pack/deployment-declared (visible to everyone, deletable by
-- nobody but a pack reload); an owned view is private to its owner or shared.
-- What a view SHOWS is not affected by any of this: data still flows through
-- the role-scoped object reads, so sharing a view never shares a privilege.
ALTER TABLE view_type ADD COLUMN IF NOT EXISTS owner text;
ALTER TABLE view_type ADD COLUMN IF NOT EXISTS visibility text NOT NULL DEFAULT 'shared';
DO $$ BEGIN
    ALTER TABLE view_type ADD CONSTRAINT view_type_visibility_ck
        CHECK (visibility IN ('private','shared'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS view_panel (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    view_type_id   uuid NOT NULL REFERENCES view_type(id) ON DELETE CASCADE,
    object_type_id uuid NOT NULL REFERENCES object_type(id) ON DELETE CASCADE,
    title          text,
    position       int  NOT NULL DEFAULT 0,
    group_by       text,             -- board: the lane column
    time_column    text,             -- timeline: the ordering timestamp
    sort_by        text,
    sort_desc      boolean NOT NULL DEFAULT true,
    UNIQUE (view_type_id, position)
);

-- A declared chart: the panel aggregates instead of listing. Validated at
-- declare time like everything else; the AGGREGATION runs as the viewer, so a
-- chart can never count rows its viewer may not see, and grouping by a masked
-- column is refused by Postgres (a per-value count of a masked column is
-- still a disclosure).
-- A board whose cards have a START and an END renders as a TIME GRID (rooms
-- as rows, hours as columns, cards spanning their window) — the theatre
-- slate. time_column is the start; end_column declares the span.
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS end_column text;
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS chart_kind text;
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS chart_dimension text;
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS chart_agg text NOT NULL DEFAULT 'count';
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS chart_value text;
ALTER TABLE view_panel ADD COLUMN IF NOT EXISTS chart_bucket text;
DO $$ BEGIN
    ALTER TABLE view_panel ADD CONSTRAINT view_panel_chart_ck CHECK (
        (chart_kind IS NULL AND chart_dimension IS NULL)
        OR (chart_kind IN ('bar','line') AND chart_dimension IS NOT NULL));
    ALTER TABLE view_panel ADD CONSTRAINT view_panel_chart_agg_ck
        CHECK (chart_agg IN ('count','sum'));
    ALTER TABLE view_panel ADD CONSTRAINT view_panel_chart_bucket_ck
        CHECK (chart_bucket IS NULL OR chart_bucket IN ('day','week','month'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS view_column (
    view_panel_id uuid NOT NULL REFERENCES view_panel(id) ON DELETE CASCADE,
    property      text NOT NULL,
    position      int  NOT NULL DEFAULT 0,
    label         text,
    PRIMARY KEY (view_panel_id, property)
);

CREATE TABLE IF NOT EXISTS view_filter (
    view_panel_id uuid NOT NULL REFERENCES view_panel(id) ON DELETE CASCADE,
    property      text NOT NULL,
    default_value text,
    user_editable boolean NOT NULL DEFAULT true,
    PRIMARY KEY (view_panel_id, property)
);

-- Soft ref to action_type by name, validated at declare time — same posture
-- as the registry's other soft refs. Rendering an action is 2b's job (the
-- params_schema IS the form); declaring where it belongs is this table's.
CREATE TABLE IF NOT EXISTS view_action (
    view_panel_id   uuid NOT NULL REFERENCES view_panel(id) ON DELETE CASCADE,
    action_api_name text NOT NULL,
    label           text,
    position        int  NOT NULL DEFAULT 0,
    PRIMARY KEY (view_panel_id, action_api_name)
);

-- ── Capability declarations ──────────────────────────────────────────────────
-- Which alert classes a client instance can actually run, and at what tempo,
-- derived from declarations rather than assumed. See ontology_engine/capability.py
-- for the two rules (enablement, mode) and docs/Supply Chain/SupplyChain_Pack_Spec_v0.2.md §2.

-- source_tier: WHERE this object type's data comes from, declared by the pack.
--   0 pack-native        the pack IS the system of record; nothing can fail to arrive
--   1 required-external  no pack without it
--   2 degradable         several fidelities; the one bound sets the latency
--   3 optional           absence narrows context and nothing else
-- Default 1 is deliberately the strict end: an undeclared object type is treated
-- as required rather than silently optional.
-- row_scope_column: when set, rows of this type are visible to an app-role
-- caller only where this column's value is covered by a row_scope_grant for
-- the ACTING USER (set per-transaction as the app.actor GUC). NULL = the type
-- is unscoped and every intra-client caller sees every row, as before. This is
-- a DEPLOYMENT decision, not pack truth — a pack must not force every client
-- to scope a type.
ALTER TABLE object_type ADD COLUMN IF NOT EXISTS row_scope_column text;

-- Who may see which rows. scope_value matches row_scope_column::text; '*'
-- grants every row of the type. No grant = no rows: scoping fails CLOSED.
CREATE TABLE IF NOT EXISTS row_scope_grant (
    username    text NOT NULL,
    object_type text NOT NULL,   -- object_type.api_name (soft ref, like user_role)
    scope_value text NOT NULL,
    PRIMARY KEY (username, object_type, scope_value)
);
-- Policies evaluate as the app role, so the app roles must be able to read
-- the grants that admit them.
GRANT SELECT ON row_scope_grant TO app_read, app_pii;

ALTER TABLE object_type ADD COLUMN IF NOT EXISTS source_tier smallint NOT NULL DEFAULT 1;
DO $$ BEGIN
    ALTER TABLE object_type ADD CONSTRAINT object_type_source_tier_ck
        CHECK (source_tier BETWEEN 0 AND 3);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- A source_mapping IS a binding: this feed, from this system, into this object
-- type. The capability facts are therefore per-mapping, not per-object-type —
-- the same object bound from a different client's system has a different answer.
-- reject_keep: source fields stored VERBATIM in a reject row's payload even
-- though nothing maps them — declared, because core cannot know that MSH-10 is
-- a harmless message id while PID-11 is a home address. The reject store
-- redacts at write and keeps only (a) fields mapped to non-personal properties
-- and (b) this list; everything else keeps its KEY and loses its value.
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS reject_keep jsonb NOT NULL DEFAULT '[]';
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS latency_class text;
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS provides jsonb NOT NULL DEFAULT '[]';
-- paces: latency says how FRESH a feed is; paces says whether that freshness
-- bounds the workflow's tempo. Master data is required and slow-changing, and a
-- monthly item-master refresh must not report a weekly queue as monthly.
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS paces boolean NOT NULL DEFAULT true;
-- Record matching (step 4): strong identifiers (e.g. sa_id) tried, in order,
-- when a record arrives that THIS feed has never seen. Exactly one existing
-- object with that value: the record attaches to it, so a patient sent by the
-- hospital's ADT feed and by SurgiScan is one patient. Two or more: the record
-- is rejected for review, never guessed. Empty: always insert (the default).
ALTER TABLE source_mapping ADD COLUMN IF NOT EXISTS match_on jsonb NOT NULL DEFAULT '[]';
DO $$ BEGIN
    ALTER TABLE source_mapping ADD CONSTRAINT source_mapping_latency_ck
        CHECK (latency_class IS NULL OR latency_class IN
               ('realtime','intraday','daily','weekly','monthly'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- What each alert class needs, declared as data so the pre-flight check is a
-- query rather than code. requires is all-of; requires_any is a list of any-of
-- groups (a stock-out projection needs a demand signal OR a forecast).
CREATE TABLE IF NOT EXISTS alert_class (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    api_name     text UNIQUE NOT NULL,
    pack_id      text,
    workflow     text NOT NULL,
    requires     jsonb NOT NULL DEFAULT '[]',
    requires_any jsonb NOT NULL DEFAULT '[]',
    description  text
);
CREATE INDEX IF NOT EXISTS alert_class_workflow_idx ON alert_class (workflow);

-- ──────────────────────────────────────────────────────────────────────────
-- ROW SCOPE ON THE GOVERNANCE TRAIL (found 2026-10-31). These views once
-- masked columns but not rows: a user scoped to ward W1 could read the audit
-- trail and proposals of a W2 case — and app_pii, reading the base tables,
-- saw its diagnosis in full. A governance row about an object of a SCOPED
-- type is now visible only where the object itself is visible to the caller.
--
-- governance_row_visible runs as the caller (SECURITY INVOKER): a view does
-- not change current_user, so the EXISTS below meets the backing table's own
-- policy, row_scope_grant and app.actor exactly as an object read does —
-- one rule, enforced in one place. An object that no longer exists is
-- invisible, so the trail of a DELETED scoped object fails closed for app
-- roles; a subject-access request requires the '*' grant regardless.
CREATE OR REPLACE FUNCTION governance_row_visible(p_table text, p_id text)
RETURNS boolean LANGUAGE plpgsql STABLE
SET search_path = public, pg_temp AS $$
DECLARE
    seen boolean;
BEGIN
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I WHERE id::text = $1)', p_table)
       INTO seen USING p_id;
    RETURN seen;
END $$;

CREATE OR REPLACE VIEW audit_log_redacted AS
SELECT a.id, a.invocation_id, a.action_api_name, a.actor,
       a.target_type, a.target_id,
       governance_redact(a.before_state, tp.pii_keys) AS before_state,
       governance_redact(a.after_state,  tp.pii_keys) AS after_state,
       governance_redact(a.params,       ap.pii_keys) AS params,
       a.created_at
  FROM audit_log a
  LEFT JOIN object_type so ON so.api_name = a.target_type
  LEFT JOIN LATERAL (
      SELECT array_agg(pr.api_name) AS pii_keys
        FROM property pr JOIN object_type o ON o.id = pr.object_type_id
       WHERE o.api_name = a.target_type AND pr.pii_flag) tp ON true
  LEFT JOIN LATERAL (
      SELECT array_agg(x) AS pii_keys
        FROM action_type t, jsonb_array_elements_text(t.pii_params) AS x
       WHERE t.api_name = a.action_api_name) ap ON true
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, a.target_id);

CREATE OR REPLACE VIEW proposal_redacted AS
SELECT p.id, p.action_api_name, p.target_type, p.target_id,
       governance_redact(p.proposed_params, ap.pii_keys) AS proposed_params,
       p.status, p.proposed_by, p.proposed_at,
       p.decided_by, p.decided_at, p.decision_note, p.resulting_invocation_id
  FROM proposal p
  LEFT JOIN object_type so ON so.api_name = p.target_type
  LEFT JOIN LATERAL (
      SELECT array_agg(x) AS pii_keys
        FROM action_type t, jsonb_array_elements_text(t.pii_params) AS x
       WHERE t.api_name = p.action_api_name) ap ON true
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, p.target_id);

-- The PII-cleared role reads unredacted — but through the same row filter,
-- never the base tables.
CREATE OR REPLACE VIEW audit_log_cleared AS
SELECT a.*
  FROM audit_log a
  LEFT JOIN object_type so ON so.api_name = a.target_type
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, a.target_id);

CREATE OR REPLACE VIEW proposal_cleared AS
SELECT p.*
  FROM proposal p
  LEFT JOIN object_type so ON so.api_name = p.target_type
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, p.target_id);

-- Fail closed. Neither app role holds the base tables; the REVOKE is here so
-- a later well-meant broad GRANT cannot silently reopen them without this
-- line being deleted first.
REVOKE ALL ON audit_log, proposal FROM app_read, app_pii;
GRANT SELECT ON audit_log_redacted, proposal_redacted TO app_read, app_pii;
GRANT SELECT ON audit_log_cleared, proposal_cleared TO app_pii;

-- ──────────────────────────────────────────────────────────────────────────
-- OBJECT HISTORY (step 4b): every version of every generated object, so any
-- object can be read as it stood at a past moment.
--
-- audit_log answers "who decided to change this" for ACTIONS; most data
-- arrives by ingest, which audit_log deliberately does not record. This is
-- the other half: what the object WAS, whoever or whatever changed it. The
-- generator attaches object_history_capture to each generated table (and
-- backfills the rows already there as their first version).
--
-- Times are TRANSACTION time: when the engine learned it, not when it
-- happened clinically (a result's effective_at is a column like any other).
-- "As the engine knew it on 1 October" is the question this answers.
CREATE TABLE IF NOT EXISTS object_history (
    id          bigserial PRIMARY KEY,
    table_name  text NOT NULL,
    object_id   text NOT NULL,
    valid_from  timestamptz NOT NULL,
    valid_to    timestamptz,
    state       jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS object_history_lookup
    ON object_history (table_name, object_id, valid_from);
CREATE UNIQUE INDEX IF NOT EXISTS object_history_one_open
    ON object_history (table_name, object_id) WHERE valid_to IS NULL;

CREATE OR REPLACE FUNCTION object_history_capture() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        UPDATE object_history SET valid_to = now()
         WHERE table_name = TG_TABLE_NAME AND object_id = OLD.id::text AND valid_to IS NULL;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        INSERT INTO object_history (table_name, object_id, valid_from, state)
        VALUES (TG_TABLE_NAME, NEW.id::text, now(), to_jsonb(NEW));
    END IF;
    RETURN NULL;
END $$;

-- History is history: a version is never edited. The one change allowed is
-- closing an open version (valid_to from NULL to a time). The one removal
-- allowed is retention (ontology_engine/retention.py): a version CLOSED before
-- the cutoff that run declared in app.history_prune_before. An open version,
-- or one closed after the cutoff, cannot be removed, prune run or not.
CREATE OR REPLACE FUNCTION object_history_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    cutoff timestamptz := nullif(current_setting('app.history_prune_before', true), '')::timestamptz;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF cutoff IS NOT NULL AND OLD.valid_to IS NOT NULL AND OLD.valid_to < cutoff THEN
            RETURN OLD;
        END IF;
        RAISE EXCEPTION 'object_history is append-only: DELETE is not permitted';
    END IF;
    IF OLD.valid_to IS NOT NULL
       OR NEW.state IS DISTINCT FROM OLD.state
       OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
       OR NEW.table_name IS DISTINCT FROM OLD.table_name
       OR NEW.object_id IS DISTINCT FROM OLD.object_id THEN
        RAISE EXCEPTION 'object_history is append-only: only an open version may be closed';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS object_history_no_rewrite ON object_history;
CREATE TRIGGER object_history_no_rewrite
    BEFORE UPDATE OR DELETE ON object_history
    FOR EACH ROW EXECUTE FUNCTION object_history_guard();

-- Read like the audit trail: masked for app_read, cleared for app_pii, and
-- only for objects the caller may see now (row scope; a deleted object of a
-- scoped type fails closed).
CREATE OR REPLACE VIEW object_history_redacted AS
SELECT h.id, h.table_name, h.object_id, h.valid_from, h.valid_to,
       governance_redact(h.state, tp.pii_keys) AS state
  FROM object_history h
  LEFT JOIN object_type so ON so.backing_table = h.table_name
  LEFT JOIN LATERAL (
      SELECT array_agg(pr.api_name) AS pii_keys
        FROM property pr WHERE pr.object_type_id = so.id AND pr.pii_flag) tp ON true
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, h.object_id);

CREATE OR REPLACE VIEW object_history_cleared AS
SELECT h.*
  FROM object_history h
  LEFT JOIN object_type so ON so.backing_table = h.table_name
 WHERE so.row_scope_column IS NULL
    OR governance_row_visible(so.backing_table, h.object_id);

REVOKE ALL ON object_history FROM app_read, app_pii;
GRANT SELECT ON object_history_redacted TO app_read, app_pii;
GRANT SELECT ON object_history_cleared TO app_pii;

-- How long superseded versions are kept, per table ('*' = every other table).
-- No row, no pruning: retention is a decision about law (for health records
-- in South Africa, HPCSA guidance is at least six years after the last
-- contact), so the engine never assumes one.
CREATE TABLE IF NOT EXISTS history_retention (
    table_name  text PRIMARY KEY,
    keep_days   integer NOT NULL CHECK (keep_days >= 1),
    reason      text NOT NULL
);

-- Every prune run, so the removal itself is on record.
CREATE TABLE IF NOT EXISTS history_prune_log (
    id            bigserial PRIMARY KEY,
    run_at        timestamptz NOT NULL DEFAULT now(),
    actor         text NOT NULL,
    table_name    text NOT NULL,
    cutoff        timestamptz NOT NULL,
    rows_removed  integer NOT NULL
);

-- ──────────────────────────────────────────────────────────────────────────
-- Where each recurring evaluation got to (step 4c): the case-finding rules
-- re-run only for patients whose records changed (object_history) since
-- last_run_at.
CREATE TABLE IF NOT EXISTS evaluation_cursor (
    name         text PRIMARY KEY,
    last_run_at  timestamptz NOT NULL
);

-- ──────────────────────────────────────────────────────────────────────────
-- FUNCTIONS ON OBJECTS (step 6; ontology_engine/object_functions.py):
-- declared, read-only computations, listed like action types so the console,
-- an LLM and an API client find them the same way. The implementation is
-- registered in Python by function_ref, as a domain function is for actions.
CREATE TABLE IF NOT EXISTS function_type (
    api_name         text PRIMARY KEY,
    applies_to_type  text,                 -- object_type api_name, or NULL
    params_schema    jsonb NOT NULL DEFAULT '{"type": "object"}',
    function_ref     text NOT NULL,
    description      text NOT NULL,
    requires_pii     boolean NOT NULL DEFAULT false
);
