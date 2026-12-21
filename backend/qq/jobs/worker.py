"""All the background jobs in one process, which suits a small server: messages, reminders, emails to Owners,
payments, subscriptions and clean-up. One job failing doesn't stop the others.

    python -m qq.jobs.worker

Creating and deleting showroom databases is a separate service, because it holds stronger credentials.
"""
import asyncio
import logging

from qq.jobs import cleanup, messaging, payments, reminders, subscriptions
from qq.process import start_worker


async def loop(name: str, run, every: float) -> None:
    log = logging.getLogger(f"qq.jobs.{name}")
    while True:
        try:
            await run()
        except Exception:
            log.exception("%s pass failed", name)
        await asyncio.sleep(every)


async def main() -> None:
    await start_worker("jobs")
    await asyncio.gather(loop("messaging", messaging.run_once, 2), loop("reminders", reminders.run_once, 60),
                         loop("payments", payments.run_once, 3),
                         loop("notices", subscriptions.send_queued, 20),
                         loop("subscriptions", subscriptions.run_once, 300), loop("cleanup", cleanup.run_once, 3600))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
