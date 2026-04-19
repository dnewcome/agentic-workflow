"""Saga / compensation scope.

Collects compensation thunks as forward steps complete. If the scope exits
via an exception, runs the registered compensations in LIFO order, each as
an ordinary awaitable — so when the thunk calls an `@activity`, it's
recorded and idempotent across restarts.

Usage:

    async def book_trip(dest: str):
        async with SagaScope() as saga:
            flight = await book_flight(dest)
            saga.on_rollback(lambda: cancel_flight(flight))
            hotel = await book_hotel(dest)
            saga.on_rollback(lambda: cancel_hotel(hotel))
            car = await book_car(dest)           # may raise
            return flight, hotel, car

If `book_car` raises, `cancel_hotel` then `cancel_flight` run before the
exception propagates out of the scope.
"""

from __future__ import annotations

from typing import Awaitable, Callable


class SagaScope:
    def __init__(self) -> None:
        self._compensations: list[Callable[[], Awaitable[None]]] = []

    async def __aenter__(self) -> "SagaScope":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            return False
        for comp in reversed(self._compensations):
            try:
                await comp()
            except Exception as ce:
                # Best-effort: individual compensation failures shouldn't mask
                # the original cause. Log to stderr so they're visible.
                import sys
                print(f"[saga] compensation failed: {ce!r}", file=sys.stderr)
        return False  # propagate the original exception

    def on_rollback(self, compensate: Callable[[], Awaitable[None]]) -> None:
        """Register a nullary async thunk to run if the scope unwinds via exception."""
        self._compensations.append(compensate)
