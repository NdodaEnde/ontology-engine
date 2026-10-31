"""OpenAI-compatible model client — the on-edge adapter behind the LLM bridge.

The bridge (llm_bridge.run_agent) speaks the Anthropic Messages shape: it calls
`client.beta.messages.create(model=, tools=, messages=, system=)` and reads back
`.content` blocks (`text` / `tool_use`) and `.stop_reason`. That client is
injectable, and the whole point of the injection point is that the model is a
deployment setting, not an architectural one.

Open-weight models served locally — vLLM, Ollama, llama.cpp's server — all expose
the OpenAI chat-completions API instead. This module is the translation layer, so
the bridge, the gate and the audit are untouched when the model moves inside the
client's perimeter. Nothing here knows about any domain or any tool: it maps two
wire formats and returns objects shaped exactly like the SDK's.

What is mapped, in both directions:

  tools      Anthropic {name, description, input_schema}
             -> OpenAI  {type: function, function: {name, description, parameters}}
  messages   system= kwarg                        -> a leading system message
             user str                             -> user message
             assistant [text | tool_use blocks]   -> assistant {content, tool_calls}
             user [tool_result blocks]            -> one `tool` message per result
  response   choice.message.content              -> a text block
             choice.message.tool_calls           -> tool_use blocks (arguments parsed)
             finish_reason tool_calls            -> stop_reason "tool_use"
             finish_reason length                -> stop_reason "max_tokens"
             anything else                        -> stop_reason "end_turn"

`thinking=`, `output_config=`, `fallbacks=`, `betas=`, `cache_control=` and other
Anthropic-only kwargs are dropped: local servers reject
unknown fields. Transport is httpx, injectable so the mapping is testable with no
server and no network.
"""

import json
import uuid
from types import SimpleNamespace

import httpx

OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
VLLM_BASE_URL = "http://127.0.0.1:8000/v1"


# --- response objects shaped like the Anthropic SDK's --------------------------
class Block:
    """Duck-typed stand-in for the SDK's content blocks (text / tool_use)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __repr__(self):  # pragma: no cover — debugging aid
        return f"Block({self.__dict__!r})"


class Response:
    def __init__(self, content, stop_reason, raw=None):
        self.content = content
        self.stop_reason = stop_reason
        self.raw = raw


# --- request translation ---------------------------------------------------------
def to_openai_tools(tools):
    return [{"type": "function",
             "function": {"name": t["name"],
                          "description": t.get("description", ""),
                          "parameters": t.get("input_schema", {"type": "object"})}}
            for t in (tools or [])]


def _block_attr(block, key):
    # Blocks arrive either as SDK-style objects (from a previous response) or
    # plain dicts (a caller building history by hand). Accept both.
    if isinstance(block, dict):
        return block.get(key)
    return getattr(block, key, None)


def to_openai_messages(messages, system=None):
    out = []
    if system is not None:
        out.append({"role": "system", "content": system})

    for m in messages:
        role, content = m["role"], m["content"]

        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue

        if role == "assistant":
            text = "".join(_block_attr(b, "text") or ""
                           for b in content if _block_attr(b, "type") == "text")
            calls = [{"id": _block_attr(b, "id"), "type": "function",
                      "function": {"name": _block_attr(b, "name"),
                                   "arguments": json.dumps(_block_attr(b, "input") or {})}}
                     for b in content if _block_attr(b, "type") == "tool_use"]
            msg = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue

        # user turn carrying tool results — one `tool` message per result, which
        # is how OpenAI-style servers expect a tool round-trip to close.
        for b in content:
            if _block_attr(b, "type") == "tool_result":
                out.append({"role": "tool",
                            "tool_call_id": _block_attr(b, "tool_use_id"),
                            "content": _block_attr(b, "content") or ""})
            elif _block_attr(b, "type") == "text":
                out.append({"role": "user", "content": _block_attr(b, "text") or ""})
    return out


# --- response translation ----------------------------------------------------------
def from_openai_response(payload):
    choice = payload["choices"][0]
    msg = choice.get("message", {})
    blocks = []
    if msg.get("content"):
        blocks.append(Block(type="text", text=msg["content"]))
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        args = fn.get("arguments") or "{}"
        try:
            parsed = json.loads(args) if isinstance(args, str) else args
        except json.JSONDecodeError:
            # A model that emits malformed JSON must not crash the loop; the
            # bridge surfaces a tool error back to the model instead.
            parsed = {"_unparsed_arguments": args}
        blocks.append(Block(type="tool_use",
                            id=tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                            name=fn.get("name"), input=parsed))
    finish = choice.get("finish_reason")
    if finish == "length":                 # cut off: the bridge must not run its tool calls
        return Response(blocks, "max_tokens", raw=payload)
    stop = "tool_use" if (finish == "tool_calls" or
                          (finish is None and any(b.type == "tool_use" for b in blocks))) \
        else "end_turn"
    return Response(blocks, stop, raw=payload)


# --- the client ---------------------------------------------------------------------
class _Messages:
    def __init__(self, client):
        self._c = client

    def create(self, *, model, messages, tools=None, system=None, max_tokens=4096,
               temperature=None, **_ignored):
        body = {"model": model,
                "messages": to_openai_messages(messages, system),
                "max_tokens": max_tokens}
        if tools:
            body["tools"] = to_openai_tools(tools)
            body["tool_choice"] = "auto"
        if temperature is not None:
            body["temperature"] = temperature
        r = self._c._http.post("/chat/completions", json=body)
        r.raise_for_status()
        return from_openai_response(r.json())


class OpenAICompatClient:
    """Drop-in for the Anthropic client at the bridge's injection point.

        client = OpenAICompatClient(base_url=OLLAMA_BASE_URL)
        llm_bridge.run_agent(conn, role, actor, msg, client=client, model="qwen3:4b")
    """

    def __init__(self, base_url=OLLAMA_BASE_URL, api_key=None, timeout=120.0,
                 transport=None):
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url, headers=headers,
                                  timeout=timeout, transport=transport)
        self.messages = _Messages(self)
        self.beta = SimpleNamespace(messages=self.messages)   # the bridge calls client.beta.messages

    def close(self):
        self._http.close()
