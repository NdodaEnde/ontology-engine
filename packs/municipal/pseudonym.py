"""Pseudonymous citizen references.

A keyed HMAC of (channel, address): the same resident on the same channel always
maps to the same `citizen_ref`, so repeat reports and verification work, but the
ref cannot be reversed to a phone number without the key. The key is its own
secret (OE_PSEUDONYM_KEY), separate from the session-signing secret, so rotating
one never silently re-identifies or orphans the other.
"""

import hashlib
import hmac
import os

from ontology_engine.auth import SECRET

_KEY = os.environ.get("OE_PSEUDONYM_KEY") or SECRET


def normalise_address(channel: str, address: str) -> str:
    """WhatsApp ids and phone numbers arrive as '+27 82 …', '082…', '2782…'.
    Normalise South African numbers to E.164 digits so one person is one ref."""
    a = address.strip()
    if channel in ("whatsapp", "sms", "ussd", "voice"):
        digits = "".join(ch for ch in a if ch.isdigit())
        if digits.startswith("0") and len(digits) == 10:
            digits = "27" + digits[1:]
        return digits
    return a.lower()


def citizen_ref_for(channel: str, address: str) -> str:
    # Phone-based channels share one identity: the resident who WhatsApps and
    # later SMSes is one person.
    family = "phone" if channel in ("whatsapp", "sms", "ussd", "voice") else channel
    msg = f"{family}|{normalise_address(channel, address)}".encode()
    return "R-" + hmac.new(_KEY.encode(), msg, hashlib.sha256).hexdigest()[:20]
