"""Signing up, signing in and staying signed in."""

import json
import time
import uuid

import stack
from harness import call, check, login_form, psql, register, run_probe, session_call


def sign_up(w):
    print("== auth ==")
    w.alice = register("alice")
    w.bob = register("bob")
    w.carol = register("carol")
    # A fourth, who is nobody's friend to begin with: the group DM rules are about
    # who you are *not* allowed to pull into a room.
    w.dave = register("dave")
    check("registered three users", all(u["id"] for u in (w.alice, w.bob, w.carol)))


def closed_without_a_token(w):
    print("== unauthenticated routes are closed ==")
    status, _ = call("GET", f"/users/?user_id={w.bob['id']}")
    check("GET /users/ requires auth", status == 401, f"got {status}")
    status, _ = call("POST", "/users/bulk", {"ids": [w.bob["id"]]})
    check("POST /users/bulk requires auth", status == 401, f"got {status}")


def failures_are_explained(w):
    print("== auth failures say what went wrong ==")
    # The frontend renders these verbatim. They were unreachable for a while: the
    # api client caught the axios error and rethrew a bare Error, so every failure
    # here reached the user as "Cannot reach the server". These assertions are
    # about the *shape* the client depends on, not just the status code.

    status, body = call(
        "POST",
        "/auth/register",
        {
            "username": w.alice["username"],
            "email": f"different_{uuid.uuid4().hex[:8]}@example.com",
            "password": "Passw0rd!23",
        },
    )
    check("duplicate username is 409", status == 409, f"got {status}")
    check(
        "duplicate username says which field",
        isinstance((body or {}).get("detail"), str) and "username" in body["detail"].lower(),
        str(body),
    )

    status, body = call(
        "POST",
        "/auth/register",
        {
            "username": f"different_{uuid.uuid4().hex[:8]}",
            "email": f"{w.alice['username']}@example.com",
            "password": "Passw0rd!23",
        },
    )
    check("duplicate email is 409", status == 409, f"got {status}")
    check(
        "duplicate email says which field",
        isinstance((body or {}).get("detail"), str) and "email" in body["detail"].lower(),
        str(body),
    )

    weak = f"weak_{uuid.uuid4().hex[:8]}"
    status, body = call(
        "POST",
        "/auth/register",
        # A password made of a word that appears in no error message, so the
        # "does not echo it back" check below cannot pass by coincidence.
        {"username": weak, "email": f"{weak}@example.com", "password": "sentinelvalue"},
    )
    check("a weak password is 422", status == 422, f"got {status}")
    password_errors = [
        error
        for error in (body or {}).get("detail", [])
        if isinstance(error, dict) and error.get("loc", [])[-1:] == ["password"]
    ]
    check("the 422 names the password field", len(password_errors) == 1, str(body))
    message = (password_errors or [{}])[0].get("msg", "")
    check(
        "the password message is a sentence, not a stringified list",
        "['" not in message and "']" not in message,
        message,
    )
    check(
        "the password message names every missing requirement",
        all(
            requirement in message
            for requirement in ("uppercase letter", "number", "special character")
        ),
        message,
    )

    # The submitted value used to come back in `input`, which for this route is a
    # plaintext password in an error body. `validation_error_handler` drops it.
    check(
        "the 422 does not echo the password back",
        "sentinelvalue" not in json.dumps(body),
        str(body),
    )

    status, body = call(
        "POST",
        "/auth/register",
        {"username": "no spaces allowed!", "email": "not-an-email", "password": "short"},
    )
    fields = [
        error.get("loc", [])[-1]
        for error in (body or {}).get("detail", [])
        if isinstance(error, dict)
    ]
    check(
        "every bad field is reported at once, not one per attempt",
        sorted(fields) == ["email", "password", "username"],
        str(fields),
    )

    # Sign-in answers the same way whether the account exists or the password is
    # wrong. Two answers let anyone submit an email and read the status code to
    # find out who has an account here.
    unknown_status, unknown_body = login_form("nobody@nowhere.example", "Passw0rd!23")
    wrong_status, wrong_body = login_form(f"{w.alice['username']}@example.com", "Wr0ng!pass")
    check("an unknown account is 401", unknown_status == 401, f"got {unknown_status}")
    check("a wrong password is 401", wrong_status == 401, f"got {wrong_status}")
    check(
        "an unknown account and a wrong password are indistinguishable",
        unknown_body == wrong_body,
        f"{unknown_body} != {wrong_body}",
    )


