"""The pack's HTTP surface: the alert queue, and the closure link.

The closure route is the only unauthenticated action path in the system, and it
exists for a measured reason. Executors are pharmacists and stock controllers;
instruction adherence is contractually load-bearing; and every step between the
e-mail and the closure form costs closures. A login would make adherence read
artificially low, and Tier 2's first condition would then fail for a UX reason
while presenting as a client-behaviour failure — the one misattribution the
measurement design cannot absorb.

The authority therefore rides in the link (HMAC-signed, purpose-scoped), and the
route is narrowed everywhere else: one instruction, one use, time-bounded, and
every failure answered identically so the endpoint is not an oracle.
"""

import html

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from ontology_engine import engine, notify, signed_links
from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.runtime import db
from ontology_engine.runtime import repository as repo
from ontology_engine.runtime.pack_api import current_claims, register_router

from .pack import NOT_EXECUTED_REASONS, VARIANCE_REASONS

router = APIRouter(prefix="/supply-chain", tags=["supply-chain"])
register_router(router)

# One response for every rejection. A form that says "expired" for a real
# instruction and "not found" for an invented one confirms which ids exist.
_REFUSED = HTMLResponse(
    "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
    "<body style='font-family:system-ui;margin:2rem;max-width:32rem'>"
    "<h2>This link is no longer usable</h2>"
    "<p>It may already have been used, or it may have expired. "
    "Your pharmacy lead can issue a new one.</p></body>",
    status_code=403,
)


def _load_open_instruction(conn, instruction_id: str, token: str):
    """Return the instruction iff the link is valid, unspent and unexpired.

    Every check that fails returns None, and the caller renders one response for
    all of them. The order below is cheapest-first, but the answer is identical
    either way — deliberately, so timing and content leak nothing.
    """
    if not signed_links.verify(token, signed_links.CLOSE_INSTRUCTION, instruction_id):
        return None
    row = conn.execute(
        "SELECT id, instruction_number, owner, body, state, link_used_at, "
        "       link_expires_at, link_expires_at < now() AS expired "
        "  FROM sc_instruction WHERE id::text = %s", (instruction_id,)).fetchone()
    if row is None or row["state"] != "issued" or row["link_used_at"] is not None:
        return None
    if row["expired"]:
        return None
    return row


def _form(instruction, instruction_id: str, token: str, error: str = "",
          note: str = "") -> HTMLResponse:
    """Deliberately plain and mobile-first: this is completed on a phone in a
    dispensary, one-handed, between other work."""
    def group(label, values):
        # Grouped, not merged. A flat list of both vocabularies means roughly
        # half the visible options are invalid for whichever button was pressed,
        # the closure is rejected, and re-picking from the same flat list loops
        # forever — a dead end for the one person whose cooperation the whole
        # measurement depends on.
        opts = "".join(f"<option value='{v}'>{v.replace('_', ' ')}</option>"
                       for v in values)
        return f"<optgroup label='{label}'>{opts}</optgroup>"

    return HTMLResponse(f"""<!doctype html>
<meta name=viewport content='width=device-width,initial-scale=1'>
<title>Close {html.escape(instruction['instruction_number'])}</title>
<body style="font-family:system-ui;margin:0;padding:1.25rem;max-width:34rem;line-height:1.5">
<h2 style="margin:0 0 .25rem">Instruction {html.escape(instruction['instruction_number'])}</h2>
<p style="margin:.25rem 0 1rem;color:#555">{html.escape(instruction['body'])}</p>
{f"<p style='color:#b00;font-weight:600'>{html.escape(error)}</p>" if error else ""}
<form method="post" action="?t={html.escape(token)}">
  <p style="margin:.75rem 0 .25rem;font-weight:600">What happened?</p>
  <button name="outcome" value="executed_as_instructed"
          style="display:block;width:100%;padding:1rem;margin:.4rem 0;font-size:1rem">
    Done as instructed</button>
  <button name="outcome" value="executed_with_variance"
          style="display:block;width:100%;padding:1rem;margin:.4rem 0;font-size:1rem">
    Done, but differently</button>
  <button name="outcome" value="not_executed"
          style="display:block;width:100%;padding:1rem;margin:.4rem 0;font-size:1rem">
    Not done</button>
  <p style="margin:1rem 0 .25rem">If it was done differently, or not done — why?</p>
  <select name="reason_code" style="width:100%;padding:.6rem;font-size:1rem">
    <option value="">(choose a reason)</option>
    {group("Done, but differently", VARIANCE_REASONS)}
    {group("Not done", NOT_EXECUTED_REASONS)}
  </select>
  <p style="margin:1rem 0 .25rem">
    What was different? <span style="color:#666">— required if it was done differently</span>
  </p>
  <textarea name="variance_note" rows="3" style="width:100%;padding:.6rem;font-size:1rem"
            >{html.escape(note)}</textarea>
</form>
</body>""")


