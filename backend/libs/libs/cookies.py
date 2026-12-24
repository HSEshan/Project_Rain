"""The cookie that holds the access token.

rest_api sets it, and rest_api and ws_gateway both read it. It is `httpOnly`, so
no script on the page can read the token.

`__Host-` makes the browser refuse a cookie of this name from any other host.
Without it a hostile page on a sibling `*.eshanhs.dev` could plant its own token
here. The prefix needs `Secure`, which development over plain http cannot have.
"""


def access_cookie_name(environment: str) -> str:
    return "rain_access" if environment == "development" else "__Host-rain_access"
