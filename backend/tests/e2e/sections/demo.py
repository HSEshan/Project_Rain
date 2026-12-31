"""The demo account goes back to how it was at every sign-in."""

import subprocess

import stack
from harness import call, check, newest_page, register, session_call

from .uploads import tiny_png, upload


def demo_login():
    """Past the reset cooldown, so each login really resets."""
    subprocess.run(
        stack.exec_in("redis", "redis-cli", "DEL", "demo:reset:cooldown"),
        capture_output=True,
    )
    status, body, _ = session_call("/demo/login")
    return (body or {}).get("access_token") if status == 200 else None


def demo_guild(demo_token):
    _, guilds = call("GET", "/guilds/me", token=demo_token)
    return guilds[0] if guilds else {}


def demo_snapshot(demo_token):
    guild = demo_guild(demo_token)
    _, rows = call("GET", f"/guilds/{guild.get('id')}/members", token=demo_token)
    _, channels = call("GET", "/channels/me", token=demo_token)
    return {
        "guild": (guild.get("name"), guild.get("description")),
        "roles": sorted(row["role"] for row in rows or []),
        "members": len(rows or []),
        "channels": sorted(
            c["name"] for c in channels or [] if c.get("guild_id") == guild.get("id")
        ),
    }


def reset_after_an_owner(w):
    print("== the demo survives a visitor with an owner's powers ==")
    demo_token = demo_login()
    if not demo_token:
        print("  SKIP  demo reset (DEMO_ENABLED is off)")
    else:
        clean = demo_snapshot(demo_token)
        guild = demo_guild(demo_token)
        _, rows = call("GET", f"/guilds/{guild['id']}/members", token=demo_token)
        cast = [row["user_id"] for row in rows if row["role"] == "member"]
        _, channels = call("GET", "/channels/me", token=demo_token)
        a_channel = [c for c in channels if c.get("guild_id") == guild["id"]][0]

        status, _ = call(
            "PATCH",
            f"/guilds/{guild['id']}/members/{cast[0]}",
            {"role": "admin"},
            token=demo_token,
        )
        check("a demo visitor can promote the cast", status == 200, f"got {status}")
        status, _ = call(
            "POST",
            f"/friendship/friends/request?to_username={w.session_username}",
            token=demo_token,
        )
        check("a demo visitor cannot befriend a real account", status == 403, f"got {status}")
        status, _ = call(
            "POST",
            f"/guilds/{guild['id']}/invite",
            {"username": w.session_username},
            token=demo_token,
        )
        check("a demo visitor cannot invite a real account", status == 403, f"got {status}")
        status, _ = call("DELETE", f"/guilds/{guild['id']}/members/{cast[1]}", token=demo_token)
        check("a demo visitor can remove the cast", status == 204, f"got {status}")
        status, _ = call("DELETE", f"/channels/{a_channel['id']}", token=demo_token)
        check("a demo visitor can delete a channel", status == 204, f"got {status}")
        status, _ = call(
            "PATCH",
            f"/guilds/{guild['id']}",
            {"description": "vandalised"},
            token=demo_token,
        )
        check("a demo visitor can edit the description", status == 200, f"got {status}")

        demo_token = demo_login()
        check(
            "roles, roster, channels and description come back",
            demo_snapshot(demo_token) == clean,
            f"{demo_snapshot(demo_token)} != {clean}",
        )

        guild = demo_guild(demo_token)
        status, _ = call("PATCH", f"/guilds/{guild['id']}", {"name": "Mine now"}, token=demo_token)
        check("a demo visitor can rename the guild", status == 200, f"got {status}")
        demo_token = demo_login()
        check(
            "a rename comes back",
            demo_snapshot(demo_token) == clean,
            str(demo_snapshot(demo_token)),
        )

        guild = demo_guild(demo_token)
        status, _ = call("DELETE", f"/guilds/{guild['id']}", token=demo_token)
        check("a demo visitor can delete the guild", status == 204, f"got {status}")
        demo_token = demo_login()
        check(
            "a deleted guild comes back",
            demo_snapshot(demo_token) == clean,
            str(demo_snapshot(demo_token)),
        )

        # Giving the guild away, and the ways in and out that are closed
        guild = demo_guild(demo_token)
        _, rows = call("GET", f"/guilds/{guild['id']}/members", token=demo_token)
        cast = [row["user_id"] for row in rows if row["role"] == "member"]
        status, _ = call("POST", f"/guilds/{guild['id']}/invite-links", {}, token=demo_token)
        check("a demo visitor cannot make an invite link", status == 403, f"got {status}")
        status, _ = call(
            "POST", f"/guilds/{guild['id']}/transfer", {"user_id": cast[0]}, token=demo_token
        )
        check("a demo visitor can give the guild away", status == 200, f"got {status}")

        outside = register("demo_outside")
        _, outside_guild = call(
            "POST", "/guilds/", {"name": "Outside", "description": ""}, token=outside["token"]
        )
        _, outside_link = call(
            "POST", f"/guilds/{outside_guild['id']}/invite-links", {}, token=outside["token"]
        )
        status, _ = call("POST", f"/invites/{outside_link['code']}/accept", token=demo_token)
        check("a demo visitor cannot join someone else's guild", status == 403, f"got {status}")

        demo_token = demo_login()
        check(
            "a transferred guild comes back",
            demo_snapshot(demo_token) == clean,
            str(demo_snapshot(demo_token)),
        )


