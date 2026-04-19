# Agentic Workflow — Plan

A durable, restartable workflow runtime for long-running AI agents. WWF-style
bookmarks, but the "activities" are LLM calls and tool invocations, and the
"workflow" can rewrite its own DAG in response to errors.

## Core idea

Durable execution = deterministic replay over an append-only event log.

- A **workflow** is a function (coroutine) that `await`s **activities**.
- Each activity's result is persisted to the event log before the workflow
  sees it.
- On crash/restart: replay the workflow from the top, skipping activities
  whose results are already in the log. Once caught up, execution continues
  live from the first un-recorded activity.
- LLM calls are non-deterministic — so they **must** be activities (recorded
  once, replayed from the log). The workflow code itself must be
  deterministic given the activity results.

This is the Temporal/Restate/DBOS pattern, stripped down.

## Stack (tentative — redirect if you want different)

- **Python 3.11+** — natural fit for Claude SDK, simple coroutines, no build step
- **SQLite** — event log, single-writer, zero-ops, easy to inspect
- **`anthropic` SDK** — the agent's brain
- **asyncio** — workflow coroutines + activity concurrency
- **No framework dep** — roll our own durable runtime so the mechanics are
  legible; ~300 LOC of core runtime should be enough

Alternatives if you'd rather: **Temporal** (heavier, production-grade),
**Restate** (lighter, Rust-based server), **DBOS** (Postgres-backed).
Rolling our own is the most educational; swapping in Temporal later is a
refactor, not a rewrite.

## Scope — what "done" looks like for the sandbox

A demo where:
1. An agent is given a goal ("research X, write a report, email it").
2. It plans a DAG of sub-steps (each a child workflow).
3. Runtime crashes halfway through (simulated `kill -9`).
4. On restart, it picks up exactly where it left off — no duplicate LLM
   calls, no duplicate side effects.
5. A sub-step fails; the agent runs a compensation and picks an alternate
   branch.
6. Agent logs an exception and escalates to a human (us) when stuck.

## Phases

### Phase 1 — Durable runtime core
- Event log schema (SQLite): `workflows`, `events` (append-only, ordered).
- `@activity` decorator: wraps a function so its result is recorded/replayed.
- `Workflow` class: runs a coroutine, intercepts activity awaits, queries the
  log on replay, records on first execution.
- Deterministic `workflow_id` + monotonic `event_seq` per workflow.
- `run(workflow_id)` handles both cold-start and resume.
- Test: workflow with 3 activities, kill between each, verify idempotent.

### Phase 2 — Agent activity
- `llm_call` activity — wraps `anthropic.messages.create`, records full
  request + response JSON.
- Simple tool-use loop: agent decides next step, runtime persists decision,
  executes tool, feeds result back.
- Test: agent answers a multi-step question, restart mid-loop, verify it
  continues from the same turn.

### Phase 3 — Saga / compensation
- Activities can register a compensation callable at definition time.
- `SagaScope` tracks completed activities; on failure, walks back and runs
  compensations in LIFO order.
- Compensations are themselves activities (recorded, idempotent).
- Test: 3-step saga, step 3 fails, verify 2 and 1 compensate.

### Phase 4 — Dynamic DAG / child workflows
- `spawn_child(workflow_fn, args)` — agent-generated sub-workflows recorded
  as events in the parent log.
- Parent can `await` children in parallel or sequence.
- Agent "plans its DAG" by emitting a list of child-workflow specs from an
  `llm_call` activity; runtime materializes them.
- Test: agent plans a 3-branch fan-out, one branch fails, others complete.

### Phase 5 — Self-modification / error escalation
- On activity failure: agent gets the exception as context, can emit a
  revised plan (new child workflows) or escalate via an `ask_human`
  activity that blocks until answered.
- "Self-modification" in scope: agent can add/replace future steps. Out of
  scope: mutating already-recorded history (that way lies chaos).
- Test: mid-workflow API failure → agent chooses an alternate tool → continues.

## Non-goals (for now)

- Distributed execution / multi-worker
- Cross-process orchestration (single runtime process, one workflow at a time
  is fine for the sandbox)
- Web UI (CLI + SQLite inspection is enough)
- Authentication, multi-tenancy, quotas

## Open questions

- **Replay cost**: long workflows accumulate long logs. Snapshotting?
  Defer — premature until we see it hurt.
- **Non-determinism in workflow code**: `time.time()`, `random()`, `uuid4()`
  must also be activities. Document this as a rule; don't try to enforce
  statically yet.
- **Agent prompt for DAG planning**: this is the research-y part. Start with
  a crude "output JSON list of steps," iterate once we see failure modes.

## File layout

```
agentic-workflow/
  PLAN.md
  pyproject.toml
  src/aw/
    __init__.py
    runtime.py      # event log, replay, @activity
    saga.py         # compensation
    agent.py        # llm_call, tool loop, DAG planning
    cli.py          # run / resume / inspect
  examples/
    hello_durable.py
    research_report.py
  tests/
    test_runtime.py
    test_saga.py
```
