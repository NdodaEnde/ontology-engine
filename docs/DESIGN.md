# Console design principles

The console (`ontology_engine/runtime/console.html`) renders what packs declare. The fullest worked example is the [theatre UI spec](design/theatre-ui-spec.md).

- **Render a declared view better; never build a bespoke page.** Every pack then inherits the improvement.
- **Masking is named, never blank:** "Protected for this role."
- **Refusals are sentences a nurse understands,** with the conflict and the free alternatives.
- **Buttons say what happens:** Book, Move, Approve, Reject. An action that needs approval says "Request".
- **Never show data we do not have.** No invented metrics, resources or suggestions.
- **Never rank or chart named individuals.**
- **South African English:** *theatre*, *anaesthetist*, *authorisation*.
- **Self-contained.** System fonts, no CDN, no outside request. The content security policy blocks them by design.
- **Status colours:** ready green, pending or at risk amber, cancelled red, in progress blue, emergency purple.
