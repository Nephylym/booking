"""Warn at startup if a Redis that holds state could evict keys."""

from __future__ import annotations

import logging

import redis.asyncio as redis

logger = logging.getLogger(__name__)


async def warn_if_evicting(client: redis.Redis, name: str) -> str | None:
    """Return the eviction policy and log a warning unless it is `noeviction`.

    Managed Redis services often disable CONFIG; then nothing can be checked and
    None is returned.
    """
    try:
        config = await client.config_get("maxmemory-policy")
    except redis.ResponseError:
        logger.info("Cannot read maxmemory-policy of %s Redis; skipping the check", name)
        return None

    policy = str(config.get("maxmemory-policy", ""))
    if policy != "noeviction":
        logger.warning(
            "%s Redis uses maxmemory-policy=%s: it may delete sessions and rate limits "
            "when memory is full. Use noeviction for this instance.",
            name,
            policy,
        )
    return policy
