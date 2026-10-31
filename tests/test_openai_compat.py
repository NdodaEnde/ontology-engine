"""The on-edge adapter: an OpenAI-compatible server behind the bridge's
Anthropic-shaped injection point.

No server, no network — httpx's MockTransport stands in for vLLM/Ollama. What is
under test is the wire translation in both directions and that the bridge's loop
(run_agent's contract: `.content` blocks + `.stop_reason`) is satisfied verbatim,
so swapping the model never touches the gate or the audit."""

import json

import httpx
import pytest

from ontology_engine import openai_compat as oc

pytestmark = pytest.mark.nodb


# Neutralise the session/DB fixtures: this file holds no connection.
@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield

TOOL = {"name": "set_po_status", "description": "Move a PO",
        "input_schema": {"type": "object",
                         "properties": {"po_id": {"type": "string"},
                                        "new_status": {"type": "string"}},
                         "required": ["po_id", "new_status"]}}


def _server(script):
    """A fake chat-completions endpoint that replays `script` and records what it
    was sent, so a test can assert on the request body too."""
    seen = []
    replies = list(script)

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=replies.pop(0))

    return seen, httpx.MockTransport(handler)


def _completion(content=None, tool_calls=None, finish="stop"):
    return {"choices": [{"finish_reason": finish,
                         "message": {"role": "assistant", "content": content,
                                     "tool_calls": tool_calls}}]}


# ── request side ─────────────────────────────────────────────────────────────
def test_tools_map_to_function_schema_verbatim():
    [t] = oc.to_openai_tools([TOOL])
    assert t["type"] == "function"
    assert t["function"]["name"] == "set_po_status"
    assert t["function"]["parameters"] is TOOL["input_schema"]   # params_schema, untouched


def test_system_and_tool_round_trip_become_openai_messages():
    history = [
        {"role": "user", "content": "reconcile PO 7"},
        {"role": "assistant", "content": [
            oc.Block(type="text", text="On it."),
            oc.Block(type="tool_use", id="call_1", name="set_po_status",
                     input={"po_id": "7", "new_status": "reconciled"})]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "call_1", "content": '{"proposal_id": 9}'}]},
    ]
    msgs = oc.to_openai_messages(history, system="You are careful.")
    assert msgs[0] == {"role": "system", "content": "You are careful."}
    assert msgs[1] == {"role": "user", "content": "reconcile PO 7"}
    a = msgs[2]
    assert a["role"] == "assistant" and a["content"] == "On it."
    assert a["tool_calls"][0]["id"] == "call_1"
    assert json.loads(a["tool_calls"][0]["function"]["arguments"]) == {
        "po_id": "7", "new_status": "reconciled"}
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1",
                       "content": '{"proposal_id": 9}'}


def test_anthropic_only_kwargs_are_dropped_from_the_wire():
    seen, transport = _server([_completion("ok")])
    c = oc.OpenAICompatClient(base_url="http://fake/v1", transport=transport)
    c.messages.create(model="m", messages=[{"role": "user", "content": "hi"}],
                      tools=[TOOL], thinking={"type": "adaptive"}, max_tokens=99)
    body = seen[0]
    assert "thinking" not in body                     # a local server would 400 on it
    assert body["max_tokens"] == 99 and body["tool_choice"] == "auto"
    assert body["tools"][0]["function"]["name"] == "set_po_status"


# ── response side ────────────────────────────────────────────────────────────
def test_tool_call_reply_becomes_tool_use_blocks_and_stop_reason():
    r = oc.from_openai_response(_completion(
        content=None, finish="tool_calls",
        tool_calls=[{"id": "call_9", "type": "function",
                     "function": {"name": "set_po_status",
                                  "arguments": '{"po_id": "7", "new_status": "closed"}'}}]))
    assert r.stop_reason == "tool_use"
    [b] = r.content
    assert (b.type, b.id, b.name) == ("tool_use", "call_9", "set_po_status")
    assert b.input == {"po_id": "7", "new_status": "closed"}


def test_plain_text_reply_ends_the_turn():
    r = oc.from_openai_response(_completion("All done.", finish="stop"))
    assert r.stop_reason == "end_turn"
    assert [(b.type, b.text) for b in r.content] == [("text", "All done.")]


def test_malformed_arguments_do_not_crash_the_loop():
    r = oc.from_openai_response(_completion(
        finish="tool_calls",
        tool_calls=[{"id": "c", "type": "function",
                     "function": {"name": "set_po_status", "arguments": "{not json"}}]))
    assert r.content[0].input == {"_unparsed_arguments": "{not json"}


# ── the bridge's contract, end to end against the fake server ────────────────
def test_bridge_style_loop_closes_a_tool_round_trip():
    """Mirror run_agent's loop shape without a database: call, dispatch the tool
    call, append the tool_result, call again, stop on end_turn."""
    seen, transport = _server([
        _completion(finish="tool_calls", tool_calls=[
            {"id": "call_1", "type": "function",
             "function": {"name": "set_po_status",
                          "arguments": '{"po_id": "7", "new_status": "reconciled"}'}}]),
        _completion("Proposal 9 raised for approval.", finish="stop"),
    ])
    c = oc.OpenAICompatClient(base_url="http://fake/v1", transport=transport)
    messages = [{"role": "user", "content": "reconcile PO 7"}]

    r1 = c.messages.create(model="m", messages=messages, tools=[TOOL])
    messages.append({"role": "assistant", "content": r1.content})
    assert r1.stop_reason == "tool_use"
    [tu] = [b for b in r1.content if b.type == "tool_use"]
    messages.append({"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tu.id, "content": '{"proposal_id": 9}'}]})

    r2 = c.messages.create(model="m", messages=messages, tools=[TOOL])
    assert r2.stop_reason == "end_turn"

    # The second request carried the full round trip in OpenAI shape.
    roles = [m["role"] for m in seen[1]["messages"]]
    assert roles == ["user", "assistant", "tool"]
    assert seen[1]["messages"][2]["tool_call_id"] == "call_1"


def test_a_cut_off_reply_is_reported_as_truncated():
    """finish_reason 'length' must not read as a finished turn: the bridge would
    otherwise act on a half-written tool call."""
    r = oc.from_openai_response({"choices": [{"finish_reason": "length", "message": {
        "tool_calls": [{"id": "c1", "function": {"name": "t", "arguments": '{"a": 1'}}]}}]})
    assert r.stop_reason == "max_tokens"


def test_the_bridge_call_shape_is_accepted():
    c = oc.OpenAICompatClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                                                           "message": {"content": "ok"}}]})))
    r = c.beta.messages.create(model="m", messages=[{"role": "user", "content": "hi"}],
                               output_config={"effort": "medium"}, fallbacks="default",
                               betas=["x"], cache_control={"type": "ephemeral"})
    assert r.content[0].text == "ok"
