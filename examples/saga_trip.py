"""Saga demo: a 3-leg trip booking. If the car rental fails, the hotel and
flight bookings are rolled back in LIFO order.

Default:              python examples/saga_trip.py         (all three succeed)
Force car to fail:    FAIL_CAR=1 python examples/saga_trip.py
Reset:                rm trip.db
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aw import EventLog, activity, run_workflow, SagaScope


FAIL_CAR = bool(os.environ.get("FAIL_CAR"))


@activity
async def book_flight(dest: str) -> str:
    print(f"  [live] book_flight({dest})")
    return f"FLT-{dest}"


@activity
async def cancel_flight(conf: str) -> None:
    print(f"  [live] cancel_flight({conf})")


@activity
async def book_hotel(dest: str) -> str:
    print(f"  [live] book_hotel({dest})")
    return f"HTL-{dest}"


@activity
async def cancel_hotel(conf: str) -> None:
    print(f"  [live] cancel_hotel({conf})")


@activity
async def book_car(dest: str) -> str:
    print(f"  [live] book_car({dest})")
    if FAIL_CAR:
        raise RuntimeError("no cars available at destination")
    return f"CAR-{dest}"


async def book_trip(dest: str) -> dict:
    async with SagaScope() as saga:
        flight = await book_flight(dest)
        saga.on_rollback(lambda: cancel_flight(flight))

        hotel = await book_hotel(dest)
        saga.on_rollback(lambda: cancel_hotel(hotel))

        car = await book_car(dest)
        return {"flight": flight, "hotel": hotel, "car": car}


async def main() -> None:
    log = EventLog("trip.db")
    wf_id = "trip-" + ("fail" if FAIL_CAR else "ok")
    try:
        result = await run_workflow(book_trip, wf_id, log, "SFO")
        print(f"\n[result] trip booked: {result}")
    except Exception as e:
        print(f"\n[result] trip failed after rollback: {e!r}")

    print("\n[runtime] history:")
    for ev in log.history(wf_id):
        print(f"  seq={ev['seq']} {ev['kind']} {ev['name']}")


if __name__ == "__main__":
    asyncio.run(main())
