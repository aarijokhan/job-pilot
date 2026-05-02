import logging

import structlog
from structlog.stdlib import BoundLogger

from src.config import get_settings

_configured = False


def _configure() -> None:
    global _configured
    if _configured:
        return
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper(), logging.INFO)
        ),
        cache_logger_on_first_use=True,
    )
    _configured = True


def get_run_logger(run_id: str) -> BoundLogger:
    _configure()
    logger: BoundLogger = structlog.get_logger().bind(run_id=run_id)
    return logger
