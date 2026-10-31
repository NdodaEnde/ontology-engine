"""Step 3: a hospital's admissions feed and an outside lab's results arrive
with no re-typing — over one HL7 link, through the live MLLP listener."""

import asyncio
import contextlib
import socket
import threading

import psycopg
import pytest
from psycopg.rows import dict_row

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import mllp
from ontology_engine.ingest.push import push
from packs.healthcare import lab_hl7, pack

from .conftest import DB_URL
from .test_healthcare_adt import ADMIT

ORU = "\r".join([
    "MSH|^~\\&|LIS|AMPATH|ONTOLOGY|PROGNOLABS|20261031083000||ORU^R01|L1|P|2.5",
    "PID|1||F001^^^CLINIX^MR||DLAMINI^JANE^M||19750314|F",
    "PV1|1|O|||||||||||||||||V-NOT-A-VISIT",
    "OBR|1|P100|ORD-1|4548-4^HbA1c^LN|||20261031080000",
    "OBX|1|NM|4548-4^HbA1c^LN||8.1|%|4.0-6.0|H|||F|||20261031080000",
    "OBR|2|P101|ORD-2|1988-5^CRP^LN|||20261031080000",
    "OBX|1|ST|1988-5^CRP^LN||<5|mg/L|0-5|N|||F|||20261031080000",
    "OBX|2|NM|6690-2^WBC^LN||11.2|10*9/L|4.0-11.0|H|||F|||20261031080000",
]) + "\r"

CORRECTED = ORU.replace("|8.1|%|", "|7.9|%|").replace("|H|||F|||20261031080000\rOBR|2",
                                                          "|H|||C|||20261031080000\rOBR|2")


