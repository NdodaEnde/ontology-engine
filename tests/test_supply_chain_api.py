"""The closure link end to end — the only unauthenticated action path there is.

Two things under test. That the loop actually closes: an instruction is issued,
e-mailed, opened from the link, closed with a real outcome, and lands in the
measurement base without hand assembly. And that the route is not an oracle: a
guessed id, a tampered token, a spent link and an expired link are all refused
the same way.
"""

import pytest
from fastapi.testclient import TestClient

import packs.supply_chain.functions  # noqa: F401 — registers the domain functions
from ontology_engine import engine, notify, signed_links
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime import app as app_module
from ontology_engine.runtime.pack_api import include_pack_routers, registered_routers
from packs.supply_chain import pack
from packs.supply_chain.api import instruction_email
from packs.supply_chain.functions import instruction_metrics

# A deployment sets OE_PACKS, so `app` mounts pack routers at import. Here the
# pack is imported after `app`, so mount what that import registered.
include_pack_routers(app_module.app)

client = TestClient(app_module.app)


@pytest.fixture
def queue(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("ALTER SEQUENCE alert_number_seq RESTART WITH 1")
    gen.execute("ALTER SEQUENCE instruction_number_seq RESTART WITH 1")
    return gen


@pytest.fixture
def mailbox():
    collector = notify.Collector()
    notify.set_transport(collector)
    yield collector
    notify.set_transport(None)


def _issue(conn, **kw):
    engine.execute(conn, "raise_alert",
                   {"alert_class": "expiry_risk", "summary": "40 units expire in 62 days",
                    "recommendation": "Move 40 units to HOSP_B", "value_at_risk": 1600.0},
                   "alice")
    alert = conn.execute("SELECT * FROM sc_alert ORDER BY raised_at DESC LIMIT 1").fetchone()
    params = {"alert_number": alert["alert_number"], "owner": "pharm.manager",
              "owner_email": "manager@example.test",
              "body": "Move 40 units of ceftriaxone from HOSP_A to HOSP_B"}
    params.update(kw)
    engine.execute(conn, "issue_instruction", params, "alice")
    return conn.execute(
        "SELECT * FROM sc_instruction ORDER BY issued_at DESC LIMIT 1").fetchone()


def _link(instruction):
    token = signed_links.mint(signed_links.CLOSE_INSTRUCTION, str(instruction["id"]))
    return f"/supply-chain/close/{instruction['id']}?t={token}"


# --- the pack mounts itself without core naming it --------------------------

def test_the_pack_router_is_mounted_through_the_generic_mechanism():
    assert "/supply-chain" in {r.prefix for r in registered_routers()}

    # Mounting is asserted by ROUTING, not by inspecting app.routes: this
    # FastAPI version keeps included routers nested rather than flattened, so
    # walking that list tests the framework's internals instead of our wiring.
    # A non-404 is the only claim that matters — 401 and 403 both prove the
    # route resolved and then applied its own rules.
    assert client.get("/supply-chain/queue").status_code == 401
    assert client.get(
        "/supply-chain/close/8f14e45f-ea7d-4b25-9a1f-000000000009?t=x"
    ).status_code == 403


# --- the loop closes --------------------------------------------------------

def test_the_owner_can_open_the_form_and_close_the_instruction(queue, mailbox):
    instruction = _issue(queue)
    url = _link(instruction)

    form = client.get(url)
    assert form.status_code == 200
    assert instruction["instruction_number"] in form.text
    assert "Done as instructed" in form.text

    done = client.post(url, data={"outcome": "executed_as_instructed"})
    assert done.status_code == 200
    assert "Recorded" in done.text

    row = queue.execute("SELECT * FROM sc_instruction WHERE id=%s",
                        (instruction["id"],)).fetchone()
    assert row["state"] == "closed"
    assert row["outcome"] == "executed_as_instructed"
    assert row["closed_by"] == "pharm.manager"
    assert instruction_metrics(queue)["adherence"] == 1.0


def test_closing_through_the_link_is_audited_like_any_other_action(queue):
    """The link decides who may ask; the engine still decides what happens."""
    instruction = _issue(queue)
    client.post(_link(instruction), data={"outcome": "not_executed",
                                          "reason_code": "stock_not_found"})
    audited = queue.execute(
        "SELECT actor, action_api_name FROM audit_log "
        " WHERE action_api_name = 'close_instruction'").fetchall()
    assert audited and audited[0]["actor"] == "closure_link"


def test_a_variance_without_a_reason_is_returned_to_the_form_not_refused(queue):
    """An abandoned closure is worse than a re-prompt: the metric loses a data
    point either way, but a refusal loses the person too."""
    instruction = _issue(queue)
    r = client.post(_link(instruction), data={"outcome": "executed_with_variance"})
    assert r.status_code == 200
    assert "Please choose a reason" in r.text
    assert queue.execute("SELECT state FROM sc_instruction WHERE id=%s",
                         (instruction["id"],)).fetchone()["state"] == "issued"


def test_variance_note_is_captured_alongside_the_code(queue):
    instruction = _issue(queue)
    client.post(_link(instruction), data={"outcome": "executed_with_variance",
                                          "reason_code": "partial_quantity",
                                          "variance_note": "only 20 of 40 available"})
    row = queue.execute("SELECT * FROM sc_instruction WHERE id=%s",
                        (instruction["id"],)).fetchone()
    assert row["reason_code"] == "partial_quantity"
    assert row["variance_note"] == "only 20 of 40 available"


# --- the route is not an oracle ---------------------------------------------

def test_a_spent_link_is_refused(queue):
    instruction = _issue(queue)
    url = _link(instruction)
    client.post(url, data={"outcome": "executed_as_instructed"})

    assert client.get(url).status_code == 403
    replay = client.post(url, data={"outcome": "not_executed",
                                    "reason_code": "stock_not_found"})
    assert replay.status_code == 403
    # ...and the recorded outcome is still the first one.
    assert queue.execute("SELECT outcome FROM sc_instruction WHERE id=%s",
                         (instruction["id"],)).fetchone()["outcome"] == \
        "executed_as_instructed"


def test_an_expired_link_is_refused(queue):
    instruction = _issue(queue)
    queue.execute("UPDATE sc_instruction SET link_expires_at = now() - interval '1 hour' "
                  "WHERE id = %s", (instruction["id"],))
    assert client.get(_link(instruction)).status_code == 403


def test_a_tampered_token_is_refused(queue):
    instruction = _issue(queue)
    url = _link(instruction)
    tampered = url[:-1] + ("A" if url[-1] != "A" else "B")
    assert client.get(tampered).status_code == 403


def test_a_token_for_one_instruction_does_not_open_another(queue):
    first = _issue(queue)
    second = _issue(queue)
    token = signed_links.mint(signed_links.CLOSE_INSTRUCTION, str(first["id"]))
    assert client.get(
        f"/supply-chain/close/{second['id']}?t={token}").status_code == 403


def test_a_guessed_id_and_a_real_id_are_refused_identically(queue):
    """No oracle: the response for an instruction that exists but whose token is
    wrong must be indistinguishable from one that never existed."""
    instruction = _issue(queue)
    real = client.get(f"/supply-chain/close/{instruction['id']}?t=wrong")
    invented = client.get(
        "/supply-chain/close/8f14e45f-ea7d-4b25-9a1f-000000000009?t=wrong")
    assert real.status_code == invented.status_code == 403
    assert real.text == invented.text


def test_a_missing_token_is_refused(queue):
    instruction = _issue(queue)
    assert client.get(f"/supply-chain/close/{instruction['id']}").status_code == 403


# --- the e-mail that carries it ---------------------------------------------

def test_the_instruction_email_carries_a_working_one_tap_link(queue, mailbox):
    instruction = _issue(queue)
    assert notify.send(instruction_email(instruction, "https://pilot.example.test"))

    (message,) = mailbox.sent
    assert message.to == "manager@example.test"
    assert instruction["instruction_number"] in message.subject
    # The link in the mail must be the one that actually works.
    path = message.body.split("https://pilot.example.test")[1].split("\n")[0]
    assert client.get(path).status_code == 200


def test_a_mail_failure_does_not_lose_the_instruction(queue):
    """By the time we mail, the instruction is committed and on the queue. A
    mail outage must degrade to 'nobody was e-mailed', not to a lost action."""
    class Broken:
        def send(self, message):
            raise RuntimeError("smtp down")

    notify.set_transport(Broken())
    try:
        instruction = _issue(queue)
        assert notify.send(instruction_email(instruction, "https://x.test")) is False
        assert queue.execute("SELECT state FROM sc_instruction WHERE id=%s",
                             (instruction["id"],)).fetchone()["state"] == "issued"
        assert client.get(_link(instruction)).status_code == 200
    finally:
        notify.set_transport(None)


# --- the queue itself -------------------------------------------------------

def test_the_queue_lists_open_alerts_and_outstanding_instructions(queue, bearer):
    instruction = _issue(queue)
    body = client.get("/supply-chain/queue", headers=bearer("alice")).json()

    assert body["alerts"][0]["alert_number"] == "ALT-000001"
    assert body["alerts"][0]["recommendation"]          # never an alert without one
    assert body["outstanding_instructions"][0]["instruction_number"] == \
        instruction["instruction_number"]


def test_a_resolved_alert_leaves_the_queue(queue, bearer):
    instruction = _issue(queue)
    client.post(_link(instruction), data={"outcome": "executed_as_instructed"})
    body = client.get("/supply-chain/queue", headers=bearer("alice")).json()
    assert body["alerts"] == []
    assert body["outstanding_instructions"] == []


def test_the_queue_requires_authentication(queue):
    assert client.get("/supply-chain/queue").status_code == 401
