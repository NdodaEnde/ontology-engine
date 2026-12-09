"""Integration: the municipal pack plugs into the core engine unchanged.

Each test pins one design decision of the pack, through the real action engine
and generated tables:

  * ten complaints about one failure are ONE incident with ONE assignment;
  * closed is not fixed — only the resident can confirm, and a dispute reopens;
  * SLA clocks run from the first report and survive reassignment;
  * escalation is deterministic, targets roles, and is idempotent per rung;
  * personal data is masked from the general role and redacted from the audit;
  * conduct reports are row-scoped and referral is restricted;
  * facility visits give exposure-normalised measures.
"""

import datetime
import hashlib

import psycopg
import pytest
from psycopg.rows import dict_row

import packs.municipal.functions  # noqa: F401 — registers the actions
from ontology_engine import engine
from ontology_engine.errors import NotAuthorized, RevalidationError, ValidationError
from ontology_engine.generator import apply_plan, build_plan
from packs.municipal import pack, queries, sweep
from tests import municipal_city as johannesburg
from packs.municipal.pseudonym import citizen_ref_for

CONSENT = "privacy-notice-v1"
T0 = datetime.datetime(2026, 12, 1, 8, 0, tzinfo=datetime.timezone.utc)
H = datetime.timedelta(hours=1)


@pytest.fixture
def city(gen):
    pack.load(gen)
    johannesburg.configure_access(gen)
    apply_plan(gen, build_plan(gen))
    johannesburg.load(gen)
    return gen


def _complain(conn, phone, *, at=T0, onset=None, channel="whatsapp", **extra):
    params = {"channel": channel, "channel_address": phone, "consent_version": CONSENT,
              "received_at": at.isoformat(), **extra}
    if onset:
        params["problem_started_at"] = onset.isoformat()
    engine.execute(conn, "register_complaint", params, "intake.bot")
    return conn.execute(
        "SELECT complaint_number FROM mu_complaint ORDER BY complaint_number DESC "
        "LIMIT 1").fetchone()["complaint_number"]


def _open_incident(conn, complaint_number, service="SVC-CUSTOMER", facility="CSC-E-01",
                   category="municipal_offices", title="Long queues, counters unattended"):
    new = {"title": title, "category": category, "service_code": service, "severity": "high"}
    if facility:
        new["facility_code"] = facility
    engine.execute(conn, "triage_complaint",
                   {"complaint_number": complaint_number, "new_incident": new}, "triage.officer")
    return conn.execute(
        "SELECT i.* FROM mu_incident i JOIN mu_complaint c ON c.incident_id = i.id "
        "WHERE c.complaint_number=%s", (complaint_number,)).fetchone()


def _incident(conn, number):
    return conn.execute("SELECT * FROM mu_incident WHERE incident_number=%s",
                        (number,)).fetchone()


def _select_as(conn, role, actor, query):
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        if actor is not None:
            cur.execute("SELECT set_config('app.actor', %s, true)", (actor,))
        cur.execute(f"SET LOCAL ROLE {role}")
        cur.execute(query)
        return cur.fetchall()


# ── schema ──────────────────────────────────────────────────────────────────

