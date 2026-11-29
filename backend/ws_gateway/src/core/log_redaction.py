"""Keep query strings, and so access tokens, out of uvicorn's logs.

The client opens `/ws/?token=<access JWT>`, and uvicorn writes the path with
its query string into two log lines: the WebSocket handshake
(`"WebSocket /ws/?token=..." [accepted]`, or `403`), which it sends to
`uvicorn.error` and not to the access log, and the HTTP access line on
`uvicorn.access`. Anyone who can read the container's logs then held bearer
tokens good for up to an hour. `--no-access-log` alone would not have helped:
the handshake line is not an access log record. Found in the 2026-11-28 review
(L3).

The path stays, so the lines are still useful; only `?...` goes.
"""

import logging

UVICORN_LOGGERS = ("uvicorn.error", "uvicorn.access")


def strip_query(value):
    """`value` without its query string, if it is a request path that has one."""
    if isinstance(value, str) and value.startswith("/") and "?" in value:
        return value.split("?", 1)[0]
    return value


class StripQueryStrings(logging.Filter):
    """Drops the query string from every path argument of a record.

    Works on `record.args` rather than the formatted message: uvicorn logs the
    path as a `%s` argument, and its access formatter unpacks the args tuple,
    so the tuple keeps its shape.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            record.args = tuple(strip_query(arg) for arg in record.args)
        return True


def install_uvicorn_query_filter() -> None:
    """Attach the filter to uvicorn's loggers. Idempotent.

    A logger's own filters only see records created on that logger, which is
    where uvicorn creates these, so they go on each logger by name. uvicorn
    applies its logging config before it imports the app, and `dictConfig`
    does not clear filters, so installing at import time sticks.
    """
    for name in UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, StripQueryStrings) for f in logger.filters):
            logger.addFilter(StripQueryStrings())
