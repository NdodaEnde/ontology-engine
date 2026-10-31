"""Governance redaction, enforced by the DATABASE — these tests try to get a
personal value out anyway.

The Python redaction in runtime/governance.py was opt-in per call site: every
new reader of audit_log or proposal was safe only if it remembered to redact.
The guarantee has moved into Postgres — app_read holds SELECT only on
`audit_log_redacted` / `proposal_redacted`, views that redact with the same
registry flags column masking enforces — and the headline test here is the one
that DELETES the Python layer and proves the values stay redacted.

Rows are inserted at the SQL level on purpose: this file tests the database's
own behaviour, not the engine's. The engine-driven end-to-end paths are
test_privacy.py's job and stay there.
"""

import psycopg
import pytest
from psycopg.rows import dict_row

from ontology_engine import privacy
from ontology_engine.runtime import governance

PARAMS_SCHEMA = ('{"type":"object","properties":{"secret_note":{"type":"string"},'
                 '"reference":{"type":"string"}},"additionalProperties":false}')


@pytest.fixture
def trail(gen):
    """A registry declaration and one audited change + one proposal carrying
    personal values: `full_name` is a pii property of the target type, and
    `secret_note` is a declared personal parameter of the action."""
    ot = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) "
        "VALUES ('subject','subject') RETURNING id").fetchone()["id"]
    for name, pii in (("code", False), ("full_name", True)):
        gen.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
            "VALUES (%s,%s,'text',%s)", (ot, name, pii))
    gen.execute(
        "INSERT INTO action_type (api_name, params_schema, function_ref, "
        "requires_approval, pii_params, side_effect) "
        "VALUES ('gov_probe', %s, 'gov_probe', false, %s, 'test') "
        "ON CONFLICT (api_name) DO UPDATE SET pii_params = EXCLUDED.pii_params",
        (PARAMS_SCHEMA, '["secret_note"]'))
    gen.execute(
        "INSERT INTO audit_log (invocation_id, action_api_name, actor, "
        "target_type, target_id, before_state, after_state, params) "
        "VALUES (gen_random_uuid(), 'gov_probe', 'dr.a', 'subject', '1', "
        "        %s, %s, %s)",
        ('{"code": "S1", "full_name": "Jane Dlamini"}',
         '{"code": "S1", "full_name": "Jane Mokoena"}',
         '{"secret_note": "hypertensive", "reference": "R-77"}'))
    gen.execute(
        "INSERT INTO proposal (action_api_name, proposed_params, proposed_by) "
        "VALUES ('gov_probe', %s, 'dr.a')",
        ('{"secret_note": "hypertensive", "reference": "R-77"}',))
    return gen


def _as_role(conn, role, query):
    """Run one SELECT as an app role. SET LOCAL expires with the transaction,
    so the connection comes back with its default identity."""
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        cur.execute(f"SET LOCAL ROLE {role}")
        cur.execute(query)
        return cur.fetchall()


# ── the wall itself ──────────────────────────────────────────────────────────
def test_app_read_cannot_select_the_base_tables(trail, conn):
    """The uncleared role's SELECT on the base table is a Postgres ERROR, not a
    redacted result — a reader holding the wrong relation name fails loudly
    instead of leaking quietly."""
    for table in ("audit_log", "proposal"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _as_role(conn, "app_read", f"SELECT * FROM {table}")


def test_the_view_redacts_with_the_registrys_own_flags(trail, conn):
    row = _as_role(conn, "app_read", "SELECT * FROM audit_log_redacted")[0]

    for state in (row["before_state"], row["after_state"]):
        assert state["full_name"] == privacy.REDACTED
        assert state["code"] == "S1", "non-personal fields must stay readable"
        assert "full_name" in state, \
            "the KEY must remain — a missing key reads as 'never changed'"

    # params carries action INPUTS — the leak the Python layer missed while the
    # proposal path was covered. The view redacts by action_type.pii_params.
    assert row["params"]["secret_note"] == privacy.REDACTED
    assert row["params"]["reference"] == "R-77"


def test_the_proposal_view_redacts_declared_parameters(trail, conn):
    row = _as_role(conn, "app_read", "SELECT * FROM proposal_redacted")[0]
    assert row["proposed_params"]["secret_note"] == privacy.REDACTED
    assert row["proposed_params"]["reference"] == "R-77"


def test_the_cleared_role_reads_the_trail_raw(trail, conn):
    """Redaction, not deletion: app_pii sees everything, through the row-scoped
    audit_log_cleared view (no app role holds the base table since 2026-10-31)."""
    row = _as_role(conn, "app_pii", "SELECT * FROM audit_log_cleared")[0]
    assert row["after_state"]["full_name"] == "Jane Mokoena"
    assert row["params"]["secret_note"] == "hypertensive"


# ── the headline: the guarantee survives a Python layer that forgot ──────────
def test_redaction_survives_a_python_layer_that_forgot(trail, conn, monkeypatch):
    """Disable every Python redaction call site and read through the normal
    governance API as an uncleared caller. If this passes, the guarantee lives
    in the database; if the values come back raw, it only ever lived in the
    discipline of remembering."""
    monkeypatch.setattr(privacy, "redact", lambda state, personal: state)

    audit = governance.list_audit(conn, "app_read")[0]
    assert audit["after_state"]["full_name"] == privacy.REDACTED
    assert audit["params"]["secret_note"] == privacy.REDACTED

    proposal = governance.list_proposals(conn, "app_read")[0]
    assert proposal["proposed_params"]["secret_note"] == privacy.REDACTED


def test_nothing_declared_means_nothing_redacted(gen, conn):
    """A target type with no pii properties and an action with empty pii_params
    pass through untouched — redaction is driven by declarations, and the
    absence of a declaration must not manufacture a mask."""
    gen.execute(
        "INSERT INTO action_type (api_name, params_schema, function_ref, "
        "requires_approval, pii_params, side_effect) "
        "VALUES ('gov_open', '{}', 'gov_open', false, '[]', 'test') "
        "ON CONFLICT (api_name) DO UPDATE SET pii_params = EXCLUDED.pii_params")
    gen.execute(
        "INSERT INTO audit_log (invocation_id, action_api_name, actor, "
        "target_type, target_id, after_state, params) "
        "VALUES (gen_random_uuid(), 'gov_open', 'dr.a', 'no_such_type', '9', "
        "        %s, %s)",
        ('{"reading": 41}', '{"note": "routine"}'))

    row = _as_role(conn, "app_read", "SELECT * FROM audit_log_redacted")[0]
    assert row["after_state"] == {"reading": 41}
    assert row["params"] == {"note": "routine"}


def test_the_python_depth_layer_now_covers_audit_params(trail, conn):
    """The regression pin for the leak itself: even with the database views out
    of the picture (pii role reads the unredacted view; rows then flow through
    the Python layer for an uncleared caller), audit params are redacted."""
    raw = [dict(r) for r in _as_role(conn, "app_pii", "SELECT * FROM audit_log_cleared")]
    redacted = governance._redact_audit(conn, raw, "app_read")
    assert redacted[0]["params"]["secret_note"] == privacy.REDACTED
    assert redacted[0]["params"]["reference"] == "R-77"
