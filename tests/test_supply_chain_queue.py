"""The alert queue and instruction workflow — Tier 1 of the Clinix proposal.

Same thesis as the other packs: declarative registry rows -> the generator stands
up the tables -> the actions run through the core engine unchanged, gated,
locked and audited. What is specific here is the two constraints the pilot's
commercial terms rest on:

  * the instruction record carries the invocation_id of the action that issued it
    (it IS the outbox record, with a human where a dispatcher will later stand);
  * closure is three-state with a controlled vocabulary, because instruction
    adherence is contractually load-bearing.
"""

import pytest

import packs.supply_chain.functions  # noqa: F401 — registers the domain functions
from ontology_engine import engine
from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.generator import apply_plan, build_plan
from packs.supply_chain import pack
from packs.supply_chain.functions import instruction_metrics, value_actioned


@pytest.fixture
def queue(gen):
    """Registry rows + generated tables + a clean pair of number sequences."""
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("ALTER SEQUENCE alert_number_seq RESTART WITH 1")
    gen.execute("ALTER SEQUENCE instruction_number_seq RESTART WITH 1")
    return gen


def raise_alert(conn, **kw):
    params = {"alert_class": "expiry_risk",
              "summary": "40 units of ceftriaxone expire in 62 days at HOSP_A",
              "recommendation": "Transfer 40 units to HOSP_B, which burns 4/day",
              "value_at_risk": 1600.0}
    params.update(kw)
    engine.execute(conn, "raise_alert", params, "alice")
    return conn.execute(
        "SELECT * FROM sc_alert ORDER BY raised_at DESC LIMIT 1").fetchone()


def issue(conn, alert_number, **kw):
    params = {"alert_number": alert_number, "owner": "pharm.manager",
              "owner_email": "manager@example.test",
              "body": "Transfer 40 units of ceftriaxone from HOSP_A to HOSP_B"}
    params.update(kw)
    result = engine.invoke(conn, "issue_instruction", params, "alice")
    row = conn.execute(
        "SELECT * FROM sc_instruction ORDER BY issued_at DESC LIMIT 1").fetchone()
    return row, result["invocation_id"]


# --- the pack plugs into the engine unchanged -------------------------------

def test_generator_stands_up_the_queue_tables_with_the_alert_link(queue):
    cols = {r["column_name"] for r in queue.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='sc_instruction'"
    ).fetchall()}
    assert "alert_id" in cols            # alert_instructions link FK
    assert "invocation_id" in cols
    assert {"outcome", "reason_code", "variance_note"} <= cols


def test_alerts_and_instructions_are_human_numbered(queue):
    a = raise_alert(queue)
    assert a["alert_number"] == "ALT-000001"
    i, _ = issue(queue, a["alert_number"])
    assert i["instruction_number"] == "INS-000001"


# --- Tier 1: no alert without an action path --------------------------------

def test_an_alert_without_a_recommendation_is_refused_by_the_schema(queue):
    with pytest.raises(ValidationError):
        engine.execute(queue, "raise_alert",
                       {"alert_class": "expiry_risk", "summary": "something"}, "alice")


def test_a_whitespace_recommendation_is_refused_in_the_write_path(queue):
    """The schema's minLength cannot see through a space. The invariant is
    enforced where it cannot be routed around."""
    with pytest.raises(RevalidationError, match="without a concrete recommendation"):
        engine.execute(queue, "raise_alert",
                       {"alert_class": "expiry_risk", "summary": "s",
                        "recommendation": "   "}, "alice")


# --- constraint 1: the instruction IS the outbox record ---------------------

def test_instruction_carries_the_invocation_id_of_the_action_that_issued_it(queue):
    a = raise_alert(queue)
    row, invocation_id = issue(queue, a["alert_number"])

    assert str(row["invocation_id"]) == str(invocation_id)

    # ...and that is the same id its audit rows are written under, so the audit
    # trail joins to the instruction without a second identity in between.
    audited = queue.execute(
        "SELECT target_type FROM audit_log WHERE invocation_id = %s",
        (invocation_id,)).fetchall()
    assert [r["target_type"] for r in audited] == ["instruction"]


