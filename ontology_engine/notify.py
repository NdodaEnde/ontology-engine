"""Outbound notification — the channel an instruction reaches a human on.

Three properties, each chosen because getting it wrong costs closures, and
closures are what the pilot measures:

  INJECTABLE   the transport is swappable, so tests exercise the real code path
               offline and no suite depends on a mail server being up. Same
               pattern as the LLM bridge's injectable client.
  AFTER COMMIT sending is never done inside an execution transaction. A mail
               server's latency has no business being held under a row lock, and
               the engine forbids external I/O there anyway.
  NON-FATAL    a send failure must not lose the instruction. The instruction is
               already committed and visible in the queue; the mail is a
               delivery convenience, and losing it is a re-send, not a rollback.

SMTP only. WhatsApp was deliberately moved out of the pilot's committed
deliverables — it needs Meta business verification and a BSP relationship, which
is external lead time on our critical path, not a coding task.
"""

import os
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    body: str


class SMTPTransport:
    """The real thing. Configured entirely from the environment."""

    def __init__(self):
        self.host = os.environ.get("OE_SMTP_HOST")
        self.port = int(os.environ.get("OE_SMTP_PORT", "587"))
        self.user = os.environ.get("OE_SMTP_USER")
        self.password = os.environ.get("OE_SMTP_PASSWORD")
        self.sender = os.environ.get("OE_MAIL_FROM", "no-reply@prognolabs.co.za")

    @property
    def configured(self) -> bool:
        return bool(self.host)

    def send(self, message: Message) -> bool:
        if not self.configured:
            return False
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg.set_content(message.body)
        with smtplib.SMTP(self.host, self.port, timeout=10) as smtp:
            smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password or "")
            smtp.send_message(msg)
        return True


class Collector:
    """A transport that keeps messages in memory. For tests and dry runs — the
    delivery path is exercised for real, only the wire is replaced."""

    def __init__(self):
        self.sent: list = []

    def send(self, message: Message) -> bool:
        self.sent.append(message)
        return True


_transport = None


def set_transport(transport) -> None:
    global _transport
    _transport = transport


def get_transport():
    global _transport
    if _transport is None:
        _transport = SMTPTransport()
    return _transport


def send(message: Message) -> bool:
    """Best-effort. Returns whether it went out; never raises at the caller.

    Swallowing the exception is deliberate and narrow: by the time this is
    called the instruction is committed and on the queue, so a mail outage must
    degrade to "nobody was e-mailed" — recoverable by re-sending — rather than
    taking down the action that issued it.
    """
    try:
        return bool(get_transport().send(message))
    except Exception:                                  # noqa: BLE001 — see docstring
        from .runtime import ops
        ops.emit("error", "instruction e-mail failed", to=message.to,
                 subject=message.subject)
        return False
