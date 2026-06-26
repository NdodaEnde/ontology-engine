---
description: Run the project's end-to-end self-verification and report what works and what's broken, in plain language.
allowed-tools: Bash(bash scripts/verify.sh), Bash(./scripts/verify.sh), Read
---

Run `bash scripts/verify.sh` and report the result the way a careful engineer
would hand off to a teammate:

1. **State what works**, concretely — "server booted on :8001", "GET /health →
   200 healthy", "pytest: 12 passed". Not "looks good".
2. **Surface what's broken or uncertain** — failures, warnings, anything the
   script flagged. Quote the relevant log lines.
3. If anything failed, **diagnose and fix it in this same turn**, then re-run
   verify.sh to confirm. Don't stop on red.
4. For anything **visual** the script can't judge (rendered layout, colours,
   marker placement): say so explicitly and ask the human to eyeball it.

End with the one-line verdict from the script (VERIFY OK / VERIFY FAILED).
