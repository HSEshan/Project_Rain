"""Which browser origins may act with a user's cookies.

Two services ask, and they must give the same answer: rest_api for its CORS
headers, and ws_gateway before it accepts a websocket that authenticates by
cookie. CORS does not apply to websockets: a browser lets any page open one, and
may attach the cookies, so the gateway has to check `Origin` itself.

Both read `CORS_ALLOWED_ORIGINS`, comma-separated. The default is production
plus the dev Caddy edge, so neither needs an env line.
"""

DEFAULT_ALLOWED_ORIGINS = (
    "https://voice.eshanhs.dev,http://localhost:8080,http://127.0.0.1:8080"
)


def parse_origins(value: str) -> list[str]:
    origins = [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
    # Never `*`: with credentials allowed, Starlette echoes any Origin back,
    # which let any *.eshanhs.dev page call /auth/refresh with the victim's
    # cookie and read the new token.
    return [o for o in origins if o != "*"]
