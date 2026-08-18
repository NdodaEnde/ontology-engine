"""Signed single-use links — an unauthenticated action path that is still safe.

The pilot's executors are pharmacists and stock controllers, not software users.
Instruction adherence is contractually load-bearing, and adherence measures
willingness to CLOSE an instruction at least as much as willingness to act on
one. Every step between the e-mail and the closure form costs closures, and a
login is the most expensive step there is: closures stop happening, adherence
reads artificially low, and the outcome commitment fails for a UX reason while
presenting as a client-behaviour failure. That is the one misattribution the
measurement design cannot absorb.

So the link carries the authority, and the authority is bounded four ways:

  UNGUESSABLE   HMAC-SHA256 over (purpose, subject) with the deployment secret.
                Nothing in the database lets you derive it; a leaked instruction
                id is useless without the secret.
  SCOPED        `purpose` is inside the MAC, so a token minted to close an
                instruction cannot be replayed against any other kind of link.
  SINGLE-USE    enforced by the caller against stored state, not by the token —
                a stateless token cannot know it has been spent.
  EXPIRING      likewise stored, checked by the caller.

Deliberately domain-free: this module knows purposes and subjects are strings.
That an instruction is being closed is the pack's business.
"""

import base64
import hmac
from hashlib import sha256

from .auth import SECRET


def _mac(purpose: str, subject: str) -> bytes:
    # Length-prefixed rather than concatenated: without it, ("close", "ab") and
    # ("closea", "b") produce the same MAC, and a purpose could be smuggled
    # across a scope boundary by choosing an id.
    message = f"{len(purpose)}:{purpose}|{len(subject)}:{subject}".encode()
    return hmac.new(SECRET.encode(), message, sha256).digest()


def mint(purpose: str, subject: str) -> str:
    """A URL-safe token authorising `purpose` on `subject`, and nothing else.

    Deterministic on purpose: re-issuing the e-mail for an instruction produces
    the same link, so a resend does not silently invalidate the copy already in
    someone's inbox. Single-use is enforced against stored state, where it can
    actually be observed.
    """
    return base64.urlsafe_b64encode(_mac(purpose, subject)).decode().rstrip("=")


def verify(token: str, purpose: str, subject: str) -> bool:
    """Constant-time check. Returns a bool rather than raising, because the
    caller must answer every failure identically — a distinguishable error tells
    an attacker which half they got right."""
    if not token:
        return False
    return hmac.compare_digest(token, mint(purpose, subject))


CLOSE_INSTRUCTION = "close_instruction"
PASSWORD_RESET = "password_reset"
