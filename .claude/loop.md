Tend to this project. In priority order:

1. **Verify health.** Run `scripts/verify.sh`. If it fails, diagnose from the
   output, apply the smallest fix that makes it pass, and re-run. Don't move on
   while it's red.
2. **Shepherd the current branch / PR.** If there's an open PR: check CI; if red,
   pull the failing log, fix minimally, push. Address any new review comments.
3. **Cleanup.** Obvious dead code, stray TODOs you just created, untracked debug
   files.

If everything is green and quiet, say so in ONE line and stop — don't invent
work. Anything visual (rendered UI, layout, colours) you CANNOT confirm
yourself: flag it for the human to eyeball instead of claiming it's correct.