@pytest.fixture
def hospital(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    pack.install_adt_source(gen, "his", {})
    lab_hl7.install_lab_feed(gen, "his")
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _results(conn):
    return {(r["order_number"], r["code"]): r for r in conn.execute(
        "SELECT o.*, p.file_number FROM observation o JOIN patient p ON p.id = o.patient_id"
    ).fetchall()}


# ── lab results ──────────────────────────────────────────────────────────────
def test_each_result_lands_with_its_own_order_and_patient(hospital):
    runs = push(hospital, "his", ORU)
    assert runs["lab_results"]["counts"] == {"read": 3, "inserted": 3, "updated": 0,
                                             "matched": 0, "unchanged": 0, "rejected": 0}
    res = _results(hospital)
    assert set(res) == {("ORD-1", "4548-4"), ("ORD-2", "1988-5"), ("ORD-2", "6690-2")}
    hba1c = res[("ORD-1", "4548-4")]
    assert (float(hba1c["value_numeric"]), hba1c["interpretation"]) == (8.1, "H")
    assert (hba1c["code_system"], hba1c["category"], hba1c["performer"]) == ("LN", "laboratory", "AMPATH")
    crp = res[("ORD-2", "1988-5")]
    assert crp["value_text"] == "<5" and crp["value_numeric"] is None     # text, not a reject
    assert all(r["file_number"] == "F001" for r in res.values())


def test_a_corrected_result_updates_the_one_it_corrects(hospital):
    push(hospital, "his", ORU)
    runs = push(hospital, "his", CORRECTED)
    assert runs["lab_results"]["counts"]["updated"] == 1
    hba1c = _results(hospital)[("ORD-1", "4548-4")]
    assert (float(hba1c["value_numeric"]), hba1c["status"]) == (7.9, "C")
    assert hospital.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == 3


def test_a_lab_message_does_not_become_a_hospital_visit(hospital):
    push(hospital, "his", ORU)
    assert hospital.execute("SELECT count(*) AS n FROM encounter").fetchone()["n"] == 0


def test_admissions_and_labs_share_one_link(hospital):
    cfg = hospital.execute("SELECT config FROM source_system WHERE api_name='his'").fetchone()["config"]
    assert cfg["feed_order"] == ["patients", "encounters", "lab_results"]
    push(hospital, "his", ADMIT)
    push(hospital, "his", ORU)
    enc = hospital.execute("SELECT patient_id FROM encounter").fetchone()["patient_id"]
    obs = {r["patient_id"] for r in hospital.execute("SELECT patient_id FROM observation").fetchall()}
    assert obs == {enc}                        # the admitted patient's results, one patient


def test_installing_labs_first_then_adt_keeps_both(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    lab_hl7.install_lab_feed(gen, "labs_first")
    pack.install_adt_source(gen, "labs_first", {})
    cfg = gen.execute("SELECT config FROM source_system WHERE api_name='labs_first'").fetchone()["config"]
    assert cfg["feed_order"] == ["patients", "lab_results", "encounters"]
    assert set(cfg["feeds"]) == {"lab_results", "encounters"}
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


# ── the live link ────────────────────────────────────────────────────────────
@contextlib.contextmanager
def _test_connection():
    with psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row) as c:
        yield c


@contextlib.contextmanager
def _listener(source="his", allow=None):
    loop = asyncio.new_event_loop()
    server = loop.run_until_complete(
        mllp.serve(source, "127.0.0.1", 0, allow=allow, connect=_test_connection))
    port = server.sockets[0].getsockname()[1]
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        async def shutdown():
            server.close()
            await server.wait_closed()
        asyncio.run_coroutine_threadsafe(shutdown(), loop).result(5)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()


def _send(port, *messages):
    acks = []
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        for m in messages:
            s.sendall(mllp.START + m.encode() + mllp.END)
            data = b""
            while not data.endswith(mllp.END):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
            acks.append(data.strip(b"\x0b\x1c\r").decode())
    return acks


def _msa(ack_text):
    return next(ln for ln in ack_text.split("\r") if ln.startswith("MSA")).split("|")


def test_messages_over_mllp_are_acknowledged_and_land(hospital):
    with _listener() as port:
        admit_ack, oru_ack, junk_ack = _send(port, ADMIT, ORU, "this is not HL7")
    assert _msa(admit_ack)[1:3] == ["AA", "M1"]          # echoes MSH-10
    assert _msa(oru_ack)[1:3] == ["AA", "L1"]
    assert _msa(junk_ack)[1] == "AR"
    assert hospital.execute("SELECT count(*) AS n FROM encounter").fetchone()["n"] == 1
    assert hospital.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == 3


def test_a_result_for_an_unknown_patient_is_accepted_and_held(hospital):
    orphan = ORU.replace("PID|1||F001^^^CLINIX^MR||DLAMINI^JANE^M||19750314|F",
                         "PID|1||^^^CLINIX^MR")          # no file number: cannot be linked
    with _listener() as port:
        (ack_text,) = _send(port, orphan)
    msa = _msa(ack_text)
    assert msa[1] == "AA" and "held for review" in msa[3]
    assert hospital.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == 0


def test_a_processing_failure_asks_the_sender_to_retry(hospital):
    with _listener(source="no_such_source") as port:
        (ack_text,) = _send(port, ORU)
    assert _msa(ack_text)[1] == "AE"


def test_only_allowed_addresses_may_connect(hospital):
    with _listener(allow=["10.9.9.9"]) as port:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            try:
                s.sendall(mllp.START + ORU.encode() + mllp.END)
                reply = s.recv(1024)
            except ConnectionResetError:
                reply = b""
            assert reply == b""                           # dropped, no ACK
    assert hospital.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == 0


def test_frames_split_across_reads_and_joined_in_one(hospital):
    buf = bytearray(mllp.START + b"MSH|a" + mllp.END + mllp.START + b"MSH|b")
    assert mllp.frames(buf) == [b"MSH|a"]
    buf.extend(mllp.END)
    assert mllp.frames(buf) == [b"MSH|b"] and buf == bytearray()
