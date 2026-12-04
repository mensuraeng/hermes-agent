"""The watchdog dump must name the main thread and the loop's pending tasks: faulthandler cuts at
100 threads and lists the main thread last, so a busy gateway's dump never showed the wedge."""
import asyncio
import io
import threading
import time

from gateway.shutdown_watchdog import _write_main_loop_tasks


def test_dump_names_main_thread_and_pending_tasks():
    buf = io.StringIO()

    async def wedged():
        await asyncio.sleep(30)

    async def main():
        asyncio.create_task(wedged(), name="wedged-task")
        await asyncio.sleep(0.1)
        dumper = threading.Thread(target=lambda: (time.sleep(0.2), _write_main_loop_tasks(buf)))
        dumper.start()
        while dumper.is_alive():
            await asyncio.sleep(0.5)

    asyncio.run(main())
    out = buf.getvalue()
    assert "--- main thread ---" in out and "wedged-task" in out and "in wedged" in out
