"""
Fire-and-forget background tasks that are neither garbage-collected mid-flight
nor allowed to fail silently.

The event loop holds only weak references to tasks, so a bare
`asyncio.create_task(...)` whose result is dropped can vanish before it
finishes, and an exception inside it surfaces only as a "never retrieved"
warning at interpreter exit.
"""
import asyncio
import logging
from typing import Coroutine, Optional, Set

logger = logging.getLogger("comack.tasks")

_tasks: Set[asyncio.Task] = set()  # strong references until each task is done


def spawn(coro: Coroutine, *, name: Optional[str] = None) -> asyncio.Task:
    """Run `coro` in the background on the running loop and return its task."""
    try:
        task = asyncio.create_task(coro, name=name)
    except RuntimeError:
        coro.close()  # no running loop: do not leave a never-awaited coroutine behind
        raise
    _tasks.add(task)
    task.add_done_callback(_finished)
    return task


def _finished(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("Background task %s failed: %s", task.get_name(), error, exc_info=error)
