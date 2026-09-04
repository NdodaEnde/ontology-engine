#!/usr/bin/env python3
"""Prove the on-edge path: an open-weight model behind the bridge's injection
point, no database needed.

    ollama pull qwen3:4b
    ./.venv/bin/python scripts/edge_smoke.py --model qwen3:4b
    ./.venv/bin/python scripts/edge_smoke.py --base-url http://gpu-box:8000/v1 --model openai/gpt-oss-20b

Sends one question with one tool declared, in the exact Anthropic shape the
bridge uses, and prints what came back. A tool_use block with parsed arguments
means the whole translation works against this server; from there run_agent
(llm_bridge) can be pointed at it with `client=OpenAICompatClient(...)`.

This proves the interface only. Nothing about extraction quality follows from a
small model's output — see docs/Ask the Platform/Fund_Owner_Feedback_and_Plan_2026-09.md §3.4.
"""

import argparse
import json
import sys

sys.path.insert(0, ".")
from ontology_engine.openai_compat import OLLAMA_BASE_URL, OpenAICompatClient  # noqa: E402

TOOL = {
    "name": "raise_access_request",
    "description": "Raise an access request for a system on behalf of an employee. "
                   "Produces a proposal that a manager must approve.",
    "input_schema": {"type": "object",
                     "properties": {"employee": {"type": "string"},
                                    "system": {"type": "string"},
                                    "reason": {"type": "string"}},
                     "required": ["employee", "system"]},
}

SYSTEM = ("You are the company's platform. You may only act through the tools "
          "given. If a request needs a tool, call it; otherwise answer briefly.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=OLLAMA_BASE_URL)
    ap.add_argument("--model", required=True)
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--message",
                    default="I'm Thandi, new on the mobile team. Please get me access to GitLab.")
    a = ap.parse_args()

    client = OpenAICompatClient(base_url=a.base_url, api_key=a.api_key)
    r = client.messages.create(model=a.model, system=SYSTEM, tools=[TOOL],
                               messages=[{"role": "user", "content": a.message}],
                               max_tokens=512)
    print(f"stop_reason: {r.stop_reason}")
    for b in r.content:
        if b.type == "text":
            print(f"text: {b.text.strip()}")
        elif b.type == "tool_use":
            print(f"tool_use: {b.name} {json.dumps(b.input)}")
    ok = any(b.type == "tool_use" and b.name == TOOL["name"] for b in r.content)
    print("RESULT:", "tool call produced — interface proven" if ok
          else "no tool call — model answered in prose (interface works; model chose not to act)")


if __name__ == "__main__":
    main()
