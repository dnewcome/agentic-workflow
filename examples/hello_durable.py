"""Crash-resume demo.

Run once:   python examples/hello_durable.py --crash-after 1
            (executes step_a, records it, raises before step_b)
Run again:  python examples/hello_durable.py
            (replays step_a from the log, runs step_b live, finishes)

Inspect:    sqlite3 hello.db 'SELECT * FROM events'
Reset:      rm hello.db
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aw import EventLog, activity, run_workflow


CRASH_AFTER = int(os.environ.get("CRASH_AFTER", "-1"))
live_calls: dict[str, int] = {"step_a": 0, "step_b": 0, "step_c": 0}


@activity
async def step_a(x: int) -> int:
    live_calls["step_a"] += 1
    print(f"  [live] step_a({x})")
    return x * 2


@activity
async def step_b(x: int) -> int:
    live_calls["step_b"] += 1
    print(f"  [live] step_b({x})")
    return x + 10


@activity
async def step_c(x: int) -> int:
    live_calls["step_c"] += 1
    print(f"  [live] step_c({x})")
    return x - 3


async def pipeline(x: int) -> int:
    a = await step_a(x)
    if CRASH_AFTER == 1:
        raise SystemExit("simulated crash after step_a")
    b = await step_b(a)
    if CRASH_AFTER == 2:
        raise SystemExit("simulated crash after step_b")
    c = await step_c(b)
    return c


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="hello.db")
    parser.add_argument("--workflow-id", default="demo-1")
    parser.add_argument("--input", type=int, default=5)
    args = parser.parse_args()

    log = EventLog(args.db)
    print(f"[runtime] history before run: {log.history(args.workflow_id)}")
    result = await run_workflow(pipeline, args.workflow_id, log, args.input)
    print(f"[runtime] result = {result}")
    print(f"[runtime] live calls this run: {live_calls}")
    print(f"[runtime] history after run:")
    for ev in log.history(args.workflow_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']} -> {ev['payload']}")


if __name__ == "__main__":
    asyncio.run(main())