def reset_the_rest(w):
    print("== the demo forgets the rest of a visit too ==")
    demo_token = demo_login()
    if not demo_token:
        print("  SKIP  demo reset (DEMO_ENABLED is off)")
    else:

        def demo_contents():
            """What a visitor sees besides the guild's shape. Without ids, which may
            change, and without what only counts upwards."""
            guild = demo_guild(demo_token)
            _, profile = call("GET", f"/users/{guild['owner_id']}/profile", token=demo_token)
            _, friends = call("GET", "/friendship/friends/me", token=demo_token)
            _, requests = call("GET", "/friendship/friends/request/me", token=demo_token)
            _, log = call("GET", f"/guilds/{guild['id']}/audit-log", token=demo_token)
            _, guilds = call("GET", "/guilds/me", token=demo_token)
            _, channels = call("GET", "/channels/me", token=demo_token)
            _, states = call("GET", "/channels/me/read-states", token=demo_token)
            return {
                "profile": (profile["bio"], profile["avatar_url"]),
                "icon": guild["icon_url"],
                "friends": sorted(f["username"] for f in friends),
                "requests": len(requests),
                "audit log": log,
                "guilds": len(guilds),
                "channels": sorted((c["type"], c["name"] or "") for c in channels),
                "messages": sorted(
                    [
                        (m["sender_id"], m["content"])
                        for m in newest_page({"token": demo_token}, c["id"])
                    ]
                    for c in channels
                ),
                "unread": sorted(s["unread_count"] for s in states),
            }

        clean = demo_contents()
        guild = demo_guild(demo_token)
        _, friends = call("GET", "/friendship/friends/me", token=demo_token)
        _, requests = call("GET", "/friendship/friends/request/me", token=demo_token)
        _, channels = call("GET", "/channels/me", token=demo_token)
        written = [
            m["id"]
            for c in channels
            if c.get("guild_id") == guild["id"]
            for m in newest_page({"token": demo_token}, c["id"])
        ]
        visit = {
            "deletes a message": call("DELETE", f"/messages/{written[0]}", token=demo_token),
            "writes a bio": call("PATCH", "/users/me", {"bio": "was here"}, token=demo_token),
            "sets an avatar": upload("PUT", "/users/me/avatar", tiny_png(), demo_token),
            "sets the guild icon": upload(
                "PUT", f"/guilds/{guild['id']}/icon", tiny_png(), demo_token
            ),
            "accepts the request": call(
                "POST", f"/friendship/friends/request/{requests[0]['id']}/accept", token=demo_token
            ),
            "makes a group": call(
                "POST",
                "/channels/group",
                {"user_ids": [f["id"] for f in friends]},
                token=demo_token,
            ),
            "makes a guild": call(
                "POST", "/guilds/", {"name": "Mine", "description": ""}, token=demo_token
            ),
            "reads everything": [
                call("POST", f"/channels/{c['id']}/read", token=demo_token) for c in channels
            ][0],
        }
        for action, (status, body) in visit.items():
            check(f"a demo visitor {action}", status in (200, 201, 204), f"{status} {body}")
        changed = demo_contents()
        check(
            "the visit changed everything that is compared",
            all(changed[key] != clean[key] for key in clean),
            str([key for key in clean if changed[key] == clean[key]]),
        )
        demo_token = demo_login()
        after = demo_contents()
        check(
            "the next visitor finds none of it",
            after == clean,
            str({key: (after[key], clean[key]) for key in clean if after[key] != clean[key]}),
        )
