# The hospital demo — practice script

Twelve minutes, six beats, one laptop, no internet needed. The stage is six
patients admitted through a real HL7 feed, one of whom deteriorated and moved
to ICU. Everything shown is enforced by the engine — nothing is mocked.

## Before every practice run (and before the real thing)

```bash
# 1. Postgres up (needs Docker Desktop running)
supabase start

# 2. Build the stage as DAY 1 of the feed: admissions only — V1003 is in
#    Ward 3, nobody discharged. (The demo lives in its OWN database,
#    progno_demo, so tests and the verify gate can never wipe it.)
./.venv/bin/python scripts/demo_seed.py --day1

# 3. Serve — note the DATABASE_URL points at the demo database
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/progno_demo
export OE_JWT_SECRET=demo-secret OE_PACKS=packs.healthcare.functions
./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077
```

Open **http://127.0.0.1:8077/console**. Browser zoom 125%. Do-not-disturb on.
Users (password `demo-password` for all):

| user | is | in the demo |
|---|---|---|
| `clerk` | no roles | the analyst — operations, no identities |
| `dr.mbeki` | clinician | proposes prescriptions |
| `dr.pillay` | pharmacist | approves them |

**Before anyone arrives, run this in a second terminal** — it pauses and
waits, so beat 2's live moment is a single press of Enter:

```bash
./.venv/bin/python scripts/demo_seed.py --day2
# "Ready. Press Enter when the room is watching, to deliver tonight's feed ▶"
```

**Reset between runs:** re-run step 2 (`--day1`), then restart the server
(step 3) so its connections see the fresh tables. Twenty seconds, clean stage.

---

## What this demo is proving — the bridge to the bed decision

The demo does not compute occupancy, deliberately: the occupancy model is the
pilot, built on Clinix's real history, not on six synthetic patients. What the
demo proves is the four things that model stands on:

1. **The raw material arrives** — admissions, transfers, discharges, per ward,
   timestamped, straight off the feed *(beats 1–2)*
2. **It stays correct** — every record validated, re-runs converge, nothing
   duplicates *(encore A)*
3. **It is safe** — the analyst who computes occupancy never sees a name
   *(beats 1 and 3)*
4. **It is governed** — changes are approved and audited *(beats 4–5)*
5. **The occupancy arithmetic itself is built and verified** — census
   reconstruction, ward-stay segmentation, LOS and arrival distributions, peak
   analysis and a backtest harness, all proven against planted scenarios
   (`packs/healthcare/occupancy.py`, 21 tests). What the pilot adds is *your
   data*, not new machinery.

**Never quote the synthetic backtest numbers to a client.** They describe our
test generator and nothing else. If asked "how accurate is it?", the answer is:
*"We'll tell you exactly — measured on your own held-out history in week six,
before you rely on it. A projection that doesn't arrive with its own error
number isn't finished."*

The sentence that ties it together in the room: *"Everything the bed model
needs is what you just watched flow in — when they arrived, which ward, how
long, elective or emergency. The pilot points exactly this at two to three
years of your history and turns it into per-ward occupancy, arrival patterns,
and length-of-stay distributions — including the peaks your averages hide —
and then projects the ward you're deciding about."*

---

## The script

### Beat 1 — "This is your hospital, an hour after connecting" *(2 min)*

**Do:** sign in as `clerk`. Objects tab → type `encounter`.

**Say:** *"This came straight off an HL7 feed — the same messages your patient
admin system already sends. Six admissions across three wards: who's in, when
they arrived, elective or emergency, which ward, which bed. This is the data
your bed model needs — and notice what's NOT here."*

**Do:** switch type to `patient`.

**Say:** *"This user is an analyst. File number and sex — that's all. Names,
ID numbers, dates of birth: masked. Not hidden by the screen — withheld by the
database itself. Your analyst can compute occupancy for the whole hospital
without ever being able to see whose admissions they are. That's the POPIA
conversation, mostly over before it starts."*

### Beat 2 — the transfer *(2 min)*

**Do:** back to `encounter`. In the **filter** box type `encounter_number`, in
the **=** box type `V1003`, click **Load** — one row remains. Click its blue
**id** link; in the **Links** panel click **ward_encounters → ward**:
**Surgical Ward 3**.

**Say:** *"V1003 — admitted the evening of the 5th, an emergency, into
Surgical Ward 3. Now — it's the next morning, and the overnight feed
arrives."*

**Do:** switch to the waiting terminal and **press Enter**. Back in the
console: click **Load** again, click the **id**, click the ward link —
**Intensive Care**.

**Say:** *"Same patient, same query — Intensive Care. The transfer was one
message in last night's feed; nobody typed anything. Clear the filter and load
again — two patients discharged overnight as well. This screen is live truth,
not last month's report."*

**Then the pilot line** *(no longer a promise — the engine exists)*: *"For
the bed question we go one step further — the occupancy engine keeps every ward
movement, so a stay that crosses wards is counted in each ward it touched.
That's built and verified: we plant scenarios with known answers — including a
surge week the monthly average completely hides — and prove the engine finds
them. Spreadsheets built on admission and discharge dates give the whole stay
to the first ward. That's one of the ways averages drift from reality."*

