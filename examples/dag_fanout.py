"""Dynamic-DAG demo: a planner agent decides which sub-tasks to spawn, then
each sub-task runs as its own child workflow. One sub-task fails; its
sibling still completes and its failure is reported up, so the top-level
workflow can continue (or replan — see Phase 5 demo).

Scripted so it runs offline. The point: the set of children and their
arguments come from the LLM at runtime, not from hardcoded workflow code.

Run 1:    CRASH_ON=research-bravo python examples/dag_fanout.py
          # alpha child finishes, bravo child crashes inside its research
          # activity, charlie child finishes, top-level records two
          # child_completed + one child_failed.
Run 2:    python examples/dag_fanout.py
          # all three children replay from the log; top-level finishes with
          # the planner's final synthesis step running live.
Reset:    rm dag.db
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aw import (
    EventLog, activity, run_workflow, spawn_child,
    scripted_llm_call, set_scripted_responses,
)


CRASH_ON = os.environ.get("CRASH_ON")


@activity
async def research(topic: str) -> str:
    print(f"  [live] research({topic})")
    if CRASH_ON == f"research-{topic}":
        raise SystemExit(f"simulated crash researching {topic}")
    return f"findings on {topic}"


async def research_subtask(topic: str) -> str:
    """A child workflow: just one research activity for the given topic."""
    return await research(topic)


async def planner() -> dict:
    """Top-level workflow. LLM emits the list of topics; we spawn one
    child workflow per topic and collect their results. Failed children
    are surfaced but don't abort the whole plan."""
    # seq 0: planner asks the LLM which topics to research.
    plan_resp = await scripted_llm_call(
        "scripted", "you are a planner", [{"role": "user", "content": "plan"}],
    )
    topics = plan_resp["content"][0]["tool_use"]["input"]["topics"]
    print(f"[planner] got plan: {topics}")

    # seqs 1..N: one child workflow per topic.
    findings: dict[str, str] = {}
    for topic in topics:
        try:
            result = await spawn_child(research_subtask, f"child-{topic}", topic)
            findings[topic] = result
        except Exception as e:
            findings[topic] = f"FAILED: {e!r}"

    # seq N+1: synthesis LLM call
    synth_resp = await scripted_llm_call(
        "scripted", "you are a synthesizer",
        [{"role": "user", "content": str(findings)}],
    )
    return {
        "topics": topics,
        "findings": findings,
        "summary": synth_resp["content"][0]["text"],
    }


# Scripted LLM responses. Seqs correspond to activity positions in the
# PARENT event log: 0 = plan, then 1..3 = children (each a single parent
# event), 4 = synthesis.
CANNED_RESPONSES = {
    0: {
        "id": "msg_plan", "type": "message", "role": "assistant",
        "model": "scripted", "stop_reason": "end_turn",
        # Using a tool_use-shaped payload just so we can embed structured output.
        "content": [{
            "type": "text",
            "tool_use": {"input": {"topics": ["alpha", "bravo", "charlie"]}},
        }],
    },
    4: {
        "id": "msg_synth", "type": "message", "role": "assistant",
        "model": "scripted", "stop_reason": "end_turn",
        "content": [{
            "type": "text",
            "text": "alpha and charlie succeeded; bravo failed and was skipped.",
        }],
    },
}


async def main() -> None:
    set_scripted_responses(CANNED_RESPONSES)

    log = EventLog("dag.db")
    wf_id = "plan-1"

    print(f"[runtime] history before ({len(log.history(wf_id))} events)")
    try:
        result = await run_workflow(planner, wf_id, log)
        print(f"\n[planner] result:")
        for k, v in result.items():
            print(f"  {k}: {v}")
    except SystemExit as e:
        print(f"\n[planner] aborted: {e}")

    print(f"\n[runtime] parent history ({wf_id}):")
    for ev in log.history(wf_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']}")
    for child_id in ("child-alpha", "child-bravo", "child-charlie"):
        h = log.history(child_id)
        if h:
            print(f"\n[runtime] child history ({child_id}):")
            for ev in h:
                print(f"  seq={ev['seq']} {ev['kind']} {ev['name']}")


if __name__ == "__main__":
    asyncio.run(main())
