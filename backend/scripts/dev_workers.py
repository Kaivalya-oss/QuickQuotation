"""Local development only: runs every background job in one process (production runs them separately).

    python -m scripts.dev_workers
"""
import asyncio
import logging

from qq.jobs import messaging, reminders, subscriptions
from qq.provisioning import worker as provisioning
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
    await asyncio.gather(loop("provisioning", provisioning.run_once, 2), loop("messaging", messaging.run_once, 2),
                         loop("reminders", reminders.run_once, 60), loop("subscriptions", subscriptions.run_once, 300))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
