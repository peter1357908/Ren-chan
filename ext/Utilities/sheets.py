"""Serialize blocking operations on the shared Sheets client."""

import asyncio
import logging
from collections.abc import Callable
from typing import TypeVar


T = TypeVar("T")
_lock = asyncio.Lock()


async def run_sheet_operation(operation: Callable[[], T]) -> T:
    await _lock.acquire()

    async def run() -> T:
        try:
            return await asyncio.to_thread(operation)
        finally:
            _lock.release()

    task = asyncio.create_task(run())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def log_failure(completed: asyncio.Task[T]) -> None:
            if not completed.cancelled():
                error = completed.exception()
                if error is not None:
                    logging.error("Cancelled Sheets operation failed", exc_info=error)

        task.add_done_callback(log_failure)
        raise
