"""Local development only: runs the background jobs in one process (production runs them separately). Creating
showroom databases is a separate service here too, because it holds stronger credentials.

    python -m scripts.dev_workers
"""
import asyncio
import logging

from qq.jobs import cleanup, messaging, reminders, subscriptions
from qq.process import start_worker
from qq.settings import get_settings


async def loop(name: str, run, every: float) -> None:
    log = logging.getLogger(f"dev.{name}")
    while True:
        try:
            await run()
        except Exception:
            log.exception("%s pass failed", name)
        await asyncio.sleep(every)


async def main() -> None:
    if get_settings().is_production:
        raise SystemExit("dev_workers is for local development only")
    await start_worker("jobs")
    await asyncio.gather(loop("messaging", messaging.run_once, 2), loop("reminders", reminders.run_once, 60),
                         loop("notices", subscriptions.send_queued, 20),
                         loop("subscriptions", subscriptions.run_once, 300), loop("cleanup", cleanup.run_once, 3600))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
