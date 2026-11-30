"""Standalone worker process (production / Docker):

    python -m app.workers.runner [--no-scheduler]

Set TESTPILOT_WORKER_MODE=external on the API so it does not also execute runs.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal

from app.core.config import get_settings
from app.database.migrate import upgrade_to_head
from app.workers.queue import Worker, recover_interrupted
from app.workers.scheduler import scheduler_loop


async def main(with_scheduler: bool) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if get_settings().auto_migrate:
        upgrade_to_head()
    recover_interrupted()
    worker = Worker()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    tasks = [asyncio.create_task(worker.run_forever())]
    if with_scheduler:
        tasks.append(asyncio.create_task(scheduler_loop(stop=stop)))
    try:
        await stop.wait()
    except asyncio.CancelledError:
        pass
    await worker.stop()
    for t in tasks:
        t.cancel()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-scheduler", action="store_true")
    a = ap.parse_args()
    try:
        asyncio.run(main(not a.no_scheduler))
    except KeyboardInterrupt:
        pass
