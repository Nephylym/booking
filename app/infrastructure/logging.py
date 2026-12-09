import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Log to stdout in a single-line format that log collectors can parse."""
    logging.basicConfig(
        level=level.upper(),
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
