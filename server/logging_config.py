"""Structured logging setup avoiding exposure of secrets or private user texts."""

from __future__ import annotations

import logging
import sys


class SensitiveDataFilter(logging.Filter):
    """Best-effort filter to ensure tokens or authorization headers are never logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = str(record.msg)
        lower = message.lower()
        if "authorization: bearer" in lower or "password=" in lower:
            record.msg = "[REDACTED SENSITIVE LOG ENTRY]"
            record.args = ()
        return True


def configure_logging(level_name: str = "INFO") -> None:
    """Configure root and application loggers consistently."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    handler.addFilter(SensitiveDataFilter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)

    # Reduce noise from verbose third-party libraries
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("sentence_transformers").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
