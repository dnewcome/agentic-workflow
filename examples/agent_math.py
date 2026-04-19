"""Durable agent demo: compute (23 * 17) + 5 via LLM tool-use.

Uses a scripted LLM so it runs offline (no API key required). The point
is to prove that an agent's decision loop — not just plain activities —
survives `kill -9` mid-flight.

Run 1:   CRASH_ON=add python examples/agent_math.py
         # executes llm#0 (pick multiply), multiply, llm#2 (pick add),
         # then crashes inside `add`.

Run 2:   python examples/agent_math.py
         # replays llm#0, multiply, llm#2 from the log;
         # runs add live, then llm#4 (final answer);
         # prints "396".

Reset:   rm agent.db
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aw import EventLog, activity, run_workflow
from aw.agent import run_agent, scripted_llm_call, set_scripted_responses


CRASH_ON = os.environ.get("CRASH_ON")


@activity
async def multiply(a: float, b: float) -> float:
    print(f"  [live] multiply({a}, {b})")
    if CRASH_ON == "multiply":
        raise SystemExit("simulated crash inside multiply")
    return a * b


@activity
async def add(a: float, b: float) -> float:
    print(f"  [live] add({a}, {b})")
    if CRASH_ON == "add":
        raise SystemExit("simulated crash inside add")
    return a + b


TOOLS = {"multiply": multiply, "add": add}

TOOL_SCHEMAS = [
    {
        "name": "multiply",
        "description": "Multiply two numbers.",
        "input_schema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
    {
        "name": "add",
        "description": "Add two numbers.",
        "input_schema": {
            "type": "object",
            "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
            "required": ["a", "b"],
        },
    },
]


# Canned LLM responses. Seqs correspond to activity positions in the event
# log: 0 = llm call, 1 = multiply, 2 = llm call, 3 = add, 4 = llm call.
CANNED_RESPONSES = {
    0: {
        "id": "msg_0",
        "type": "message",
        "role": "assistant",
        "model": "scripted",
        "stop_reason": "tool_use",
        "content": [
            {"type": "text", "text": "Let me multiply first."},
            {"type": "tool_use", "id": "tu_0", "name": "multiply",
             "input": {"a": 23, "b": 17}},
        ],
    },
    2: {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "scripted",
        "stop_reason": "tool_use",
        "content": [
            {"type": "text", "text": "Now add 5."},
            {"type": "tool_use", "id": "tu_1", "name": "add",
             "input": {"a": 391, "b": 5}},
        ],
    },
    4: {
        "id": "msg_2",
        "type": "message",
        "role": "assistant",
        "model": "scripted",
        "stop_reason": "end_turn",
        "content": [{"type": "text", "text": "396"}],
    },
}


async def main() -> None:
    set_scripted_responses(CANNED_RESPONSES)

    log = EventLog("agent.db")
    workflow_id = "agent-math-1"

    print(f"[runtime] history before run ({len(log.history(workflow_id))} events):")
    for ev in log.history(workflow_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']}")

    result = await run_workflow(
        run_agent, workflow_id, log,
        goal="Compute (23 * 17) + 5. Reply with only the number.",
        tools=TOOLS,
        tool_schemas=TOOL_SCHEMAS,
        llm=scripted_llm_call,
    )
    print(f"\n[agent] final answer = {result!r}")

    print(f"\n[runtime] history after run:")
    for ev in log.history(workflow_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']}")


if __name__ == "__main__":
    asyncio.run(main())
