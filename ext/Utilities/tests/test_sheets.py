import asyncio
import threading
import unittest
from unittest.mock import patch

from ext.Utilities.sheets import run_sheet_operation


class SheetOperationTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_running_operation_remains_serialized(self):
        lock = asyncio.Lock()
        started = asyncio.Event()
        release = threading.Event()
        calls = []
        loop = asyncio.get_running_loop()

        def first():
            calls.append("first")
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("test worker did not finish")

        with patch("ext.Utilities.sheets._lock", lock):
            task = asyncio.create_task(run_sheet_operation(first))
            try:
                await asyncio.wait_for(started.wait(), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                second = asyncio.create_task(run_sheet_operation(lambda: calls.append("second")))
                await asyncio.wait_for(asyncio.sleep(0.01), 1)
                self.assertEqual(calls, ["first"])
                self.assertFalse(second.done())
            finally:
                release.set()
            await asyncio.wait_for(second, 2)
        self.assertEqual(calls, ["first", "second"])

    async def test_cancelled_waiting_operation_does_not_run(self):
        lock = asyncio.Lock()
        await lock.acquire()
        calls = []
        with patch("ext.Utilities.sheets._lock", lock):
            task = asyncio.create_task(run_sheet_operation(lambda: calls.append("ran")))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            lock.release()
            await run_sheet_operation(lambda: calls.append("next"))
        self.assertEqual(calls, ["next"])

    async def test_operation_failure_releases_lock(self):
        def fail():
            raise TimeoutError("Sheets request timed out")

        with patch("ext.Utilities.sheets._lock", asyncio.Lock()):
            with self.assertRaisesRegex(TimeoutError, "timed out"):
                await run_sheet_operation(fail)
            self.assertEqual(await asyncio.wait_for(run_sheet_operation(lambda: "ok"), 1), "ok")