@router.get("/close/{instruction_id}", include_in_schema=False)
def closure_form(instruction_id: str, t: str = ""):
    with db.connection() as conn:
        instruction = _load_open_instruction(conn, instruction_id, t)
        if instruction is None:
            return _REFUSED
        return _form(instruction, instruction_id, t)


@router.post("/close/{instruction_id}", include_in_schema=False)
def close(instruction_id: str, t: str = "", outcome: str = Form(...),
          reason_code: str = Form(""), variance_note: str = Form("")):
    """Record the closure through the ordinary action gate.

    Nothing bypasses the engine here: the same locking, re-validation, and
    same-transaction audit as any other action. The link decides WHO may ask;
    the action decides what happens — and a re-posted form loses on the state
    guard rather than producing a second closure.
    """
    with db.connection() as conn:
        instruction = _load_open_instruction(conn, instruction_id, t)
        if instruction is None:
            return _REFUSED

        params = {"instruction_number": instruction["instruction_number"],
                  "outcome": outcome,
                  "closed_by": instruction["owner"]}
        if reason_code:
            params["reason_code"] = reason_code
        if variance_note.strip():
            params["variance_note"] = variance_note.strip()

        try:
            engine.execute(conn, "close_instruction", params, "closure_link")
        except ValidationError:
            # The ordinary case, not an attack: send them back with the specific
            # thing that was wrong. A vague message on a form someone is filling
            # in one-handed produces an abandoned closure, and an abandoned
            # closure costs the measurement more than a wrong one.
            if outcome == "executed_with_variance" and reason_code not in VARIANCE_REASONS:
                message = ("Please choose a reason from \u201cDone, but "
                           "differently\u201d.")
            elif outcome == "not_executed" and reason_code not in NOT_EXECUTED_REASONS:
                message = "Please choose a reason from \u201cNot done\u201d."
            elif outcome == "executed_with_variance":
                message = "Please say briefly what was different."
            else:
                message = "Please choose a reason \u2014 we record why, not just what."
            return _form(instruction, instruction_id, t, error=message,
                         note=variance_note)
        except RevalidationError:
            return _REFUSED

    return HTMLResponse(
        "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<body style='font-family:system-ui;margin:2rem;max-width:32rem'>"
        "<h2>Recorded — thank you</h2><p>Nothing further is needed.</p></body>")


@router.get("/queue")
def queue(claims=Depends(current_claims), limit: int = 100):
    """The operating picture: open alerts, each with its outstanding instructions.

    An alert queue rather than a dashboard, deliberately — the primary interface
    is a list of things needing a decision, not a chart of things that happened.
    """
    with db.connection() as conn, conn.transaction():
        # Read AS the caller's role, exactly as every core read does. Nothing in
        # this projection is personal today, but a raw pooled connection sits
        # outside the column grants that enforce POPIA masking — so the first
        # person to add owner_email to the select would leak it silently. Under
        # SET LOCAL ROLE that mistake fails loudly instead.
        cur = conn.cursor()
        repo._require_role(claims.db_role)
        repo._set_role(cur, claims.db_role)

        # Severity is text, so ORDER BY severity DESC sorts medium, low, high —
        # putting high-severity alerts LAST, where a LIMIT can drop them. Rank
        # explicitly rather than relying on an alphabet that disagrees with us.
        cur.execute(
            "SELECT alert_number, alert_class, severity, state, summary, "
            "       recommendation, value_at_risk, raised_at "
            "  FROM sc_alert WHERE state <> 'resolved' "
            " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 "
            "                        WHEN 'low' THEN 2 ELSE 3 END, raised_at ASC "
            " LIMIT %s", (limit,))
        alerts = cur.fetchall()
        cur.execute(
            "SELECT i.instruction_number, i.owner, i.sla_due_at, a.alert_number, "
            "       i.sla_due_at < now() AS overdue "
            "  FROM sc_instruction i JOIN sc_alert a ON a.id = i.alert_id "
            " WHERE i.state = 'issued' ORDER BY i.sla_due_at ASC LIMIT %s", (limit,))
        outstanding = cur.fetchall()
    return {"alerts": [dict(a) for a in alerts],
            "outstanding_instructions": [dict(i) for i in outstanding]}


def instruction_email(instruction_row, base_url: str) -> notify.Message:
    """Compose the mail that carries an instruction. Sent by the caller AFTER
    the issuing transaction commits — never inside it."""
    token = signed_links.mint(signed_links.CLOSE_INSTRUCTION,
                              str(instruction_row["id"]))
    link = f"{base_url.rstrip('/')}/supply-chain/close/{instruction_row['id']}?t={token}"
    return notify.Message(
        to=instruction_row["owner_email"],
        subject=f"[{instruction_row['instruction_number']}] Action needed",
        body=(f"{instruction_row['body']}\n\n"
              f"When you have dealt with it, tell us what happened — one tap:\n{link}\n\n"
              "If you could not do it, say so on the same link. "
              "Recording 'not done' with the reason is as useful to us as 'done'.\n"),
    )