def test_pack_generates_prefixed_tables_with_link_columns(city):
    cols = {r["column_name"] for r in city.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='mu_incident'")}
    assert {"service_id", "facility_id", "ward_id", "asset_id", "assigned_unit_id",
            "case_state", "service_state", "problem_started_at", "first_reported_at"} <= cols
    # assignment lives on the incident, not on the complaint
    ccols = {r["column_name"] for r in city.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='mu_complaint'")}
    assert "incident_id" in ccols and "assigned_unit_id" not in ccols


def test_instance_loads_and_is_idempotent(city):
    johannesburg.load(city)                              # second run: no duplicates
    assert city.execute("SELECT count(*) AS n FROM mu_region").fetchone()["n"] == 7
    assert city.execute(
        "SELECT count(*) AS n FROM mu_service_standard WHERE status='proposed'"
    ).fetchone()["n"] == 3


# ── citizens & consent ──────────────────────────────────────────────────────

def test_one_phone_is_one_citizen_across_channels_and_formats(city):
    _complain(city, "082 555 0101", channel="whatsapp")
    _complain(city, "+27825550101", channel="sms")
    assert city.execute("SELECT count(*) AS n FROM mu_citizen").fetchone()["n"] == 1
    ref = city.execute("SELECT citizen_ref FROM mu_citizen").fetchone()["citizen_ref"]
    assert ref == citizen_ref_for("sms", "27825550101") and "555" not in ref


def test_no_complaint_without_consent(city):
    with pytest.raises(ValidationError):
        engine.execute(city, "register_complaint",
                       {"channel": "whatsapp", "channel_address": "0825550101"}, "intake.bot")


# ── complaint ≠ incident ────────────────────────────────────────────────────

def test_ten_complaints_are_one_incident_with_one_assignment(city):
    first = _complain(city, "0820000000", at=T0 + 2 * H, onset=T0 - 72 * H)
    inc = _open_incident(city, first)
    for i in range(1, 10):
        # one of them reported EARLIER than the complaint that opened the incident
        at = T0 + (i - 5) * H
        num = _complain(city, f"08200000{i:02d}", at=at)
        engine.execute(city, "triage_complaint",
                       {"complaint_number": num, "incident_number": inc["incident_number"]},
                       "triage.officer")
    engine.execute(city, "assign_incident",
                   {"incident_number": inc["incident_number"], "unit_code": "RCS-E"}, "dispatcher")

    after = _incident(city, inc["incident_number"])
    assert after["complaint_count"] == 10
    assert city.execute("SELECT count(*) AS n FROM mu_incident").fetchone()["n"] == 1
    # the clock starts at the earliest report; the problem is older still
    assert after["first_reported_at"] == T0 - 4 * H
    assert after["problem_started_at"] == T0 - 72 * H
    assert after["ack_due_at"] == T0 - 4 * H + 24 * H          # STD-OFFICE ack 24h
    assert after["case_state"] == "assigned"


def test_a_complaint_links_once(city):
    num = _complain(city, "0821111111")
    _open_incident(city, num)
    with pytest.raises(RevalidationError, match="already linked"):
        _open_incident(city, num)


# ── closed ≠ fixed ──────────────────────────────────────────────────────────

def _assigned_incident(city, phone="0822222222"):
    num = _complain(city, phone)
    inc = _open_incident(city, num, service="SVC-WATER-LEAK", facility=None,
                         category="water", title="Burst main, Pilot ward 1")
    engine.execute(city, "assign_incident",
                   {"incident_number": inc["incident_number"], "unit_code": "JW-E"}, "dispatcher")
    return inc["incident_number"]


def _evidence(city, subject_type, subject_number):
    engine.execute(city, "add_evidence", {
        "subject_type": subject_type, "subject_number": subject_number, "kind": "photo",
        "storage_uri": "s3://evidence/x.jpg", "sha256": hashlib.sha256(b"x").hexdigest(),
        "submitted_by": "official"}, "field.officer")
    return city.execute("SELECT evidence_ref FROM mu_evidence ORDER BY evidence_ref DESC "
                        "LIMIT 1").fetchone()["evidence_ref"]


def test_resolved_closure_requires_evidence_of_this_incident(city):
    number = _assigned_incident(city)
    with pytest.raises(ValidationError):
        engine.execute(city, "close_incident", {
            "incident_number": number, "outcome": "resolved", "closure_note": "fixed"}, "mgr")

    other = _assigned_incident(city, phone="0823333333")
    foreign = _evidence(city, "incident", other)
    with pytest.raises(RevalidationError, match="not attached"):
        engine.execute(city, "close_incident", {
            "incident_number": number, "outcome": "resolved", "closure_note": "fixed",
            "evidence_refs": [foreign]}, "mgr")


def test_closed_is_not_fixed_until_the_resident_confirms(city):
    number = _assigned_incident(city)
    engine.execute(city, "record_intervention",
                   {"incident_number": number, "description": "Main repaired", "completed": True},
                   "field.officer")
    iv = city.execute("SELECT intervention_number FROM mu_intervention").fetchone()
    ev = _evidence(city, "intervention", iv["intervention_number"])
    engine.execute(city, "close_incident", {
        "incident_number": number, "outcome": "resolved", "closure_note": "Main repaired",
        "evidence_refs": [ev]}, "mgr")

    closed = _incident(city, number)
    assert (closed["case_state"], closed["service_state"]) == ("closed", "claimed_restored")
    k = queries.incident_kpis(city, as_of=T0)
    assert k["closure_rate"] == 100 and k["resolution_rate"] == 0     # closed, not resolved

    ref = citizen_ref_for("whatsapp", "0822222222")
    engine.execute(city, "record_feedback",
                   {"incident_number": number, "citizen_ref": ref, "restored": True, "rating": 4},
                   "intake.bot")
    assert _incident(city, number)["service_state"] == "confirmed"
    assert queries.incident_kpis(city, as_of=T0)["resolution_rate"] == 100


def test_a_disputed_closure_reopens_the_case(city):
    number = _assigned_incident(city)
    engine.execute(city, "close_incident", {
        "incident_number": number, "outcome": "partially_resolved",
        "closure_note": "Temporary clamp"}, "mgr")
    engine.execute(city, "record_feedback", {
        "incident_number": number, "citizen_ref": citizen_ref_for("whatsapp", "0822222222"),
        "restored": False}, "intake.bot")
    inc = _incident(city, number)
    assert (inc["case_state"], inc["service_state"], inc["reopen_count"]) == \
        ("in_progress", "disputed", 1)
    assert queries.incident_kpis(city, as_of=T0)["reopen_rate"] == 100


def test_only_a_reporter_can_verify(city):
    number = _assigned_incident(city)
    engine.execute(city, "close_incident", {
        "incident_number": number, "outcome": "not_municipal", "closure_note": "Private"}, "mgr")
    _complain(city, "0829999999")                      # a citizen, but not on this incident
    with pytest.raises(RevalidationError, match="only a resident who reported"):
        engine.execute(city, "record_feedback", {
            "incident_number": number, "citizen_ref": citizen_ref_for("sms", "0829999999"),
            "restored": True}, "intake.bot")


# ── SLA & escalation ────────────────────────────────────────────────────────

def test_reassignment_keeps_the_residents_clock(city):
    number = _assigned_incident(city)
    before = _incident(city, number)
    engine.execute(city, "acknowledge_incident", {"incident_number": number}, "jw.supervisor")
    engine.execute(city, "assign_incident",
                   {"incident_number": number, "unit_code": "JW-HQ"}, "dispatcher")
    after = _incident(city, number)
    assert after["resolve_due_at"] == before["resolve_due_at"]
    assert (after["case_state"], after["acknowledged_at"]) == ("assigned", None)


def test_escalation_sweep_climbs_the_ladder_once_per_rung(city):
    num = _complain(city, "0824444444", at=T0)
    inc = _open_incident(city, num)
    engine.execute(city, "assign_incident",
                   {"incident_number": inc["incident_number"], "unit_code": "RCS-E"}, "dispatcher")

    # 25h: ack (24h) overdue → supervisor
    done, _ = sweep.run(city, as_of=T0 + 25 * H)
    assert done == [(inc["incident_number"], 1, "ack_overdue")]
    assert sweep.run(city, as_of=T0 + 26 * H) == ([], [])          # idempotent

    # 121h: resolve (120h) overdue → straight to director
    done, _ = sweep.run(city, as_of=T0 + 121 * H)
    assert done == [(inc["incident_number"], 3, "resolve_overdue")]

    rows = city.execute(
        "SELECT e.level, rp.position_code FROM mu_escalation e "
        "JOIN mu_role_position rp ON rp.id = e.escalated_to_id ORDER BY e.level").fetchall()
    assert [(r["level"], r["position_code"]) for r in rows] == \
        [(1, "RCS-E-SUP"), (3, "RCS-HQ-DIR")]


def test_unassigned_incidents_escalate_too(city):
    # Slow triage must not hide inside the SLA: the clock started at the report.
    num = _complain(city, "0825555555", at=T0)
    inc = _open_incident(city, num)
    done, _ = sweep.run(city, as_of=T0 + 49 * H)
    assert done == [(inc["incident_number"], 2, "action_overdue")]


# ── privacy ─────────────────────────────────────────────────────────────────

def test_personal_data_is_masked_from_the_general_role(city):
    _complain(city, "0826666666", raw_text="The official Mr X asked me for R200")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _select_as(city, "app_read", None, "SELECT channel_address FROM mu_citizen")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _select_as(city, "app_read", None, "SELECT raw_text FROM mu_complaint")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _select_as(city, "app_read", None, "SELECT suggested FROM mu_complaint")
    rows = _select_as(city, "app_read", None, "SELECT category, triage_state FROM mu_complaint")
    assert len(rows) == 1


def test_audit_trail_does_not_leak_the_phone_number(city):
    _complain(city, "0827777777", raw_text="no water")
    rows = _select_as(city, "app_read", None, "SELECT * FROM audit_log_redacted")
    assert rows and "0827777777" not in str(rows) and "no water" not in str(rows)


# ── conduct ─────────────────────────────────────────────────────────────────

def test_conduct_reports_are_row_scoped_and_referral_is_restricted(city):
    num = _complain(city, "0828888888", facility_code="CSC-E-01")
    # Without a grant even the intake channel cannot file (see grant_intake_channel).
    with pytest.raises(NotAuthorized):
        engine.execute(city, "file_conduct_report", {
            "classification": "conduct_concern", "narrative": "rude"}, "intake.bot")
    johannesburg.grant_intake_channel(city, "intake.bot")
    engine.execute(city, "file_conduct_report", {
        "classification": "corruption_indicator", "complaint_number": num,
        "narrative": "Asked for an extra payment to process my application"}, "intake.bot")
    report = city.execute("SELECT report_number, facility_id FROM mu_conduct_report").fetchone()
    assert report["facility_id"] is not None                # inherited from the complaint

    # no grant, no rows — even for a facility manager
    assert _select_as(city, "app_read", "facility.manager",
                      "SELECT report_number FROM mu_conduct_report") == []

    with pytest.raises(NotAuthorized):
        engine.execute(city, "refer_conduct_report",
                       {"report_number": report["report_number"], "referred_to": "GFIS"},
                       "facility.manager")

    city.execute("INSERT INTO app_user (username) VALUES ('integrity.officer')")
    johannesburg.grant_integrity_officer(city, "integrity.officer")
    assert len(_select_as(city, "app_read", "integrity.officer",
                          "SELECT report_number FROM mu_conduct_report")) == 1
    engine.execute(city, "refer_conduct_report",
                   {"report_number": report["report_number"], "referred_to": "GFIS"},
                   "integrity.officer")
    assert city.execute("SELECT state FROM mu_conduct_report").fetchone()["state"] == "referred"


def test_only_investigators_conclusions_are_recorded_once_after_referral(city):
    """The platform records findings; it never makes them."""
    johannesburg.grant_intake_channel(city, "intake.bot")
    city.execute("INSERT INTO app_user (username) VALUES ('integrity.officer') ON CONFLICT DO NOTHING")
    johannesburg.grant_integrity_officer(city, "integrity.officer")
    engine.execute(city, "file_conduct_report", {
        "classification": "corruption_indicator", "narrative": "Cash asked to skip the queue"}, "intake.bot")
    num = city.execute("SELECT report_number FROM mu_conduct_report").fetchone()["report_number"]
    outcome = {"report_number": num, "outcome": "substantiated", "outcome_ref": "GFIS-2026-0142"}

    with pytest.raises(RevalidationError):              # not referred: nobody has investigated
        engine.execute(city, "record_conduct_outcome", outcome, "integrity.officer")
    engine.execute(city, "refer_conduct_report", {"report_number": num, "referred_to": "GFIS"},
                   "integrity.officer")
    with pytest.raises(NotAuthorized):                  # only the integrity function records it
        engine.execute(city, "record_conduct_outcome", outcome, "facility.manager")
    with pytest.raises(ValidationError):                # the investigators' reference is required
        engine.execute(city, "record_conduct_outcome", {**outcome, "outcome_ref": ""}, "integrity.officer")

    engine.execute(city, "record_conduct_outcome",
                   {**outcome, "summary": "Official named in the report was found to have asked for payment"},
                   "integrity.officer")
    r = city.execute("SELECT state, outcome, outcome_ref FROM mu_conduct_report").fetchone()
    assert (r["state"], r["outcome"], r["outcome_ref"]) == ("closed", "substantiated", "GFIS-2026-0142")
    with pytest.raises(RevalidationError):              # recorded once
        engine.execute(city, "record_conduct_outcome", {**outcome, "outcome": "not_substantiated"},
                       "integrity.officer")
    redacted = _select_as(city, "app_read", "integrity.officer", "SELECT params FROM audit_log_redacted "
                                                  "WHERE action_api_name='record_conduct_outcome'")
    assert redacted and "found to have asked" not in str(redacted)   # the summary is personal data


# ── visits ──────────────────────────────────────────────────────────────────

def test_visits_give_normalised_facility_measures(city):
    for i, (minutes, outcome) in enumerate([(30, "helped"), (180, "not_helped"),
                                            (240, "turned_away"), (60, "helped")]):
        token = f"VISIT-{i:04d}"
        engine.execute(city, "check_in_visit", {"facility_code": "CSC-E-01", "visit_token": token,
                                                "arrived_at": T0.isoformat()}, "qr.gateway")
        engine.execute(city, "check_out_visit", {"visit_token": token, "outcome": outcome,
                                                 "left_at": (T0 + minutes * datetime.timedelta(minutes=1)).isoformat()},
                       "qr.gateway")
    _complain(city, "0821212121", facility_code="CSC-E-01")

    stats = {r["facility_code"]: r for r in queries.facility_visit_stats(city)}
    s = stats["CSC-E-01"]
    assert (s["visits"], s["median_minutes"], s["pct_not_helped"]) == (4, 120, 50)
    assert s["complaints_per_100_visits"] == 25
    assert stats["CSC-E-02"]["visits"] == 0

    with pytest.raises(RevalidationError, match="already checked out"):
        engine.execute(city, "check_out_visit",
                       {"visit_token": "VISIT-0000", "outcome": "helped"}, "qr.gateway")


def test_external_references_preserve_the_citys_case_history(city):
    number = _assigned_incident(city)
    engine.execute(city, "record_external_reference", {
        "subject_type": "incident", "subject_number": number,
        "system": "joburg_connect", "reference": "JC-123456"}, "integration")
    with pytest.raises(RevalidationError):
        engine.execute(city, "record_external_reference", {
            "subject_type": "incident", "subject_number": number,
            "system": "joburg_connect", "reference": "JC-123456"}, "integration")


# ── the outbox ──────────────────────────────────────────────────────────────

def test_a_notification_is_recorded_before_it_is_sent_and_once_only(city):
    _complain(city, "0821230001")
    ref = citizen_ref_for("whatsapp", "0821230001")
    params = {"notification_key": "restoration:INC-1:abc", "purpose": "restoration_check",
              "channel": "whatsapp", "body": "Is it fixed?", "citizen_ref": ref}
    engine.execute(city, "queue_notification", params, "system")
    row = city.execute("SELECT status, attempts, address FROM mu_notification").fetchone()
    assert (row["status"], row["attempts"], row["address"]) == ("queued", 0, "0821230001")
    with pytest.raises(RevalidationError, match="already queued"):
        engine.execute(city, "queue_notification", params, "system")      # a retry cannot double-send

    engine.execute(city, "record_delivery", {"notification_key": params["notification_key"],
                                             "outcome": "failed", "error": "timeout"}, "dispatcher")
    engine.execute(city, "record_delivery", {"notification_key": params["notification_key"],
                                             "outcome": "sent", "provider_message_id": "wamid.1"}, "dispatcher")
    engine.execute(city, "record_delivery", {"notification_key": params["notification_key"],
                                             "outcome": "answered"}, "dispatcher")
    row = city.execute("SELECT status, attempts, provider_message_id FROM mu_notification").fetchone()
    assert (row["status"], row["attempts"], row["provider_message_id"]) == ("answered", 2, "wamid.1")
    with pytest.raises(RevalidationError, match="already answered"):
        engine.execute(city, "record_delivery", {"notification_key": params["notification_key"],
                                                 "outcome": "sent"}, "dispatcher")


def test_the_outbox_body_and_address_are_personal_data(city):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _select_as(city, "app_read", None, "SELECT body FROM mu_notification")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _select_as(city, "app_read", None, "SELECT address FROM mu_notification")


def test_a_rating_completes_the_residents_own_feedback_once(city):
    number = _assigned_incident(city)
    engine.execute(city, "close_incident", {"incident_number": number, "outcome": "not_municipal",
                                            "closure_note": "Private property"}, "mgr")
    ref = citizen_ref_for("whatsapp", "0822222222")
    with pytest.raises(RevalidationError, match="no feedback"):
        engine.execute(city, "record_rating", {"incident_number": number, "citizen_ref": ref, "rating": 4}, "bot")
    engine.execute(city, "record_feedback", {"incident_number": number, "citizen_ref": ref,
                                             "restored": True}, "bot")
    engine.execute(city, "record_rating", {"incident_number": number, "citizen_ref": ref, "rating": 4}, "bot")
    assert city.execute("SELECT rating FROM mu_feedback").fetchone()["rating"] == 4
    with pytest.raises(RevalidationError, match="already been rated"):
        engine.execute(city, "record_rating", {"incident_number": number, "citizen_ref": ref, "rating": 5}, "bot")


def test_an_officials_closure_photo_must_be_new(city):
    first = _assigned_incident(city)
    _evidence(city, "incident", first)                                   # sha256(b"x") — fine the first time
    second = _assigned_incident(city, phone="0823334444")
    with pytest.raises(RevalidationError, match="already on record"):
        _evidence(city, "incident", second)                               # the same file on another case
    # a resident's "before" photo cannot be reused as the official's "after" photo
    num = city.execute("SELECT complaint_number FROM mu_complaint ORDER BY complaint_number DESC LIMIT 1"
                       ).fetchone()["complaint_number"]
    engine.execute(city, "add_evidence", {
        "subject_type": "complaint", "subject_number": num, "kind": "photo", "storage_uri": "s3://r.jpg",
        "sha256": hashlib.sha256(b"before").hexdigest(), "submitted_by": "citizen"}, "intake")
    with pytest.raises(RevalidationError, match="resident's photo"):
        engine.execute(city, "add_evidence", {
            "subject_type": "incident", "subject_number": second, "kind": "photo", "storage_uri": "s3://o.jpg",
            "sha256": hashlib.sha256(b"before").hexdigest(), "submitted_by": "official"}, "field.officer")
    # residents may share the same photo
    engine.execute(city, "add_evidence", {
        "subject_type": "complaint", "subject_number": num, "kind": "photo", "storage_uri": "s3://r2.jpg",
        "sha256": hashlib.sha256(b"before").hexdigest(), "submitted_by": "citizen"}, "intake")


def _flagged_closure(city, actor="field.officer"):
    number = _assigned_incident(city, phone="0825556666")
    engine.execute(city, "add_evidence", {
        "subject_type": "incident", "subject_number": number, "kind": "photo", "storage_uri": "s3://c.jpg",
        "sha256": hashlib.sha256(b"closure").hexdigest(), "submitted_by": "official",
        "review_flag": "near-duplicate"}, actor)
    ev = city.execute("SELECT evidence_ref FROM mu_evidence ORDER BY evidence_ref DESC LIMIT 1").fetchone()["evidence_ref"]
    engine.execute(city, "close_incident", {"incident_number": number, "outcome": "resolved",
                                            "closure_note": "Fixed", "evidence_refs": [ev]}, actor)
    city.execute("INSERT INTO app_user (username) VALUES ('supervisor') ON CONFLICT DO NOTHING")
    city.execute("INSERT INTO user_role (username, role) VALUES ('supervisor','closure_reviewer'), "
                 "('field.officer','closure_reviewer') ON CONFLICT DO NOTHING")
    return number, ev


def test_a_rejected_closure_photo_reopens_the_case(city):
    city.execute("INSERT INTO app_user (username) VALUES ('field.officer') ON CONFLICT DO NOTHING")
    number, ev = _flagged_closure(city)
    with pytest.raises(ValidationError):
        engine.execute(city, "review_closure_evidence",
                       {"incident_number": number, "evidence_ref": ev, "outcome": "rejected"}, "supervisor")
    engine.execute(city, "review_closure_evidence", {"incident_number": number, "evidence_ref": ev,
                                                     "outcome": "rejected", "note": "Photo is of a different street"},
                   "supervisor")
    inc = _incident(city, number)
    assert (inc["case_state"], inc["service_state"], inc["reopen_count"]) == ("in_progress", "unknown", 1)
    with pytest.raises(RevalidationError, match="already reviewed"):
        engine.execute(city, "review_closure_evidence", {"incident_number": number, "evidence_ref": ev,
                                                         "outcome": "accepted"}, "supervisor")


def test_nobody_reviews_their_own_closure_and_only_reviewers_review(city):
    city.execute("INSERT INTO app_user (username) VALUES ('field.officer') ON CONFLICT DO NOTHING")
    number, ev = _flagged_closure(city)
    with pytest.raises(RevalidationError, match="added themselves"):
        engine.execute(city, "review_closure_evidence", {"incident_number": number, "evidence_ref": ev,
                                                         "outcome": "accepted"}, "field.officer")
    with pytest.raises(NotAuthorized):
        engine.execute(city, "review_closure_evidence", {"incident_number": number, "evidence_ref": ev,
                                                         "outcome": "accepted"}, "someone.else")
    engine.execute(city, "review_closure_evidence", {"incident_number": number, "evidence_ref": ev,
                                                     "outcome": "accepted"}, "supervisor")
    assert _incident(city, number)["case_state"] == "closed"


# ── field spot-checks of unanswered closures ───────────────────────────────

def _silent_closure(city, phone="0827778888", closer="field.officer"):
    number = _assigned_incident(city, phone=phone)
    engine.execute(city, "close_incident", {"incident_number": number, "outcome": "partially_resolved",
                                            "closure_note": "Done"}, closer)
    city.execute("UPDATE mu_incident SET service_state='claimed_restored' WHERE incident_number=%s", (number,))
    city.execute("INSERT INTO app_user (username) VALUES ('supervisor'), ('field.officer') ON CONFLICT DO NOTHING")
    city.execute("INSERT INTO user_role (username, role) VALUES ('supervisor','closure_reviewer'), "
                 "('field.officer','closure_reviewer') ON CONFLICT DO NOTHING")
    return number


def _draw(city, number, month="2026-11-01"):
    engine.execute(city, "draw_field_check", {"incident_number": number, "sample_month": month,
                                              "reason": "random sample of unanswered closures (10%)"}, "closure.sampler")
    return city.execute("SELECT check_number FROM mu_field_check ORDER BY check_number DESC LIMIT 1"
                        ).fetchone()["check_number"]


def test_a_silent_closure_is_drawn_once_a_month_and_only_if_silent(city):
    number = _silent_closure(city)
    _draw(city, number)
    with pytest.raises(RevalidationError, match="already in that month"):
        _draw(city, number)
    _draw(city, number, month="2026-12-01")                    # a later month may draw it again
    with pytest.raises(ValidationError, match="first day"):
        _draw(city, number, month="2026-12-05")
    open_case = _assigned_incident(city, phone="0829990000")
    with pytest.raises(RevalidationError, match="only a closure"):
        _draw(city, open_case)


def test_not_fixed_in_the_field_reopens_the_case(city):
    number = _silent_closure(city)
    check = _draw(city, number)
    with pytest.raises(ValidationError):                       # a reopening needs a note
        engine.execute(city, "record_field_check", {"check_number": check, "verdict": "not_fixed"}, "supervisor")
    engine.execute(city, "record_field_check", {"check_number": check, "verdict": "not_fixed",
                                                "note": "Pipe still leaking at the meter"}, "supervisor")
    inc = _incident(city, number)
    assert (inc["case_state"], inc["service_state"], inc["reopen_count"]) == ("in_progress", "unknown", 1)
    with pytest.raises(RevalidationError, match="already recorded"):
        engine.execute(city, "record_field_check", {"check_number": check, "verdict": "fixed"}, "supervisor")


def test_fixed_in_the_field_is_not_a_residents_confirmation(city):
    number = _silent_closure(city)
    check = _draw(city, number)
    engine.execute(city, "record_field_check", {"check_number": check, "verdict": "fixed"}, "supervisor")
    inc = _incident(city, number)
    assert (inc["case_state"], inc["service_state"]) == ("closed", "claimed_restored")


def test_nobody_inspects_their_own_closure_and_only_reviewers_inspect(city):
    number = _silent_closure(city)
    check = _draw(city, number)
    with pytest.raises(RevalidationError, match="they made themselves"):
        engine.execute(city, "record_field_check", {"check_number": check, "verdict": "fixed"}, "field.officer")
    with pytest.raises(NotAuthorized):
        engine.execute(city, "record_field_check", {"check_number": check, "verdict": "fixed"}, "someone.else")
