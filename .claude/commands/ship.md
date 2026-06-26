---
description: Verify, then commit and push the current work — gated so nothing ships unless verify.sh passes.
argument-hint: "[commit message — optional]"
allowed-tools: Bash(git *), Bash(bash scripts/verify.sh), Read
---

Ship the current work, but **only if it verifies**. Steps, in order:

1. Run `bash scripts/verify.sh`. **If it fails, STOP** — report the failures and
   do not commit. Shipping broken work is the one thing this command must never
   do.
2. If it passes: `git status` + `git diff` to see exactly what's changing.
   Summarize the change in one line.
3. If not on a feature branch, create one — don't commit straight to the default
   branch.
4. Commit with a clear message${1:+ (use: "$1")}. End the commit body with the
   project's required Co-Authored-By trailer if one is configured.
5. Push. If a PR doesn't exist yet, offer to open one (don't open it unasked).

Report the commit SHA and branch. State plainly that verify passed before ship.
