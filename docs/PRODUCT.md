# Product principles

A horizontal engine that makes an organisation's data **governed**: every read is scoped by the database, every write passes an approval gate, and everything that happened is recorded in the transaction that made it happen.

Detail: [README](../README.md), [architecture](../ARCHITECTURE.md), [roadmap](design/platform-roadmap-v1.md).

## Rules that decide arguments

1. **Core is mechanism; packs are declaration.** If `ontology_engine/` has to learn a domain word, the design is wrong.
2. **Build it in a pack first.** Move it to core only after seeing the need twice.
3. **Declare it, do not build a product for it.** Prefer a new row type the engine renders generically to a bespoke screen.
4. **We sit above the client's systems.** We read from them, never write back and never replace them.
5. **One database per client.** There is no `client_id` column, ever.
6. **People and AI go through the same gate** and leave the same audit trail.
7. **Refuse clearly.** Say what conflicted and what would work. Never fail silently or guess.
8. **Tests try to break the guarantee,** not show the happy path.
9. **Admit gaps.** An undeclared purpose shows as undeclared; a missing capability is refused.
10. **No spend or build ahead of a client who needs it.** `OUTSTANDING.md` records what is deferred and what unblocks it.

Anything a buyer will read must pass [BUYER_FACING_QA](BUYER_FACING_QA.md) first.