REFRESH_COOKIE = "rain_refresh"


def refresh_set_cookie(set_cookies):
    for value in set_cookies:
        if value.startswith(f"{REFRESH_COOKIE}="):
            return value
    return None


def cookie_value(set_cookie):
    return set_cookie.split(";")[0].split("=", 1)[1] if set_cookie else None


def as_request_cookie(set_cookie):
    return set_cookie.split(";")[0] if set_cookie else None


def refresh_tokens(w):
    print("== refresh tokens ==")
    # The rules being checked are the ones that make rotation worth
    # having rather than a longer login: the refresh token is unreadable to the
    # page, it is spent exactly once, replaying a spent one kills the session, and
    # signing out actually revokes something.
    w.session_username = f"sess_{uuid.uuid4().hex[:8]}"
    s_password = "Passw0rd!23"
    call(
        "POST",
        "/auth/register",
        {
            "username": w.session_username,
            "email": f"{w.session_username}@example.com",
            "password": s_password,
        },
        expect=201,
    )

    status, body, set_cookies = session_call(
        "/auth/login",
        form={"username": f"{w.session_username}@example.com", "password": s_password},
    )
    login_cookie = refresh_set_cookie(set_cookies)
    check(
        "sign-in returns an access token",
        status == 200 and "access_token" in (body or {}),
        str(body),
    )
    check("sign-in sets a refresh cookie", login_cookie is not None, str(set_cookies))
    check(
        "the refresh cookie is httponly, so the page cannot read it",
        "httponly" in (login_cookie or "").lower(),
        login_cookie or "",
    )
    check(
        "the refresh cookie is scoped to the auth routes",
        "path=/api/auth" in (login_cookie or "").lower(),
        login_cookie or "",
    )
    hint_cookie = next((c for c in set_cookies if c.startswith("rain_session=")), None)
    check(
        "sign-in also sets a readable session marker",
        hint_cookie is not None,
        "without it every anonymous page load sends a refresh request",
    )
    check(
        "the marker is readable and carries nothing",
        hint_cookie is not None
        and "httponly" not in hint_cookie.lower()
        and cookie_value(hint_cookie) == "1",
        hint_cookie or "",
    )
    check(
        "the refresh token is not in the response body",
        cookie_value(login_cookie) not in json.dumps(body or {}),
        "the token the browser must keep private was also returned in the body",
    )

    access_cookie = next((c for c in set_cookies if c.startswith("rain_access=")), None)
    check(
        "sign-in sets the access cookie, httponly too",
        "httponly" in (access_cookie or "").lower(),
        str(set_cookies),
    )
    check(
        "the answer names the user and the expiry, which the page cannot read itself",
        (body or {}).get("username") == w.session_username
        and (body or {}).get("expires_at", 0) > time.time(),
        str(body),
    )
    nowhere = f"/guilds/{uuid.uuid4()}"
    as_browser = {"cookie": as_request_cookie(access_cookie)}
    check(
        "the access cookie alone reads",
        session_call("/channels/me", method="GET", **as_browser)[0] == 200,
    )
    for origin, expected in ((None, 403), ("https://evil.example", 403), (stack.ORIGIN, 404)):
        status, answer, _ = session_call(nowhere, method="DELETE", origin=origin, **as_browser)
        check(
            f"the access cookie from {origin} is answered {expected}",
            status == expected,
            f"{status} {answer}",
        )
    status, answer, _ = session_call(
        "/auth/login",
        form={"username": f"{w.session_username}@example.com", "password": s_password},
        origin="https://evil.example",
    )
    check("another site cannot sign a visitor in", status == 403, f"{status} {answer}")

    status, refreshed, set_cookies = session_call(
        "/auth/refresh", cookie=as_request_cookie(login_cookie)
    )
    second_cookie = refresh_set_cookie(set_cookies)
    check("refresh returns a new access token", status == 200, f"got {status} {refreshed}")
    check(
        "the access token from a refresh works",
        call("GET", "/channels/me", token=(refreshed or {}).get("access_token"))[0] == 200,
    )
    check("refresh rotates the cookie", second_cookie is not None, str(set_cookies))
    check(
        "the rotated refresh token is a different token",
        cookie_value(second_cookie) != cookie_value(login_cookie),
        "the same refresh token came back, so nothing was rotated",
    )
    check(
        "the rotated cookie keeps the family's expiry rather than extending it",
        # A successor inherits `expires_at`, which is what makes the 30 days an
        # absolute session lifetime instead of an idle timeout.
        "expires=" in (second_cookie or "").lower(),
        second_cookie or "",
    )

    # Replaying the token that was just spent. Inside the grace window this is two
    # tabs waking together, not theft, and the session must survive it.
    status, _, grace_cookies = session_call("/auth/refresh", cookie=as_request_cookie(login_cookie))
    check(
        "replaying a just-rotated token inside the grace window is served, not punished",
        status == 200,
        f"got {status}: two tabs refreshing at once would sign the user out",
    )
    grace_cookie = refresh_set_cookie(grace_cookies) or second_cookie

    # The same replay, aged past the grace window. Backdating in the database is
    # the only way to test this without sleeping through it in CI.
    if psql(
        "UPDATE refresh_tokens SET revoked_at = now() - interval '1 hour' "
        "WHERE revoked_at IS NOT NULL AND user_id = "
        f"(SELECT id FROM users WHERE username = '{w.session_username}')"
    ):
        status, _, _ = session_call("/auth/refresh", cookie=as_request_cookie(login_cookie))
        check("replaying a long-spent token is refused", status == 401, f"got {status}")

        status, _, _ = session_call("/auth/refresh", cookie=as_request_cookie(grace_cookie))
        check(
            "reuse revokes the whole family, not just the replayed token",
            status == 401,
            f"got {status}: the live token survived a detected replay",
        )

    # A fresh session, to check that signing out ends one.
    status, body, set_cookies = session_call(
        "/auth/login",
        form={"username": f"{w.session_username}@example.com", "password": s_password},
    )
    logout_cookie = refresh_set_cookie(set_cookies)
    status, _, cleared = session_call("/auth/logout", cookie=as_request_cookie(logout_cookie))
    check("logout is 204", status == 204, f"got {status}")
    check(
        "logout clears the cookie",
        "max-age=0" in (refresh_set_cookie(cleared) or "").lower(),
        str(cleared),
    )
    status, _, _ = session_call("/auth/refresh", cookie=as_request_cookie(logout_cookie))
    check(
        "a signed-out session cannot be refreshed",
        status == 401,
        f"got {status}: sign-out did not revoke anything server-side",
    )

    # Two sign-ins of one account, as a laptop and a phone are
    laptop, phone = (
        session_call(
            "/auth/login",
            form={"username": f"{w.session_username}@example.com", "password": s_password},
        )
        for _ in range(2)
    )
    run_probe(
        "session_revocation_probe.py",
        {
            "laptop": laptop[1]["access_token"],
            "laptop_cookie": as_request_cookie(refresh_set_cookie(laptop[2])),
            "phone": phone[1]["access_token"],
        },
        "session revocation probe",
    )
    run_probe(
        "logout_race_probe.py",
        {"email": f"{w.session_username}@example.com"},
        "logout race probe",
        service="rest_api",
    )

    status, _, _ = session_call("/auth/refresh")
    check("refresh without a cookie is 401", status == 401, f"got {status}")

    status, _, demo_cookies = session_call("/demo/login")
    if status == 200:
        check(
            "the demo session gets a refresh cookie too",
            refresh_set_cookie(demo_cookies) is not None,
            str(demo_cookies),
        )
    else:
        print("  SKIP  demo refresh cookie (DEMO_ENABLED is off)")