def test_every_action_is_audited_in_the_same_transaction(queue):
    a = raise_alert(queue)
    issue(queue, a["alert_number"])
    kinds = {r["action_api_name"] for r in queue.execute(
        "SELECT DISTINCT action_api_name FROM audit_log").fetchall()}
    assert {"raise_alert", "issue_instruction"} <= kinds


# --- constraint 2: three-state closure, controlled vocabulary ---------------

def test_closure_as_instructed_needs_no_reason_code(queue):
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "executed_as_instructed", "closed_by": "pharm.manager"},
                   "alice")
    closed = queue.execute("SELECT * FROM sc_instruction WHERE id=%s", (row["id"],)).fetchone()
    assert closed["state"] == "closed"
    assert closed["outcome"] == "executed_as_instructed"
    assert closed["link_used_at"] is not None


def test_variance_without_a_reason_code_is_refused(queue):
    """Free text alone yields anecdotes. A variance closure that cannot be
    counted is not a closure we are willing to record."""
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    with pytest.raises(ValidationError):
        engine.execute(queue, "close_instruction",
                       {"instruction_number": row["instruction_number"],
                        "outcome": "executed_with_variance", "closed_by": "p"}, "alice")


def test_variance_reason_must_come_from_the_controlled_vocabulary(queue):
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    with pytest.raises(ValidationError):
        engine.execute(queue, "close_instruction",
                       {"instruction_number": row["instruction_number"],
                        "outcome": "executed_with_variance", "closed_by": "p",
                        "reason_code": "felt_like_it", "variance_note": "n"}, "alice")


def test_not_executed_requires_a_coded_reason_but_no_note(queue):
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "not_executed", "closed_by": "p",
                    "reason_code": "stock_not_found"}, "alice")
    closed = queue.execute("SELECT * FROM sc_instruction WHERE id=%s", (row["id"],)).fetchone()
    assert closed["reason_code"] == "stock_not_found"


def test_a_closure_is_recorded_once(queue):
    """A re-posted closure form must not produce two closures — that would
    corrupt the adherence metric Tier 2 turns on."""
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    params = {"instruction_number": row["instruction_number"],
              "outcome": "executed_as_instructed", "closed_by": "p"}
    engine.execute(queue, "close_instruction", params, "alice")
    with pytest.raises(RevalidationError, match="already closed"):
        engine.execute(queue, "close_instruction", params, "alice")


# --- the loop closes --------------------------------------------------------

def test_alert_resolves_only_when_every_instruction_is_closed(queue):
    a = raise_alert(queue)
    first, _ = issue(queue, a["alert_number"])
    second, _ = issue(queue, a["alert_number"], owner="theatre.lead")

    engine.execute(queue, "close_instruction",
                   {"instruction_number": first["instruction_number"],
                    "outcome": "executed_as_instructed", "closed_by": "p"}, "alice")
    assert queue.execute("SELECT state FROM sc_alert WHERE id=%s",
                         (a["id"],)).fetchone()["state"] != "resolved"

    engine.execute(queue, "close_instruction",
                   {"instruction_number": second["instruction_number"],
                    "outcome": "not_executed", "closed_by": "p",
                    "reason_code": "no_capacity"}, "alice")
    assert queue.execute("SELECT state FROM sc_alert WHERE id=%s",
                         (a["id"],)).fetchone()["state"] == "resolved"


def test_acknowledging_a_resolved_alert_is_refused(queue):
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "executed_as_instructed", "closed_by": "p"}, "alice")
    with pytest.raises(RevalidationError, match="not open"):
        engine.execute(queue, "acknowledge_alert",
                       {"alert_number": a["alert_number"]}, "alice")


