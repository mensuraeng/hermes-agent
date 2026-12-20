"""Wall-clock budget shared by a file's primary STT, fallback and child processes."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import Future
from contextvars import ContextVar, copy_context

deadline: ContextVar[float | None] = ContextVar("stt_deadline", default=None)
# A synchronous third-party SDK may ignore cancellation. Keep it out of the gateway's
# shared executor, bound outstanding calls and let shutdown proceed even if it never returns.
_slots = threading.BoundedSemaphore(8)


def remaining(timeout: float) -> float:
    end = deadline.get()
    if end is None:
        return timeout
    left = end - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return min(timeout, left)


async def call_provider(provider, *args):
    if deadline.get() is None:
        return await asyncio.to_thread(provider, *args)
    remaining(float("inf"))
    if not _slots.acquire(blocking=False):
        raise TimeoutError
    result = Future()

    def run():
        try:
            if result.set_running_or_notify_cancel():
                remaining(float("inf"))
                result.set_result(provider(*args))
        except BaseException as exc:
            result.set_exception(exc)
        finally:
            _slots.release()

    try:
        threading.Thread(target=copy_context().run, args=(run,), daemon=True).start()
    except RuntimeError:
        _slots.release()
        raise
    return await asyncio.wrap_future(result)
