"""What each role in a guild may do."""

from harness import call, check, insert_messages, join, one_message, register, roster, set_role


def change_roles(w):
    print("== guild roles ==")
    # Fresh users and a fresh guild: this section kicks, demotes and deletes.
    w.owner = register("gr_owner")
    w.admin = register("gr_admin")
    w.admin2 = register("gr_admin2")
    w.mod = register("gr_mod")
    w.member = register("gr_member")
    w.outsider = register("gr_out")

    status, roles_guild = call(
        "POST", "/guilds/", {"name": "Roles", "description": "roles"}, token=w.owner["token"]
    )
    w.roles_guild_id = roles_guild["id"]
    for person in (w.admin, w.admin2, w.mod, w.member):
        join(person, w.roles_guild_id, w.owner)

    status, body = set_role(w.member, w.mod, "moderator", w.roles_guild_id)
    check("a member cannot change roles (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.outsider, w.mod, "moderator", w.roles_guild_id)
    check("a non-member cannot change roles (404)", status == 404, f"{status} {body}")

    status, body = set_role(w.owner, w.admin, "admin", w.roles_guild_id)
    check(
        "the owner can make an admin",
        status == 200 and (body or {}).get("role") == "admin",
        f"{status} {body}",
    )
    status, body = set_role(w.admin, w.mod, "moderator", w.roles_guild_id)
    check(
        "an admin can make a moderator",
        status == 200 and (body or {}).get("role") == "moderator",
        f"{status} {body}",
    )
    status, body = set_role(w.admin, w.admin2, "admin", w.roles_guild_id)
    check("an admin can make another admin", status == 200, f"{status} {body}")

    status, body = set_role(w.mod, w.member, "moderator", w.roles_guild_id)
    check("a moderator cannot change roles (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.admin, w.admin, "member", w.roles_guild_id)
    check("nobody can change their own role (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.member, w.member, "admin", w.roles_guild_id)
    check("a member cannot promote themselves (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.admin, w.admin2, "member", w.roles_guild_id)
    check("an admin cannot demote an equal (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.admin, w.owner, "member", w.roles_guild_id)
    check("an admin cannot demote the owner (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.owner, w.owner, "member", w.roles_guild_id)
    check("the owner cannot demote themselves (403)", status == 403, f"{status} {body}")
    status, body = set_role(w.owner, w.outsider, "member", w.roles_guild_id)
    check("a role for a non-member is a 404", status == 404, f"{status} {body}")
    status, body = set_role(w.owner, w.member, "superuser", w.roles_guild_id)
    check("an unknown role is a 422", status == 422, f"{status} {body}")

    rows = roster(w.roles_guild_id, w.owner)
    check(
        "refused role changes changed nothing",
        rows.get(w.owner["id"]) == "admin"
        and rows.get(w.admin["id"]) == "admin"
        and rows.get(w.admin2["id"]) == "admin"
        and rows.get(w.mod["id"]) == "moderator"
        and rows.get(w.member["id"]) == "member",
        str(rows),
    )
    status, rows = call("GET", f"/guilds/{w.roles_guild_id}/members", token=w.member["token"])
    check(
        "the member list is allowlisted",
        status == 200
        and set((rows or [{}])[0]) == {"guild_id", "user_id", "status", "role", "below_me"},
        str((rows or [{}])[0]),
    )


def update_guild(w):
    print("== guild update ==")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "Nope"}, token=w.member["token"]
    )
    check("a member cannot rename the guild (403)", status == 403, f"{status} {body}")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "Nope"}, token=w.mod["token"]
    )
    check("a moderator cannot rename the guild (403)", status == 403, f"{status} {body}")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "Nope"}, token=w.outsider["token"]
    )
    check("a non-member cannot rename the guild (404)", status == 404, f"{status} {body}")

    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "  Renamed  "}, token=w.admin["token"]
    )
    check(
        "an admin can rename, and the name is trimmed",
        status == 200 and (body or {}).get("name") == "Renamed",
        f"{status} {body}",
    )
    check(
        "a rename leaves the description alone",
        (body or {}).get("description") == "roles",
        str(body),
    )
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"description": "changed"}, token=w.owner["token"]
    )
    check(
        "a description edit leaves the name alone",
        status == 200
        and (body or {}).get("name") == "Renamed"
        and (body or {}).get("description") == "changed",
        f"{status} {body}",
    )
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "   "}, token=w.owner["token"]
    )
    check("a blank name is a 422", status == 422, f"{status} {body}")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": None}, token=w.owner["token"]
    )
    check("a null name is a 422", status == 422, f"{status} {body}")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"name": "x" * 101}, token=w.owner["token"]
    )
    check("an over-long name is a 422", status == 422, f"{status} {body}")
    status, body = call(
        "PATCH", f"/guilds/{w.roles_guild_id}", {"description": "x" * 301}, token=w.owner["token"]
    )
    check("an over-long description is a 422", status == 422, f"{status} {body}")
    status, body = call(
        "POST", "/guilds/", {"name": " ", "description": ""}, token=w.owner["token"]
    )
    check("a guild cannot be created with a blank name", status == 422, f"{status} {body}")


