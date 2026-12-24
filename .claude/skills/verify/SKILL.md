---
name: verify
description: "Check a change to the ontology engine or a pack by running the gate and then the live server as different users. Use before calling any change to ontology_engine/, packs/ or db/ done. Not for docs alone."
---

`scripts/verify.sh` is the gate and `VERIFY.md` explains it. A green suite has missed bugs that one request to a live server caught, so do both halves.

1. Setup, first time only: `python3 -m venv .venv && ./.venv/bin/pip install -r requirements.txt`
2. Postgres: `supabase start`. Without it, use any local Postgres (`service postgresql start` in a cloud session), create an **empty** database for the gate, and set `DATABASE_URL` to it. The gate rebuilds that database.
3. Gate: `bash scripts/verify.sh`. About five minutes with a database. If it says tests were skipped because the database is down, the change is **not** verified. While working, run single test files with `.venv/bin/pytest`.
4. Live server:
   - `.venv/bin/python scripts/demo_seed.py` (builds its own `progno_demo` database)
   - Run the serve commands it prints, then open http://127.0.0.1:8077/console
   - Get a token: `POST /auth/token` with a JSON username and password; the token is at `data.access_token`
5. Try to break the change. Pick what applies:
   - Read `/objects/patient` as `clerk` (no name may come back) and as `dr.mbeki` (name present); with no token, expect 401
   - Propose and approve as the same person: must be refused
   - Send the same action twice, or two at once: exactly one takes effect
   - Reach the same data through `/audit`, `/proposals` and `/views`, not only `/objects`
   - Check that your diff adds no domain word to code in `ontology_engine/`
6. Console changes: look at a screenshot, and check it against `docs/DESIGN.md`.

Say what you ran and what it showed.
