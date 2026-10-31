"""MLLP listener: HL7 v2 over TCP, the way hospital systems send it live.

A hospital's admission system and its laboratory do not drop files; they open
a TCP connection and send each message framed as <VT> message <FS><CR>, and
expect an acknowledgement back (an ACK with MSA-1 = AA accepted, AE error,
AR rejected) before they send the next. This listener receives each message,
runs it through the source's feeds exactly as a push does (ingest/push.py:
same mapping, links, rejects, provenance and run ledger), and acknowledges.

ACK CODES
  AA  the message was processed. Records the mapping refused (a result for a
      patient the engine does not know) are in the reject ledger for triage;
      sending the message again would not change that, so it is still AA,
      with the count in MSA-3.
  AE  processing failed (the database was down): the sender should retry.
  AR  the frame is not an HL7 message at all.

SECURITY. MLLP has no authentication of its own; it runs inside a hospital
network or over a VPN. OE_MLLP_ALLOW (comma-separated addresses) limits who may
connect, and the listener is a separate process from the HTTP API, bound to an
address the operator chooses.

    python -m ontology_engine.ingest.mllp --source clinix_his --port 2575
"""

import argparse
import asyncio
import contextlib
import datetime
import logging
import os
import uuid

from .hl7v2 import Delimiters, split_messages

log = logging.getLogger("ontology_engine.mllp")

START, END = b"\x0b", b"\x1c\x0d"
MAX_FRAME_BYTES = 10 * 1024 * 1024


def ack(message_text: str, code: str, note: str = "") -> str:
    """An ACK for one message, echoing its control id (MSH-10) in MSA-2."""
    msh = next((ln for ln in message_text.replace("\n", "\r").split("\r")
                if ln.startswith("MSH")), "MSH|^~\\&")
    d = Delimiters.from_msh(msh)
    fields = msh.split(d.field)

    def f(n):                                  # MSH-n sits at index n-1
        return fields[n - 1] if len(fields) >= n else ""

    trigger = f(9).split(d.component)[1] if d.component in f(9) else ""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    header = d.field.join([
        "MSH", f(2) or "^~\\&", "ONTOLOGY", "PROGNOLABS", f(3), f(4), now, "",
        f"ACK{d.component}{trigger}" if trigger else "ACK",
        uuid.uuid4().hex[:20], f(11) or "P", f(12) or "2.5"])
    clean = note.replace(d.field, " ").replace("\r", " ")[:200]
    return header + "\r" + d.field.join(["MSA", code, f(10), clean]) + "\r"


def processor(source_api_name, connect=None):
    """process(text) -> (ack code, note), running the source's feeds over one
    message. `connect` returns a context-managed connection (tests pass their
    own); in service it is the runtime pool."""
    from .push import push

    if connect is None:
        from ..runtime import db
        connect = db.connection

    def process(text):
        if not split_messages(text):
            return "AR", "not an HL7 message"
        try:
            with connect() as conn:
                runs = push(conn, source_api_name, text)
        except Exception as e:                      # noqa: BLE001 — the sender retries on AE
            log.exception("mllp: processing failed")
            return "AE", f"processing failed: {type(e).__name__}"
        rejected = sum(r["counts"]["rejected"] for r in runs.values())
        return "AA", (f"{rejected} record(s) held for review" if rejected else "")
    return process


def frames(buffer: bytearray):
    """Pop complete frames off the front of `buffer`; leave a partial one."""
    out = []
    while True:
        end = buffer.find(END)
        if end < 0:
            return out
        start = buffer.find(START)
        frame = bytes(buffer[start + 1 if 0 <= start < end else 0:end])
        del buffer[:end + len(END)]
        out.append(frame)


def make_handler(process, allow=None):
    allow = set(allow or [])

    async def handle(reader, writer):
        peer = (writer.get_extra_info("peername") or ("?",))[0]
        if allow and peer not in allow:
            log.warning("mllp: refused connection from %s", peer)
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
            return
        buffer = bytearray()
        loop = asyncio.get_running_loop()
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                if len(buffer) > MAX_FRAME_BYTES:
                    log.warning("mllp: frame from %s over %d bytes; closing", peer, MAX_FRAME_BYTES)
                    break
                for frame in frames(buffer):
                    text = frame.decode("utf-8", errors="replace")
                    code, note = await loop.run_in_executor(None, process, text)
                    writer.write(START + ack(text, code, note).encode() + END)
                    await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
    return handle


async def serve(source_api_name, host, port, allow=None, connect=None):
    server = await asyncio.start_server(
        make_handler(processor(source_api_name, connect), allow), host, port)
    log.info("mllp: listening on %s:%s for source %r", host, port, source_api_name)
    return server


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--source", required=True, help="the HL7 source these messages belong to")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=2575)
    args = p.parse_args()
    allow = [a.strip() for a in os.environ.get("OE_MLLP_ALLOW", "").split(",") if a.strip()]
    logging.basicConfig(level=os.environ.get("OE_LOG_LEVEL", "INFO"))

    # The same refusal the API makes at startup (runtime/app.py): never run
    # as a database superuser in production, and never with no allowlist.
    from .. import runtime_role
    from ..runtime import db, ops
    with db.connection() as conn:
        problems = runtime_role.problems(conn)
    if not allow:
        problems.append("OE_MLLP_ALLOW is empty: any host that reaches the port "
                        "could write into this hospital's records")
    ops.enforce(problems)

    async def run():
        server = await serve(args.source, args.host, args.port, allow)
        async with server:
            await server.serve_forever()
    asyncio.run(run())


if __name__ == "__main__":
    main()
