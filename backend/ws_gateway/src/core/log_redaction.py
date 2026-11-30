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

The 2026-11-30 review (R-L1) found the first version only rewrote tuple args
that *started* with `/`. A URL anywhere in a string is now stripped too: a
full URL (`ws://host/ws/?token=...`), an absolute-form request target, a path
inside a longer string (`"GET /ws/?token=... HTTP/1.1"`), dict-style args, and
a path already formatted into the message itself.
"""

import logging
import re

UVICORN_LOGGERS = ("uvicorn.error", "uvicorn.access")


# A URL with a scheme (`ws://host/ws/`, `http://host`), or a bare path that
# starts a token (`/ws/`, not the `/or` of `and/or`), followed by `?` and at
# least one query character. Only the `?...` is dropped, up to whitespace, a
# quote, `<`/`>` or a `#` fragment. A lone `?` after a path (`/ok? yes`) and a
# `?` with no path before it (`a?b`, `why?`) are left alone.
_URL_QUERY = re.compile(
    r"""(?P<keep>
        [A-Za-z][A-Za-z0-9+.-]*://[^\s/?#"'<>]+(?:/[^\s?#"'<>]*)?
      | (?<![\w/.:])/[^\s?#"'<>]*
    )\?[^\s"'<>#]+""",
    re.VERBOSE,
)


def strip_query(value):
    """`value` with the query string cut from every URL or path in it.

    Anything that is not a string, or has no URL with a query, comes back as
    it was (the same object).
    """
    if isinstance(value, str) and "?" in value:
        return _URL_QUERY.sub(r"\g<keep>", value)
    return value


class StripQueryStrings(logging.Filter):
    """Drops the query string from every URL in a record's args and message.

    Works on `record.args` first: uvicorn logs the path as a `%s` argument,
    and its access formatter unpacks the args tuple, so the tuple keeps its
    shape. `record.msg` is only rewritten when it has a URL with a query of
    its own; if it also has args it is formatted first, so that a placeholder
    inside the dropped query cannot leave the args one short.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and args:
            record.args = tuple(strip_query(arg) for arg in args)
        elif isinstance(args, dict) and args:
            record.args = {key: strip_query(arg) for key, arg in args.items()}

        msg = record.msg
        if isinstance(msg, str) and strip_query(msg) != msg:
            if record.args:
                try:
                    msg = record.getMessage()
                except Exception:  # leave a broken record for logging to report
                    return True
                record.args = ()
            record.msg = strip_query(msg)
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
