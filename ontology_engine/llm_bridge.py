"""LLM bridge — exposes the ontology to a model through the SAME gate + audit as
a human. (Spec 5.5.)

Two halves, both routed through existing core paths so the model gains no new
privilege:

  * Action types -> model tools. Each action_type's params_schema IS the tool's
    input_schema. A tool call is dispatched through engine.invoke(), so an action
    with requires_approval=True produces a PROPOSAL (a human must still approve)
    — never a direct mutation. The model is the proposer; separation of duties
    means it cannot also approve.

  * Object types -> scoped retrieval. A single query_objects tool reads through
    the object runtime under the caller's role, so RLS + column-level PII masking
    apply exactly as they would for a human in that role.

This is the AIP equivalent and the POPIA story, fused: the model can do nothing a
human in its role could not, and everything it touches is logged.

The Anthropic client is injectable (default: the SDK's Anthropic() client, model
claude-opus-4-8) so the routing/gate/audit can be exercised offline with a stub.
"""

import json

from psycopg.rows import dict_row

from . import engine
from .registry import load_action_type
from .runtime import repository

QUERY_TOOL = "query_objects"
DEFAULT_MODEL = "claude-opus-4-8"


# --- tool exposure -----------------------------------------------------------
def action_tools(conn):
    """Every action type as a model tool — params_schema becomes input_schema."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT api_name, params_schema, side_effect, requires_approval "
        "FROM action_type ORDER BY api_name"
    )
    out = []
    for r in cur.fetchall():
        gate = "requires human approval" if r["requires_approval"] else "executes immediately"
        out.append({
            "name": r["api_name"],
            "description": (f"{r['side_effect'] or r['api_name']} — {gate}; routed through "
                           "the same validation, approval gate, and audit as a human."),
            "input_schema": r["params_schema"],
        })
    return out


def retrieval_tools():
    """Permission-scoped retrieval over object types (one generic read tool)."""
    return [{
        "name": QUERY_TOOL,
        "description": ("List objects of a type, scoped to your role — row-level security and "
                        "PII column masking apply, so you only ever see what your role permits."),
        "input_schema": {
            "type": "object",
            "required": ["type"],
            "properties": {
                "type": {"type": "string", "description": "object type api_name"},
                "filters": {"type": "object", "description": "equality filters keyed by property name"},
                "limit": {"type": "integer"},
            },
            "additionalProperties": False,
        },
    }]


def function_tools(conn):
    """Every declared function on objects as a READ-ONLY model tool. Its input
    is the object's id (when it applies to a type) and the declared params."""
    from . import object_functions
    out = []
    for f in object_functions.list_functions(conn):
        props, required = {"params": f["params_schema"]}, []
        if f["applies_to_type"]:
            props["object_id"] = {"type": "string",
                                  "description": f"id of the {f['applies_to_type']}"}
            required.append("object_id")
        out.append({
            "name": f["api_name"],
            "description": f"{f['description']} — read-only; runs with your role and row scope.",
            "input_schema": {"type": "object", "properties": props, "required": required,
                             "additionalProperties": False},
        })
    return out


def tools_for(conn):
    return action_tools(conn) + function_tools(conn) + retrieval_tools()


# --- the chokepoint ----------------------------------------------------------
def dispatch_tool(conn, role, actor, name, tool_input, scope_user=None):
    """Route a model tool call through the SAME core paths a human uses.

    Reads go through the role-scoped runtime; writes go through the action
    engine's invoke() — which applies validation and the approval gate and writes
    the audit row. There is no path here that bypasses either."""
    if name == QUERY_TOOL:
        # Row scoping keys on the HUMAN the model acts for — and by this
        # codebase's convention the audit actor is 'llm:<name>', which holds
        # no row_scope_grant, so scoping by it shows the model an empty
        # hospital and it answers 'there are no encounters' with confidence.
        # scope_user carries the human's username; leaving it unset on a
        # scoped tenant fails CLOSED (empty), never open.
        return {"objects": repository.list_objects(
            conn, role, tool_input["type"],
            tool_input.get("filters") or {}, tool_input.get("limit"),
            actor=scope_user or actor)}
    from . import object_functions
    if conn.execute("SELECT 1 FROM function_type WHERE api_name = %s", (name,)).fetchone():
        # Read-only, as the human the model acts for (same row-scope reasoning
        # as the query tool above).
        return object_functions.call(conn, role, scope_user or actor, name,
                                     tool_input.get("object_id"), tool_input.get("params") or {})
    load_action_type(conn, name)            # raises UnknownAction if not a real action
    return engine.invoke(conn, name, tool_input, actor)


def default_client():
    import anthropic
    return anthropic.Anthropic()


# --- agentic loop ------------------------------------------------------------
def run_agent(conn, role, actor, user_message, *, scope_user=None,
              client=None, model=DEFAULT_MODEL,
              system=None, max_steps=8):
    """Drive a manual agentic loop. `client` is injectable (tests pass a stub);
    defaults to the Anthropic SDK. Returns the dispatched-call transcript plus the
    final response. The model proposes; nothing it touches escapes the gate/audit."""
    client = client or default_client()
    tools = tools_for(conn)
    messages = [{"role": "user", "content": user_message}]
    transcript = []
    response = None

    for _ in range(max_steps):
        kwargs = dict(model=model, max_tokens=4096, tools=tools, messages=messages,
                      thinking={"type": "adaptive"})
        if system is not None:
            kwargs["system"] = system
        response = client.messages.create(**kwargs)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason in ("end_turn", None):
            break
        if response.stop_reason == "pause_turn":
            continue

        tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
        if not tool_uses:
            break

        results = []
        for tu in tool_uses:
            try:
                out = dispatch_tool(conn, role, actor, tu.name, tu.input,
                                    scope_user=scope_user)
                results.append({"type": "tool_result", "tool_use_id": tu.id,
                                "content": json.dumps(out, default=str)})
                transcript.append({"tool": tu.name, "input": tu.input, "result": out})
            except Exception as e:  # noqa: BLE001 — surface tool errors back to the model
                results.append({"type": "tool_result", "tool_use_id": tu.id,
                                "content": f"error: {e}", "is_error": True})
                transcript.append({"tool": tu.name, "input": tu.input, "error": str(e)})
        messages.append({"role": "user", "content": results})

    return {"messages": messages, "transcript": transcript, "final": response}
