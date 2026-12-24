"""Structured logging setup for FastAPI and Celery workers."""

import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Configure consistent console logging across API and worker processes."""
    log_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        stream=sys.stdout,
        force=True,
    )