*(If someone asks "where do I see the Ward 3 history?": "The console shows
current state; the ward-by-ward journey is reconstructed by the occupancy
engine from the transfer events in your extract — built and tested, and
exactly why we ask for transfers in the data spec.")*

### Beat 3 — same screen, different clearance *(1.5 min)*

**Do:** sign out. Sign in as `dr.pillay`. Objects → `patient`.

**Say:** *"Same screen, same query — but this is a clinician with PII
clearance, so now there are names and ID numbers. Nobody chose this in the app.
Clearance is a role granted to the person, resolved by the database on every
single request. Revoke it, and it's gone on their very next click — not when
their session expires."*

### Beat 4 — the approval gate *(3 min)*

**Do:** still `dr.pillay` → Proposals tab. Two pending prescriptions.

**Say:** *"Prescribing here is a governed decision. Dr Mbeki proposed these —
nothing has been written yet. A proposal is a request, not a change."*

**Do:** sign out, sign in as `clerk`, Proposals, click **approve**. → red error.

**Say:** *"The clerk can't approve — no pharmacist role."*

**Do:** sign in as `dr.mbeki`, approve the same one. → red error.

**Say:** *"And the doctor who proposed it can't approve it either — separation
of duties, enforced in the engine, not in the screen. No one marks their own
homework."*

**Do:** sign in as `dr.pillay`, approve it. → green: executed.

**Say:** *"The pharmacist approves — and in that one transaction the drug was
resolved to its NAPPI code, the diagnosis validated, the prescription written,
and the audit record committed. All of it together, or none of it."*

### Beat 5 — the audit trail *(2 min)*

**Do:** Audit tab (still `dr.pillay`).

**Say:** *"Who did what, when, what it was before, what it was after — and it
cannot be edited afterwards, not even by us; the database refuses. Filter by
one patient and you have 'everything that ever touched this record' — which is
exactly what a POPIA subject-access request asks for."*

**Do:** sign back in as `clerk`, Audit tab, point at `[redacted]` in the row.

**Say:** *"And even the audit trail respects clearance — the clerk sees THAT a
prescription changed, but the clinical detail is redacted. Same record, same
trail, different clearance."*

### Beat 6 — close *(1 min)*

**Say:** *"So that's the platform: your data, read-only, connected into one
model; access decided by the database; every change approved and audited. For
the pilot we point exactly this at your admissions history and answer the bed
question — eight weeks from the day the extract arrives."*

Stop. Ask: **"What would you want to see it do that I haven't shown you?"**

---

## Encores — only if a technical person leans in

**A. Idempotency** *(terminal)* — re-run the feed; nothing duplicates:

```bash
./.venv/bin/python scripts/demo_seed.py --sync-again
```

*"Run the night's feed twice, crash halfway, run it again — the model
converges. Counts say 'unchanged', not 'duplicated'."*

**B. Live revocation** *(the CIO killer)* — while signed in as `dr.pillay`
with names on screen:

```bash
psql "$DATABASE_URL" -c "DELETE FROM user_role WHERE username='dr.pillay' AND role='pii_cleared'"
```

Refresh the patient list — the names are gone, **same session, no re-login**.
Restore afterwards:

```bash
psql "$DATABASE_URL" -c "INSERT INTO user_role VALUES ('dr.pillay','pii_cleared')"
```

**C. The register** — browse to `/privacy/register` (signed in): *"the data
inventory your Information Officer asks for — generated from the same flags
that do the masking, so it can't drift from what's enforced."*

**D. The occupancy engine's proof** *(terminal — for the analyst who asks
"how do I know your model is right?")*:

```bash
./.venv/bin/pytest tests/test_occupancy.py -q
```

Twenty-one tests, two seconds, no database — and the test names ARE the
narration; read them off the screen: *"a stay crossing three wards is counted
in all three… an unclosed encounter does not occupy a bed forever… the surge
week is visible in the peak and hidden in the mean… the backtest cannot see
past its own split."* Then the line: *"Every scenario has a planted right
answer, and the engine must find it. When it runs on your history, you're not
trusting our arithmetic — it's already proven. What you're getting is your
parameters."* **Show the test names, never the sample numbers.**

---

## If something breaks mid-demo

| Symptom | Fix |
|---|---|
| Console shows "session has ended" | Sign in again — a reseed mid-run recreates users, so reset between runs, not during |
| Red error you didn't script | Read it aloud — every error here is a governance rule firing; narrate it as a feature, because it is |
| Server dead / connection refused | Re-run step 3 (uvicorn). Check the terminal you started it in |
| Postgres down | `open -a Docker`, wait, `supabase start`, reseed |
| V1003 already in ICU before you press Enter, or counts like `updated 6, unchanged 3` | The stage was already at day 2 — `--day2` now refuses in this case. Run step 2 (`--day1`), restart the server, relaunch `--day2` |
| "invalid username or password" | The stage isn't seeded — run step 2. (Historic cause — the test suite sharing the database — is fixed: the demo now has its own) |
| Total confusion | Two minutes: kill uvicorn, re-run steps 2–3. Say "let me reset the sandbox" — nobody minds |

## The three sentences to know cold

1. *"Masked means withheld by the database — a bug in our app can't leak what
   it never receives."*
2. *"No one marks their own homework — the proposer can never be the
   approver."*
3. *"The audit row commits in the same transaction as the change — there is no
   state where something happened and wasn't recorded."*
