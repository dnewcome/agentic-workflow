"""Agent tool-use loop on top of the durable runtime.

The loop is an ordinary async function — it survives restart because every
non-deterministic step (LLM completion, tool call) is an `@activity`, so its
result is replayed from the event log rather than re-executed.

Two LLM activities are provided:

- `llm_call` — real Anthropic API (requires `ANTHROPIC_API_KEY`).
- `scripted_llm_call` — returns canned responses keyed by call-index. Useful
  for tests and for running the crash-resume demo offline.

Both take the same inputs and return the same shape (`resp.model_dump()`-ish
dict) so the agent loop doesn't care which you use.
"""

from __future__ import annotations

import json
import os
from typing import Any, Awaitable, Callable

from .runtime import activity


# ---------- LLM activities ----------

_client = None


def _anthropic_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


@activity
async def llm_call(
    model: str,
    system: str,
    messages: list[dict],
    tools: list[dict] | None = None,
    max_tokens: int = 1024,
) -> dict:
    """Real Anthropic completion, recorded to the event log."""
    kwargs: dict[str, Any] = {
        "model": model,
        "system": system,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if tools:
        kwargs["tools"] = tools
    resp = _anthropic_client().messages.create(**kwargs)
    return resp.model_dump(mode="json")


# Scripted responses are keyed by the activity's sequence number in the
# workflow (i.e. its event-log seq). This is stable across restarts, so
# replay semantics hold: an LLM call at seq=4 will always return the
# canned response registered at seq=4.
_scripted_by_seq: dict[int, dict] = {}


def set_scripted_responses(by_seq: dict[int, dict]) -> None:
    _scripted_by_seq.clear()
    _scripted_by_seq.update(by_seq)


@activity
async def scripted_llm_call(
    model: str,
    system: str,
    messages: list[dict],
    tools: list[dict] | None = None,
    max_tokens: int = 1024,
) -> dict:
    """Pretend-LLM that returns the canned response for this activity's seq."""
    from .runtime import _ctx
    ctx = _ctx.get()
    seq = ctx.call_index - 1  # wrapper already incremented past this call
    if seq not in _scripted_by_seq:
        raise RuntimeError(f"scripted_llm_call: no canned response for seq={seq}")
    return _scripted_by_seq[seq]


# ---------- Tool-use loop ----------

@activity
async def ask_human(question: str) -> str:
    """Block until a human answers, then record the answer durably.

    First-time: prints the question and reads one line from stdin.
    On replay: returns the recorded answer — the human is not asked twice.
    """
    print(f"\n[ASK HUMAN] {question}")
    import sys
    ans = sys.stdin.readline().strip()
    print(f"[ASK HUMAN] recorded answer: {ans!r}")
    return ans


DEFAULT_SYSTEM = (
    "You are a careful agent. Use the provided tools to achieve the user's "
    "goal. When finished, reply with a short final answer."
)


async def run_agent(
    goal: str,
    tools: dict[str, Callable[..., Awaitable[Any]]],
    tool_schemas: list[dict],
    model: str = "claude-haiku-4-5-20251001",
    system: str = DEFAULT_SYSTEM,
    max_iters: int = 10,
    llm: Callable[..., Awaitable[dict]] = llm_call,
) -> str:
    """Run an agent against a goal. `tools` values must be `@activity`-wrapped."""
    messages: list[dict] = [{"role": "user", "content": goal}]

    for _ in range(max_iters):
        resp = await llm(model, system, messages, tool_schemas)
        messages.append({"role": "assistant", "content": resp["content"]})

        if resp.get("stop_reason") != "tool_use":
            return "\n".join(
                b["text"] for b in resp["content"] if b.get("type") == "text"
            )

        tool_results: list[dict] = []
        for block in resp["content"]:
            if block.get("type") != "tool_use":
                continue
            fn = tools[block["name"]]
            try:
                result = await fn(**block["input"])
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block["id"],
                    "content": json.dumps(result),
                })
            except Exception as e:
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block["id"],
                    "content": f"Error: {e!r}",
                    "is_error": True,
                })
        messages.append({"role": "user", "content": tool_results})

    raise RuntimeError(f"agent did not finish within {max_iters} iterations")
