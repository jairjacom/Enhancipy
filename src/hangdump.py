"""Hang diagnostics: `kill -USR1 <pid>` writes the app's state, `kill -USR2 <pid>` all thread stacks.

A frozen TUI looks the same whether the app's message loop is blocked, a worker
thread is stuck, or the terminal is not delivering input. These two dumps tell
them apart without restarting the app:

* USR1 (runs on the event loop, so it needs the loop alive): screen stack, the
  app's and each screen's pending message count, and every asyncio task that is
  not an idle widget message pump. A growing app queue next to a stuck
  `switch_screen` task is how the Reseam post-patch freeze was found.
* USR2 (faulthandler, works even when the loop is blocked): Python stacks of all
  threads.
"""

from __future__ import annotations

import asyncio
import faulthandler
import io
import os
import signal
import time
import traceback
from pathlib import Path
from typing import Callable

STATE_FILE = "hang_state.txt"
THREADS_FILE = "hang_threads.txt"

# Timer and pump tasks that are idle in a healthy app; listing them buries the one that is stuck.
_IDLE_TASK_PREFIXES = ("message pump", "screen_update", "Animator", "set_interval", "set_timer")

_thread_dump_file = None  # faulthandler keeps writing to it, so it must stay open


def describe_app(app) -> str:
    """Text snapshot of the app's screens, queues and non-idle asyncio tasks."""
    out = io.StringIO()
    out.write(f"time={time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()}\n")
    out.write(f"screen_stack: {[type(s).__name__ for s in app.screen_stack]}\n")
    out.write(f"app queue: {app._message_queue.qsize()} pending\n")
    for screen in app.screen_stack:
        queue = getattr(screen, "_message_queue", None)
        pending = queue.qsize() if queue is not None else "?"
        out.write(
            f"  {type(screen).__name__}: {pending} pending, focused={screen.focused!r}, "
            f"title={getattr(screen, 'dialog_title', None)!r}\n"
        )

    tasks = asyncio.all_tasks()
    busy = [t for t in tasks if not t.get_name().startswith(_IDLE_TASK_PREFIXES)]
    out.write(f"asyncio tasks: {len(tasks)} ({len(tasks) - len(busy)} idle pumps/timers)\n")
    for task in busy:
        out.write(f"--- {task.get_name()} done={task.done()}\n")
        task.print_stack(limit=8, file=out)
    return out.getvalue()


def install_state_dump(app, path_for_dump: Callable[[], Path]) -> bool:
    """Register USR1 on the running loop. False where signals are unavailable."""

    def dump() -> None:
        try:
            text = describe_app(app)
        except Exception:
            text = "describe_app failed:\n" + traceback.format_exc()
        try:
            path = path_for_dump()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError:
            pass

    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, dump)
    except (NotImplementedError, RuntimeError, ValueError, AttributeError):
        return False
    return True


def install_thread_dump(path: Path) -> bool:
    """Register USR2: all-thread Python stacks into `path` (works with a blocked loop)."""
    global _thread_dump_file
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _thread_dump_file = open(path, "w", encoding="utf-8")
        faulthandler.register(signal.SIGUSR2, file=_thread_dump_file, all_threads=True)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return False
    return True


def default_paths(storage_dir: Path) -> tuple[Path, Path]:
    return storage_dir / STATE_FILE, storage_dir / THREADS_FILE
