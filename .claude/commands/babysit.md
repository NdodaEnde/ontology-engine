---
description: Shepherd the current branch's PR — check CI, fix failures, address review comments, keep it mergeable.
argument-hint: "[PR number — optional, defaults to current branch's PR]"
allowed-tools: Bash(git *), Bash(gh *), Bash(bash scripts/verify.sh), Read, Edit
---

Babysit the PR for the current branch${1:+ (PR #$1)}. Do one focused pass:

1. **CI.** `gh pr checks`. If anything is red, pull the failing job's log
   (`gh run view --log-failed`), diagnose, apply the **smallest** fix, run
   `scripts/verify.sh` locally to confirm, then push.
2. **Review comments.** Address each unresolved comment with a concrete change
   or a short reply explaining why not. Resolve threads you've handled.
3. **Mergeability.** If the branch is behind and the project rebases, rebase;
   resolve conflicts minimally.
4. **Report.** One short status line: green/red, what you changed, what (if
   anything) still needs a human.

Never force-push shared branches without saying so. Don't merge unless asked.
