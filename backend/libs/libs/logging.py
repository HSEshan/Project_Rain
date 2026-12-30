import enum
import logging
import sys

import structlog


class LogFormat(enum.Enum):
    JSON = "json"
    PRETTY = "pretty"


def setup_logging(
    service_name: str,
    log_format: str = LogFormat.JSON.value,
    level: int = logging.INFO,
):
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
    )

    shared_processors = [
        # First, so that a call below the configured level costs a level check
        # and nothing else. Without it every debug line ran the whole chain
        # (frame inspection for the call site, JSON rendering) and was only
        # discarded by stdlib at the very end: ~12us a call, several calls per
        # message on the hot path.
        structlog.stdlib.filter_by_level,
        structlog.contextvars.merge_contextvars,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.CallsiteParameterAdder(
            [
                structlog.processors.CallsiteParameter.FILENAME,
                structlog.processors.CallsiteParameter.FUNC_NAME,
                structlog.processors.CallsiteParameter.LINENO,
            ]
        ),
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.format_exc_info,
    ]

    if log_format == LogFormat.PRETTY.value:
        renderer = structlog.dev.ConsoleRenderer()
    elif log_format == LogFormat.JSON.value:
        renderer = structlog.processors.JSONRenderer()
    else:
        raise ValueError(f"Invalid log format: {log_format}")

    structlog.configure(
        processors=shared_processors + [renderer],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    structlog.contextvars.bind_contextvars(service=service_name)
