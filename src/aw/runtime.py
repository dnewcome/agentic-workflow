"""Durable workflow runtime.

Model: a workflow is an async function whose execution is replayable. Each
call to an `@activity` function is assigned a monotonic sequence number and
its result is persisted to an append-only event log. On resume, activity
calls whose results are already logged return the recorded value instead of
re-executing — fast-forwarding the workflow back to its last live point.

Invariants the caller must respect:

- Workflow code must be deterministic given activity results. Any
  non-determinism (wall clock, randomness, network, uuids) belongs inside
  an activity.
- Activities are assigned sequence numbers by call order, so the workflow
  must issue them in the same order on every replay.
"""

from __future__ import annotations

import contextvars
import functools
import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


_ctx: contextvars.ContextVar["WorkflowContext"] = contextvars.ContextVar("aw_ctx")


class ActivityError(Exception):
    """Raised when a recorded activity failed on its original run."""


@dataclass
class WorkflowContext:
    workflow_id: str
    log: "EventLog"
    call_index: int = 0


class EventLog:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path, isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                workflow_id TEXT NOT NULL,
                seq         INTEGER NOT NULL,
                kind        TEXT NOT NULL,
                name        TEXT NOT NULL,
                payload     TEXT NOT NULL,
                PRIMARY KEY (workflow_id, seq)
            )
            """
        )

    def get(self, workflow_id: str, seq: int) -> dict | None:
        row = self.conn.execute(
            "SELECT kind, name, payload FROM events WHERE workflow_id=? AND seq=?",
            (workflow_id, seq),
        ).fetchone()
        if row is None:
            return None
        return {"kind": row[0], "name": row[1], "payload": json.loads(row[2])}

    def append(self, workflow_id: str, seq: int, kind: str, name: str, payload: Any) -> None:
        self.conn.execute(
            "INSERT INTO events (workflow_id, seq, kind, name, payload) VALUES (?,?,?,?,?)",
            (workflow_id, seq, kind, name, json.dumps(payload)),
        )

    def history(self, workflow_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT seq, kind, name, payload FROM events WHERE workflow_id=? ORDER BY seq",
            (workflow_id,),
        ).fetchall()
        return [
            {"seq": r[0], "kind": r[1], "name": r[2], "payload": json.loads(r[3])}
            for r in rows
        ]


def activity(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        ctx = _ctx.get()
        seq = ctx.call_index
        ctx.call_index += 1

        recorded = ctx.log.get(ctx.workflow_id, seq)
        if recorded is not None:
            if recorded["name"] != fn.__name__:
                raise RuntimeError(
                    f"Non-determinism: seq={seq} was {recorded['name']!r} on "
                    f"original run but is {fn.__name__!r} now"
                )
            if recorded["kind"] == "activity_completed":
                return recorded["payload"]["result"]
            if recorded["kind"] == "activity_failed":
                raise ActivityError(recorded["payload"]["error"])

        try:
            result = await fn(*args, **kwargs)
        except Exception as e:
            ctx.log.append(
                ctx.workflow_id, seq, "activity_failed", fn.__name__,
                {"error": repr(e)},
            )
            raise ActivityError(repr(e)) from e

        ctx.log.append(
            ctx.workflow_id, seq, "activity_completed", fn.__name__,
            {"result": result},
        )
        return result

    return wrapper


async def run_workflow(
    workflow_fn: Callable[..., Awaitable[Any]],
    workflow_id: str,
    log: EventLog,
    *args,
    **kwargs,
) -> Any:
    ctx = WorkflowContext(workflow_id=workflow_id, log=log)
    token = _ctx.set(ctx)
    try:
        return await workflow_fn(*args, **kwargs)
    finally:
        _ctx.reset(token)


async def spawn_child(
    child_fn: Callable[..., Awaitable[Any]],
    child_id: str,
    *args,
    **kwargs,
) -> Any:
    """Run a child workflow durably.

    The parent records a single event (child_completed / child_failed) at
    this seq; the child gets its own workflow_id and its own event stream
    in the log. Partial child progress is preserved across restarts exactly
    like a top-level workflow.
    """
    parent = _ctx.get()
    seq = parent.call_index
    parent.call_index += 1

    recorded = parent.log.get(parent.workflow_id, seq)
    if recorded is not None:
        if recorded["name"] != child_id:
            raise RuntimeError(
                f"Non-determinism: seq={seq} child was {recorded['name']!r} "
                f"on original run but is {child_id!r} now"
            )
        if recorded["kind"] == "child_completed":
            return recorded["payload"]["result"]
        if recorded["kind"] == "child_failed":
            raise ActivityError(recorded["payload"]["error"])

    child_ctx = WorkflowContext(workflow_id=child_id, log=parent.log)
    token = _ctx.set(child_ctx)
    child_err: Exception | None = None
    result: Any = None
    try:
        result = await child_fn(*args, **kwargs)
    except Exception as e:
        child_err = e
    finally:
        _ctx.reset(token)

    if child_err is not None:
        parent.log.append(
            parent.workflow_id, seq, "child_failed", child_id,
            {"error": repr(child_err)},
        )
        raise ActivityError(repr(child_err)) from child_err
    parent.log.append(
        parent.workflow_id, seq, "child_completed", child_id,
        {"result": result},
    )
    return result
