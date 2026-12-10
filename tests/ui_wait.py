"""Shared polling helper for Textual pilot tests.

The budget is wall-clock, not a loop count: under a parallel run (pytest -n auto)
a screen can take several seconds to appear, and a 60-step loop used to give up
after about 3s. Success returns on the first true poll, so a long timeout costs
nothing when the UI is fast.
"""

from __future__ import annotations

import asyncio
import time


async def wait_for(pilot, predicate, timeout: float = 15.0, delay: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        await pilot.pause()
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(delay)
