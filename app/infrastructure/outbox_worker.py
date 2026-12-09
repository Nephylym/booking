"""Outbox relay process: `python -m app.infrastructure.outbox_worker`.

Polls the outbox table and hands messages to Celery. Safe to run several copies:
rows are locked with SKIP LOCKED, so each message is taken by one relay at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

from app.application.services.outbox import OutboxRelay, default_handlers
from app.infrastructure.clock import SystemClock
from app.infrastructure.config import get_settings
from app.infrastructure.db.session import create_engine, create_session_factory
from app.infrastructure.db.uow import SqlUnitOfWork
from app.infrastructure.logging import configure_logging
from app.infrastructure.notifications.notifier import CeleryBookingNotifier

logger = logging.getLogger("app.outbox")

IDLE_POLL_SECONDS = 1.0
ERROR_BACKOFF_SECONDS = 5.0


async def run(stop: asyncio.Event) -> None:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    relay = OutboxRelay(
        SqlUnitOfWork(create_session_factory(engine)),
        default_handlers(CeleryBookingNotifier()),
        SystemClock(),
    )
    logger.info("Outbox relay started")
    try:
        while not stop.is_set():
            try:
                result = await relay.relay_once()
            except Exception:
                logger.exception("Outbox relay run failed")
                delay = ERROR_BACKOFF_SECONDS
            else:
                if result.sent or result.failed:
                    logger.info("Outbox relay: sent=%s failed=%s", result.sent, result.failed)
                # A full batch may mean more is waiting: go again at once.
                delay = 0 if result.sent else IDLE_POLL_SECONDS
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay or 0.001)
    finally:
        await engine.dispose()
        logger.info("Outbox relay stopped")


def main() -> None:
    configure_logging(get_settings().log_level)

    async def runner() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await run(stop)

    asyncio.run(runner())


if __name__ == "__main__":
    main()
