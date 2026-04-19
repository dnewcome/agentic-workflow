"""Self-modification + human-in-the-loop demo.

A resilient planner runs 3 children. If a child fails (real failure this
time — `RuntimeError` caught by the activity wrapper), the planner blocks
on `ask_human` to decide whether to skip it or abort the whole plan.

The key durability property: on restart, the human is NOT asked twice.
Their recorded answer replays from the log exactly like any other activity
result. So a long-running workflow can survive arbitrary crashes between
asking the question and acting on the answer.

Run 1:   FAIL_BRAVO=1 CRASH_AFTER=bravo sh -c 'echo s | python3 examples/replan.py'
         # alpha child succeeds, bravo child fails, human (stdin) says
         # "s"kip, planner crashes before processing charlie.
Run 2:   FAIL_BRAVO=1 python3 examples/replan.py
         # replays alpha, bravo-failure, human's "s" answer (no re-prompt!);
         # runs charlie live; prints final plan.
Reset:   rm replan.db
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aw import (
    EventLog, activity, run_workflow, spawn_child, ActivityError, ask_human,
)


FAIL_BRAVO = os.environ.get("FAIL_BRAVO") == "1"
CRASH_AFTER = os.environ.get("CRASH_AFTER")


@activity
async def research(topic: str) -> str:
    print(f"  [live] research({topic})")
    if FAIL_BRAVO and topic == "bravo":
        raise RuntimeError(f"could not reach source for {topic}")
    return f"findings on {topic}"


async def research_subtask(topic: str) -> str:
    return await research(topic)


async def resilient_planner() -> dict:
    topics = ["alpha", "bravo", "charlie"]
    findings: dict[str, str] = {}
    for topic in topics:
        try:
            findings[topic] = await spawn_child(
                research_subtask, f"child-{topic}", topic,
            )
        except ActivityError as e:
            decision = await ask_human(
                f"child {topic} failed: {e}. skip (s) or abort (a)?",
            )
            if decision == "a":
                raise
            findings[topic] = f"SKIPPED: {e}"
        if CRASH_AFTER == topic:
            raise SystemExit(f"simulated crash after {topic}")
    return findings


async def main() -> None:
    log = EventLog("replan.db")
    wf_id = "replan-1"

    print(f"[runtime] history before ({len(log.history(wf_id))} events)")
    try:
        result = await run_workflow(resilient_planner, wf_id, log)
        print(f"\n[planner] result: {result}")
    except SystemExit as e:
        print(f"\n[planner] crashed: {e}")

    print(f"\n[runtime] parent history ({wf_id}):")
    for ev in log.history(wf_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']} -> "
              f"{ev['payload'].get('result') or ev['payload'].get('error', '')}")


if __name__ == "__main__":
    asyncio.run(main())