def test_instructions_cannot_be_issued_against_a_resolved_alert(queue):
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "executed_as_instructed", "closed_by": "p"}, "alice")
    with pytest.raises(RevalidationError, match="already resolved"):
        issue(queue, a["alert_number"])


# --- the measurement base falls out of the log ------------------------------

def test_metrics_come_out_of_the_instruction_log_without_hand_assembly(queue):
    outcomes = [
        ("executed_as_instructed", None, None),
        ("executed_as_instructed", None, None),
        ("executed_with_variance", "partial_quantity", "only 20 of 40 moved"),
        ("not_executed", "stock_not_found", None),
    ]
    for outcome, reason, note in outcomes:
        a = raise_alert(queue)
        row, _ = issue(queue, a["alert_number"])
        params = {"instruction_number": row["instruction_number"],
                  "outcome": outcome, "closed_by": "p"}
        if reason:
            params["reason_code"] = reason
        if note:
            params["variance_note"] = note
        engine.execute(queue, "close_instruction", params, "alice")

    m = instruction_metrics(queue)
    assert m["issued"] == 4 and m["closed"] == 4 and m["outstanding"] == 0
    assert m["adherence"] == 0.5                     # 2 of 4 exactly as instructed
    assert m["with_variance"] == 1 and m["not_executed"] == 1
    assert m["avg_hours_to_close"] is not None
    assert {r["reason_code"] for r in m["variance_reasons"]} == {
        "partial_quantity", "stock_not_found"}


def test_adherence_is_measured_over_closed_not_issued(queue):
    """An unclosed backlog is a different failure with a different owner, and
    Tier 2 turns on telling the two apart."""
    a = raise_alert(queue)
    row, _ = issue(queue, a["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "executed_as_instructed", "closed_by": "p"}, "alice")
    b = raise_alert(queue)
    issue(queue, b["alert_number"])                  # left outstanding

    m = instruction_metrics(queue)
    assert m["issued"] == 2 and m["closed"] == 1 and m["outstanding"] == 1
    assert m["adherence"] == 1.0


def test_value_actioned_counts_an_alert_once_however_many_instructions(queue):
    a = raise_alert(queue, value_at_risk=1600.0)
    first, _ = issue(queue, a["alert_number"])
    second, _ = issue(queue, a["alert_number"], owner="theatre.lead")
    for row in (first, second):
        engine.execute(queue, "close_instruction",
                       {"instruction_number": row["instruction_number"],
                        "outcome": "executed_as_instructed", "closed_by": "p"}, "alice")

    unactioned = raise_alert(queue, value_at_risk=999.0)
    row, _ = issue(queue, unactioned["alert_number"])
    engine.execute(queue, "close_instruction",
                   {"instruction_number": row["instruction_number"],
                    "outcome": "not_executed", "closed_by": "p",
                    "reason_code": "stock_not_found"}, "alice")

    assert value_actioned(queue) == 1600.0


def test_pack_load_seeds_alert_class_rows_into_the_registry(queue):
    """The derivation reads the DATABASE, so declarations that live only in
    Python leave a correctly-installed pack looking uninstalled: require_mode
    refuses it and the capability profile shows nothing enabled."""
    from ontology_engine.capability import derive
    from ontology_engine.registry import load_alert_classes, load_bindings
    from packs.supply_chain.pack import W1_WORKFLOW

    declared = load_alert_classes(queue, W1_WORKFLOW)
    assert {c.name for c in declared} == {
        "expiry_risk", "stock_out_projection", "supplier_otif",
        "late_movement", "energy_gated_cold_chain"}

    # any-of groups survive the round trip through jsonb
    projection = next(c for c in declared if c.name == "stock_out_projection")
    assert projection.requires_any == (("demand_signal", "forecast"),)

    # and the whole thing derives without a hand-built binding set
    profile = derive(W1_WORKFLOW, declared, load_bindings(queue))
    assert profile.classes
