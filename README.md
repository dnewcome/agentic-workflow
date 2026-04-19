# agentic-workflow

A tiny, legible durable-execution runtime for long-running AI agents.

Think Windows Workflow Foundation bookmarks, but the "activities" are LLM
completions and tool calls, and the workflow can rewrite its own DAG in
response to errors. Same idea as Temporal / Restate / DBOS, rolled by hand
in ~400 lines of Python so the mechanics stay visible.

## Why

LLM agents are non-deterministic and long-running. Put them in a normal
process and a `kill -9` halfway through an 80-step research task loses
everything. Put them in a durable runtime and every decision — which tool
to call, what the human said, what branch of the DAG to explore — is
append-only persisted, so the next process can pick up exactly where the
last one died.

## How it works

- A **workflow** is an ordinary `async` function.
- Every non-deterministic step (LLM call, tool invocation, human answer,
  network I/O) is an **`@activity`** — an async function whose result is
  recorded to a SQLite event log before the workflow sees it.
- On restart, the workflow replays from the top. Activities whose results
  are already in the log return the recorded value; the workflow
  fast-forwards to its last live point, then continues.
- LLM calls are activities, so the agent's *decision trace* is durable —
  not just the tool side-effects.

Because activities own all non-determinism, the workflow body itself is
just deterministic glue — easy to reason about, easy to debug by replaying
the event log.

## Quickstart

```bash
# No install step — pure stdlib + optional anthropic SDK.
# Every demo uses a SQLite file you can inspect or delete between runs.

# 1. Simple crash-resume
CRASH_AFTER=1 python3 examples/hello_durable.py   # crashes after step_a
python3 examples/hello_durable.py                 # resumes, finishes
rm hello.db

# 2. An LLM agent whose tool-use loop survives kill -9
CRASH_ON=add python3 examples/agent_math.py       # crashes mid-loop
python3 examples/agent_math.py                    # resumes, prints 396
rm agent.db

# 3. Saga: 3-leg trip booking with LIFO rollback on failure
FAIL_CAR=1 python3 examples/saga_trip.py          # car fails -> hotel+flight rolled back
rm trip.db

# 4. Dynamic DAG: planner spawns one child workflow per topic
CRASH_ON=research-bravo python3 examples/dag_fanout.py
python3 examples/dag_fanout.py                    # resumes remaining children
rm dag.db

# 5. Human-in-the-loop: ask_human recorded once, never re-asked on resume
FAIL_BRAVO=1 CRASH_AFTER=bravo sh -c 'echo s | python3 examples/replan.py'
FAIL_BRAVO=1 python3 examples/replan.py           # resumes without re-prompting
rm replan.db
```

All demos default to a scripted in-memory LLM so they run offline. Set
`ANTHROPIC_API_KEY` and swap `scripted_llm_call` for `llm_call` to drive
a real Claude model.

## What's in the box

| File | What it does |
|---|---|
| `src/aw/runtime.py` | Event log, `@activity`, `run_workflow`, `spawn_child` |
| `src/aw/saga.py` | `SagaScope` — LIFO compensation on exception |
| `src/aw/agent.py` | `llm_call`, `scripted_llm_call`, `ask_human`, `run_agent` tool-use loop |
| `examples/` | Five demos, each proving one durability property with a deliberate crash |
| `PLAN.md` | Design notes, phases, open questions |

## Core invariants

1. **Workflow code is deterministic.** Anything non-deterministic — wall
   clock, randomness, uuids, network, LLM calls — belongs in an activity.
2. **Activities are called in the same order on every replay.** Sequence
   numbers are assigned by call order; swap the order and replay will
   raise a non-determinism error at the mismatched seq.
3. **Activities should be idempotent at the side-effect level.** An
   activity that writes to an external system can be interrupted after
   the write but before the log append; on replay it runs again. Handle
   this with natural idempotency keys (e.g. same `tool_use_id`) or
   two-phase patterns.

## Status

Sandbox quality. Single-process, single-worker, no tests beyond the demos.
Parallel `spawn_child` via `asyncio.gather` works but sequence numbers are
assigned by task-start order — if you need deterministic parallel replay,
use explicit per-branch child IDs and await sequentially, or read the
"Open questions" section of `PLAN.md`.

If you want production-grade durability with real workers, scheduling,
timers, and cross-language clients, use [Temporal](https://temporal.io/),
[Restate](https://restate.dev/), or [DBOS](https://dbos.dev/). This repo
is a study — small enough to read in one sitting — of what those systems
are doing under the hood, specialized for AI-agent workloads.

## License

MIT.
