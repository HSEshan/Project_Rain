"""Profile cards and bios."""

import json
import uuid

from harness import call, check


def card(w):
    print("== profile card ==")
    status, profile = call("GET", f"/users/{w.bob['id']}/profile", token=w.alice["token"])
    check("profile readable", status == 200, str(profile))

    # The regression that opened this section. `GET /users/` returned the ORM row
    # with no response model, so any authenticated user could read anyone's email
    # and bcrypt hash. Both routes now declare one; these two checks are the reason
    # they may never stop declaring one.
    check("profile hides the email", "email" not in (profile or {}), str(profile))
    check("profile hides the password hash", "password_hash" not in (profile or {}))
    status, plain = call("GET", f"/users/?user_id={w.bob['id']}", token=w.alice["token"])
    check("GET /users/ hides the email", "email" not in (plain or {}), str(plain))
    check("GET /users/ hides the password hash", "password_hash" not in (plain or {}))

    check(
        "friends see each other as friends",
        (profile or {}).get("friend_state") == "friends",
        str(profile),
    )
    check(
        "the profile points at the existing dm",
        (profile or {}).get("dm_channel_id") == w.dm_channel_id,
        str(profile),
    )
    # A guild of their own, because bob was removed from Rainforest a few checks
    # ago. That is itself the interesting half: a guild you were removed from must
    # stop being mutual.
    check(
        "a guild you were removed from is not mutual",
        (profile or {}).get("mutual_guilds") == [],
        str(profile),
    )
    status, w.shared_guild = call(
        "POST",
        "/guilds/",
        {"name": "Profile Guild", "description": "for the card"},
        token=w.alice["token"],
        expect=201,
    )
    status, shared_invite = call(
        "POST",
        f"/guilds/{w.shared_guild['id']}/invite",
        {"user_id": w.bob["id"]},
        token=w.alice["token"],
        expect=201,
    )
    call(
        "POST",
        f"/guilds/{w.shared_guild['id']}/invites/{shared_invite['invite_id']}/accept",
        token=w.bob["token"],
        expect=201,
    )
    status, profile = call("GET", f"/users/{w.bob['id']}/profile", token=w.alice["token"])
    check(
        "mutual guilds are listed",
        [g["name"] for g in (profile or {}).get("mutual_guilds", [])] == ["Profile Guild"],
        str(profile),
    )

    status, own = call("GET", f"/users/{w.alice['id']}/profile", token=w.alice["token"])
    check("your own profile says so", (own or {}).get("friend_state") == "self", str(own))

    status, stranger = call("GET", f"/users/{w.carol['id']}/profile", token=w.alice["token"])
    check(
        "a stranger is a stranger",
        (stranger or {}).get("friend_state") == "none"
        and (stranger or {}).get("dm_channel_id") is None
        and (stranger or {}).get("mutual_guilds") == [],
        str(stranger),
    )

    status, _ = call("GET", f"/users/{uuid.uuid4()}/profile", token=w.alice["token"])
    check("unknown user is 404", status == 404, f"got {status}")
    status, _ = call("GET", f"/users/{w.bob['id']}/profile")
    check("profile requires auth", status == 401, f"got {status}")


def bio(w):
    print("== profile bio ==")
    # The first route where a user edits themselves, so the checks are as
    # much about what it refuses as what it stores.

    status, profile = call("GET", f"/users/{w.alice['id']}/profile", token=w.alice["token"])
    check(
        "a new account has no bio, and null is what that looks like",
        status == 200 and (profile or {}).get("bio") is None,
        str(profile),
    )

    status, updated = call(
        "PATCH",
        "/users/me",
        {"bio": "Builds things and breaks them."},
        token=w.alice["token"],
        expect=200,
    )
    check(
        "PATCH /users/me returns the updated profile",
        (updated or {}).get("bio") == "Builds things and breaks them.",
        str(updated),
    )
    check(
        "the update response is a full profile, not a fragment",
        (updated or {}).get("friend_state") == "self" and "created_at" in (updated or {}),
        str(updated),
    )

    status, seen = call("GET", f"/users/{w.alice['id']}/profile", token=w.bob["token"])
    check(
        "another person sees the bio",
        (seen or {}).get("bio") == "Builds things and breaks them.",
        str(seen),
    )
    check("the bio route still hides the email", "email" not in (seen or {}), str(seen))

    # A PATCH that does not mention the bio must not erase it. The whole reason the
    # service reads `model_fields_set` rather than trusting pydantic's default.
    status, untouched = call("PATCH", "/users/me", {}, token=w.alice["token"], expect=200)
    check(
        "a patch that names no field changes nothing",
        (untouched or {}).get("bio") == "Builds things and breaks them.",
        str(untouched),
    )

    status, whitespace = call(
        "PATCH",
        "/users/me",
        {"bio": "  padded  \n\n\n\n  and spaced  "},
        token=w.alice["token"],
        expect=200,
    )
    check(
        "a bio is trimmed and its blank-line runs collapsed",
        (whitespace or {}).get("bio") == "padded\n\nand spaced",
        repr((whitespace or {}).get("bio")),
    )

    status, stripped = call(
        "PATCH",
        "/users/me",
        {"bio": "before‮after\x07"},
        token=w.alice["token"],
        expect=200,
    )
    check(
        "control and direction-override characters are removed",
        (stripped or {}).get("bio") == "beforeafter",
        repr((stripped or {}).get("bio")),
    )

    status, body = call("PATCH", "/users/me", {"bio": "x" * 191}, token=w.alice["token"])
    check("an over-long bio is 422", status == 422, f"got {status}")
    message = next(
        (
            error.get("msg", "")
            for error in (body or {}).get("detail", [])
            if isinstance(error, dict) and error.get("loc", [])[-1:] == ["bio"]
        ),
        "",
    )
    check(
        "the bio message is a sentence naming the limit",
        "190" in message and "['" not in message,
        message,
    )
    check(
        "the 422 does not echo the bio back",
        "xxxxx" not in json.dumps(body or {}),
        "the rejected value came back in the error body",
    )

    status, exact = call(
        "PATCH", "/users/me", {"bio": "y" * 190}, token=w.alice["token"], expect=200
    )
    check(
        "a bio of exactly the limit is accepted",
        (exact or {}).get("bio") == "y" * 190,
        str(status),
    )

    status, cleared = call("PATCH", "/users/me", {"bio": "   "}, token=w.alice["token"], expect=200)
    check(
        "a blank bio clears it rather than storing an empty string",
        (cleared or {}).get("bio") is None,
        repr((cleared or {}).get("bio")),
    )
    status, cleared = call("PATCH", "/users/me", {"bio": None}, token=w.alice["token"], expect=200)
    check("an explicit null clears it too", (cleared or {}).get("bio") is None, str(cleared))

    status, _ = call("PATCH", "/users/me", {"bio": "anonymous"})
    check("PATCH /users/me requires auth", status == 401, f"got {status}")

    # There is deliberately no route that edits anyone else, so the closest thing to
    # an authz check is that the path cannot name a victim.
    status, _ = call(
        "PATCH", f"/users/{w.bob['id']}", {"bio": "written by alice"}, token=w.alice["token"]
    )
    check(
        "there is no route for editing another account",
        status in (404, 405),
        f"got {status}",
    )