def delete_channel(w):
    print("== guild channel delete ==")
    status, doomed = call(
        "POST",
        f"/channels/guild/{w.roles_guild_id}",
        {"name": "doomed", "type": "guild_text"},
        token=w.admin["token"],
    )
    check("an admin can create a channel", status == 201, str(doomed))
    status, body = call(
        "POST",
        f"/channels/guild/{w.roles_guild_id}",
        {"name": "nope", "type": "guild_text"},
        token=w.mod["token"],
    )
    check("a moderator cannot create a channel (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/channels/{doomed['id']}", token=w.member["token"])
    check("a member cannot delete a channel (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/channels/{doomed['id']}", token=w.mod["token"])
    check("a moderator cannot delete a channel (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/channels/{doomed['id']}", token=w.outsider["token"])
    check("a non-member cannot delete a channel (404)", status == 404, f"{status} {body}")
    check(
        "a channel with a message in it can be deleted",
        insert_messages(doomed["id"], w.owner["id"], one_message("bye")),
    )
    status, body = call("DELETE", f"/channels/{doomed['id']}", token=w.admin["token"])
    check("an admin can delete a channel", status == 204, f"{status} {body}")
    status, body = call("DELETE", f"/channels/{doomed['id']}", token=w.admin["token"])
    check("deleting it twice is a 404", status == 404, f"{status} {body}")
    _, member_channels = call("GET", "/channels/me", token=w.member["token"])
    check(
        "a deleted channel leaves its members' lists",
        doomed["id"] not in [c["id"] for c in member_channels or []],
        str(member_channels),
    )
    status, body = call("DELETE", f"/channels/{w.dm_channel_id}", token=w.alice["token"])
    check("a DM cannot be deleted (403)", status == 403, f"{status} {body}")


def voice_roster_of_a_closed_channel(w):
    print("== who is in a channel you are not in ==")
    status, seen = call(
        "POST", "/channels/bulk/participants", [w.dm_channel_id], token=w.outsider["token"]
    )
    check(
        "a stranger cannot read a DM's participants",
        status == 200 and seen == {},
        f"{status} {seen}",
    )
    status, seen = call(
        "POST", "/channels/bulk/participants", [w.dm_channel_id], token=w.alice["token"]
    )
    check(
        "a member still can",
        status == 200 and bool((seen or {}).get(w.dm_channel_id)),
        f"{status} {seen}",
    )


def own_permissions(w):
    print("== each member is told what they may do ==")
    for person, expected in (
        (w.owner, {"delete_guild", "transfer_ownership", "manage_guild", "kick", "invite"}),
        (w.admin, {"manage_guild", "kick", "invite"}),
        (w.mod, {"kick", "invite"}),
        (w.member, {"invite"}),
    ):
        _, seen = call("GET", f"/guilds/{w.roles_guild_id}", token=person["token"])
        told = set((seen or {}).get("my_permissions") or [])
        check(
            f"{person['username'].rsplit('_', 1)[0]} sees their own permissions",
            told & {"delete_guild", "transfer_ownership", "manage_guild", "kick", "invite"}
            == expected,
            str(seen),
        )


def kick_by_rank(w):
    print("== kick by rank ==")
    victim = register("gr_victim")
    join(victim, w.roles_guild_id, w.owner)
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{victim['id']}", token=w.member["token"]
    )
    check("a member cannot remove anyone (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{w.admin['id']}", token=w.mod["token"]
    )
    check("a moderator cannot remove an admin (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{w.owner['id']}", token=w.admin["token"]
    )
    check("an admin cannot remove the owner (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{w.admin2['id']}", token=w.admin["token"]
    )
    check("an admin cannot remove an equal (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{w.owner['id']}", token=w.owner["token"]
    )
    check("the owner cannot remove themselves (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{victim['id']}", token=w.mod["token"]
    )
    check("a moderator can remove a member", status == 204, f"{status} {body}")
    check(
        "the removed member is gone",
        victim["id"] not in roster(w.roles_guild_id, w.owner),
        str(roster(w.roles_guild_id, w.owner)),
    )
    status, body = call(
        "DELETE", f"/guilds/{w.roles_guild_id}/members/{w.outsider['id']}", token=w.owner["token"]
    )
    check("removing a non-member is a 404", status == 404, f"{status} {body}")


def delete_guild(w):
    print("== guild delete ==")
    status, body = call("DELETE", f"/guilds/{w.roles_guild_id}", token=w.admin["token"])
    check("an admin cannot delete the guild (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{w.roles_guild_id}", token=w.outsider["token"])
    check("a non-member cannot delete the guild (404)", status == 404, f"{status} {body}")

    _, rg_channels = call("GET", "/channels/me", token=w.member["token"])
    rg_channel_ids = [c["id"] for c in rg_channels or [] if c.get("guild_id") == w.roles_guild_id]
    check("the guild still has channels to delete", len(rg_channel_ids) == 2, str(rg_channel_ids))
    check(
        "a guild with a message in it can be deleted",
        insert_messages(rg_channel_ids[0], w.owner["id"], one_message("bye")),
    )
    call(
        "POST",
        f"/guilds/{w.roles_guild_id}/invite",
        {"user_id": w.outsider["id"]},
        token=w.owner["token"],
        expect=201,
    )
    status, body = call("DELETE", f"/guilds/{w.roles_guild_id}", token=w.owner["token"])
    check("the owner can delete the guild", status == 204, f"{status} {body}")
    status, body = call("GET", f"/guilds/{w.roles_guild_id}", token=w.owner["token"])
    check("the deleted guild is gone", status == 404, f"{status} {body}")
    _, member_channels = call("GET", "/channels/me", token=w.member["token"])
    check(
        "its channels leave every member's list",
        not [c for c in member_channels or [] if c.get("guild_id") == w.roles_guild_id],
        str(member_channels),
    )
    _, member_guilds = call("GET", "/guilds/me", token=w.member["token"])
    check("it leaves every member's guild list", member_guilds == [], str(member_guilds))
    _, pending = call("GET", "/guilds/invites/me", token=w.outsider["token"])
    check("a pending invite goes with it", pending == [], str(pending))
