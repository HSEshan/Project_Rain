"""Making a guild, and getting in and out of one: invites, links, leaving, bans."""

from harness import call, check, join, psql, register, set_role


def create(w):
    print("== guilds ==")
    status, guild = call(
        "POST",
        "/guilds/",
        {"name": "Rainforest", "description": "smoke test guild"},
        token=w.alice["token"],
        expect=201,
    )
    w.guild_id = (guild or {}).get("id")
    check("guild created", bool(w.guild_id), str(guild))

    status, alice_channels = call("GET", "/channels/me", token=w.alice["token"], expect=200)
    default_channels = [c for c in alice_channels or [] if c.get("guild_id") == w.guild_id]
    check(
        "default text + voice channels created",
        sorted(c["name"] for c in default_channels) == ["general-text", "general-voice"],
        str(default_channels),
    )

    status, _ = call("GET", f"/guilds/{w.guild_id}", token=w.alice["token"], expect=200)
    check("member can read guild", status == 200, f"got {status}")
    status, _ = call("GET", f"/guilds/{w.guild_id}", token=w.carol["token"])
    check("non-member cannot read guild", status == 404, f"got {status}")
    status, _ = call("GET", f"/guilds/{w.guild_id}")
    check("anonymous cannot read guild", status == 401, f"got {status}")


def create_channels(w):
    print("== guild channel creation ==")
    status, new_channel = call(
        "POST",
        f"/channels/guild/{w.guild_id}",
        {"name": "announcements", "type": "guild_text"},
        token=w.alice["token"],
        expect=201,
    )
    check("admin creates guild channel", status == 201, str(new_channel))

    status, _ = call(
        "POST",
        f"/channels/guild/{w.guild_id}",
        {"name": "sneaky", "type": "guild_text"},
        token=w.carol["token"],
    )
    check("non-member cannot create guild channel", status == 404, f"got {status}")


def invite(w):
    print("== guild invite ==")
    status, invite = call(
        "POST",
        f"/guilds/{w.guild_id}/invite",
        {"user_id": w.bob["id"]},
        token=w.alice["token"],
        expect=201,
    )
    invite_id = (invite or {}).get("invite_id")
    check("invite created", bool(invite_id), str(invite))

    status, _ = call(
        "POST", f"/guilds/{w.guild_id}/invite", {"user_id": w.bob["id"]}, token=w.alice["token"]
    )
    check("duplicate invite rejected", status == 409, f"got {status}")

    # The invitee has to be able to find the invite after a reload, not only catch
    # the realtime event
    status, pending = call("GET", "/guilds/invites/me", token=w.bob["token"], expect=200)
    check(
        "invitee can list the pending invite",
        [i["invite_id"] for i in pending or []] == [invite_id]
        # carries the guild name so the list needs no second round trip
        and (pending or [{}])[0].get("guild_name") == "Rainforest",
        str(pending),
    )
    check(
        "pending invite names the inviter",
        (pending or [{}])[0].get("inviter_id") == w.alice["id"]
        and (pending or [{}])[0].get("inviter_username") == w.alice["username"],
        str(pending),
    )
    status, pending = call("GET", "/guilds/invites/me", token=w.carol["token"], expect=200)
    check("invites are per user", pending == [], str(pending))

    status, member = call(
        "POST",
        f"/guilds/{w.guild_id}/invites/{invite_id}/accept",
        token=w.bob["token"],
        expect=201,
    )
    check("invite accepted", status == 201, str(member))

    status, pending = call("GET", "/guilds/invites/me", token=w.bob["token"], expect=200)
    check("accepting clears the pending invite", pending == [], str(pending))

    status, bob_channels = call("GET", "/channels/me", token=w.bob["token"], expect=200)
    bob_guild_channels = sorted(
        c["name"] for c in bob_channels or [] if c.get("guild_id") == w.guild_id
    )
    check(
        "invitee joined all guild channels",
        bob_guild_channels == ["announcements", "general-text", "general-voice"],
        str(bob_guild_channels),
    )

    status, _ = call(
        "POST", f"/guilds/{w.guild_id}/invites/{invite_id}/accept", token=w.bob["token"]
    )
    check("invite is single use", status == 404, f"got {status}")

    # The UI invites by username — a person types a name, not a uuid
    status, by_name = call(
        "POST",
        f"/guilds/{w.guild_id}/invite",
        {"username": w.carol["username"]},
        token=w.alice["token"],
        expect=201,
    )
    check("invite by username", status == 201, str(by_name))

    status, body = call(
        "POST",
        f"/guilds/{w.guild_id}/invite",
        {"username": "no_such_user"},
        token=w.alice["token"],
    )
    check("invite to an unknown username is 404", status == 404, f"got {status}")

    status, body = call(
        "POST",
        f"/guilds/{w.guild_id}/invite",
        {"username": w.carol["username"], "user_id": w.carol["id"]},
        token=w.alice["token"],
    )
    check("invite must name the user exactly once", status == 422, f"got {status}")

    status, body = call("POST", f"/guilds/{w.guild_id}/invite", {}, token=w.alice["token"])
    check("invite with no target is rejected", status == 422, f"got {status}")


def decline_invite(w):
    print("== decline invite ==")
    # Carol is holding the invite created by username just above
    status, pending = call("GET", "/guilds/invites/me", token=w.carol["token"], expect=200)
    carol_invite_id = (pending or [{}])[0].get("invite_id")
    check("invitee sees the invite before declining", bool(carol_invite_id), str(pending))

    status, _ = call(
        "DELETE",
        f"/guilds/{w.guild_id}/invites/{carol_invite_id}",
        token=w.alice["token"],
    )
    check("only the recipient can decline an invite", status == 403, f"got {status}")

    status, _ = call(
        "DELETE",
        f"/guilds/{w.guild_id}/invites/{carol_invite_id}",
        token=w.carol["token"],
        expect=204,
    )
    check("invitee declined the invite", status == 204, f"got {status}")

    status, pending = call("GET", "/guilds/invites/me", token=w.carol["token"], expect=200)
    check("declining clears the pending invite", pending == [], str(pending))

    # Declining must not join the guild — that is the whole point of the button
    status, carol_guilds = call("GET", "/guilds/me", token=w.carol["token"], expect=200)
    check(
        "declining does not join the guild",
        not [g for g in carol_guilds or [] if g["id"] == w.guild_id],
        str(carol_guilds),
    )

    status, _ = call(
        "DELETE", f"/guilds/{w.guild_id}/invites/{carol_invite_id}", token=w.carol["token"]
    )
    check("declining a consumed invite is 404", status == 404, f"got {status}")

    status, _ = call(
        "POST",
        f"/guilds/{w.guild_id}/invites/{carol_invite_id}/accept",
        token=w.carol["token"],
    )
    check("a declined invite cannot be accepted", status == 404, f"got {status}")

    # Declining is not permanent — the guild can ask again
    status, reinvite = call(
        "POST",
        f"/guilds/{w.guild_id}/invite",
        {"user_id": w.carol["id"]},
        token=w.alice["token"],
        expect=201,
    )
    check("can be re-invited after declining", status == 201, f"got {status}")

    # `inviter_id` is nullable and was not backfilled, so the listing has to outer
    # join it. An inner join would hide every invite created before the column —
    # which is exactly the row shape this forces.
    if psql(
        "UPDATE guild_invites SET inviter_id = NULL WHERE invite_id = "
        f"'{(reinvite or {}).get('invite_id')}'"
    ):
        status, pending = call("GET", "/guilds/invites/me", token=w.carol["token"])
        check(
            "an invite with no inviter is still listed",
            [i["invite_id"] for i in pending or []] == [(reinvite or {}).get("invite_id")]
            and (pending or [{}])[0].get("inviter_username") is None,
            str(pending),
        )


def remove_member(w):
    print("== remove member ==")
    status, _ = call(
        "DELETE",
        f"/guilds/{w.guild_id}/members/{w.bob['id']}",
        token=w.alice["token"],
        expect=204,
    )
    check("admin removed member", status == 204, f"got {status}")

    status, bob_channels = call("GET", "/channels/me", token=w.bob["token"], expect=200)
    check(
        "removed member lost guild channels",
        not [c for c in bob_channels or [] if c.get("guild_id") == w.guild_id],
        str(bob_channels),
    )
    check(
        "removed member keeps dm channel",
        any(c["id"] == w.dm_channel_id for c in bob_channels or []),
        str(bob_channels),
    )


def leave_and_transfer(w):
    print("== leave and transfer ==")
    lt_owner, lt_heir, lt_member, lt_out = (
        register("lt_owner"),
        register("lt_heir"),
        register("lt_member"),
        register("lt_out"),
    )
    _, lt_guild = call(
        "POST", "/guilds/", {"name": "Heirloom", "description": ""}, token=lt_owner["token"]
    )
    lg = lt_guild["id"]
    join(lt_heir, lg, lt_owner)
    join(lt_member, lg, lt_owner)

    status, body = call("DELETE", f"/guilds/{lg}/members/me", token=lt_out["token"])
    check("a non-member cannot leave (404)", status == 404, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{lg}/members/me", token=lt_owner["token"])
    check("the owner cannot leave (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{lg}/members/me", token=lt_member["token"])
    check("a member can leave", status == 204, f"{status} {body}")
    _, left_channels = call("GET", "/channels/me", token=lt_member["token"])
    check(
        "leaving leaves the channels",
        not [c for c in left_channels or [] if c.get("guild_id") == lg],
        str(left_channels),
    )
    join(lt_member, lg, lt_owner)

    status, body = call(
        "POST", f"/guilds/{lg}/transfer", {"user_id": lt_member["id"]}, token=lt_heir["token"]
    )
    check("a member cannot transfer (403)", status == 403, f"{status} {body}")
    call(
        "PATCH", f"/guilds/{lg}/members/{lt_heir['id']}", {"role": "admin"}, token=lt_owner["token"]
    )
    status, body = call(
        "POST", f"/guilds/{lg}/transfer", {"user_id": lt_heir["id"]}, token=lt_heir["token"]
    )
    check("an admin cannot take the guild (403)", status == 403, f"{status} {body}")
    status, body = call(
        "POST", f"/guilds/{lg}/transfer", {"user_id": lt_out["id"]}, token=lt_owner["token"]
    )
    check("it cannot go to a non-member (404)", status == 404, f"{status} {body}")
    status, body = call(
        "POST", f"/guilds/{lg}/transfer", {"user_id": lt_owner["id"]}, token=lt_owner["token"]
    )
    check("it cannot go to its owner (400)", status == 400, f"{status} {body}")
    status, body = call(
        "POST", f"/guilds/{lg}/transfer", {"user_id": lt_member["id"]}, token=lt_owner["token"]
    )
    check(
        "the owner can transfer, even to a plain member",
        status == 200 and (body or {}).get("owner_id") == lt_member["id"],
        f"{status} {body}",
    )
    _, lg_rows = call("GET", f"/guilds/{lg}/members", token=lt_member["token"])
    lg_roles = {row["user_id"]: row["role"] for row in lg_rows or []}
    check(
        "the new owner holds the admin row, the old one keeps theirs",
        lg_roles.get(lt_member["id"]) == "admin" and lg_roles.get(lt_owner["id"]) == "admin",
        str(lg_roles),
    )
    status, body = call("DELETE", f"/guilds/{lg}", token=lt_owner["token"])
    check("the old owner can no longer delete it (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{lg}/members/{lt_owner['id']}", token=lt_member["token"]
    )
    check("the new owner outranks the old one", status == 204, f"{status} {body}")


def invite_links(w):
    print("== invite links ==")
    il_owner, il_member, il_a, il_b, il_c = (
        register("il_owner"),
        register("il_member"),
        register("il_a"),
        register("il_b"),
        register("il_c"),
    )
    _, il_guild = call(
        "POST", "/guilds/", {"name": "Open Door", "description": "come in"}, token=il_owner["token"]
    )
    ig = il_guild["id"]
    join(il_member, ig, il_owner)

    status, link = call("POST", f"/guilds/{ig}/invite-links", {}, token=il_owner["token"])
    check(
        "a link can be created",
        status == 201 and len((link or {}).get("code", "")) >= 16,
        f"{status} {link}",
    )
    code = (link or {}).get("code")
    check(
        "with no expiry and no limit by default",
        link.get("expires_at") is None and link.get("max_uses") is None,
    )
    status, body = call("POST", f"/guilds/{ig}/invite-links", {}, token=il_a["token"])
    check("a non-member cannot make one (404)", status == 404, f"{status} {body}")
    status, body = call(
        "POST", f"/guilds/{ig}/invite-links", {"max_uses": 0}, token=il_owner["token"]
    )
    check("a limit of zero is a 422", status == 422, f"{status} {body}")

    status, preview = call("GET", f"/invites/{code}")
    check(
        "the preview needs no account",
        status == 200
        and preview
        == {
            "guild_name": "Open Door",
            "guild_description": "come in",
            "icon_url": None,
            "member_count": 2,
        },
        f"{status} {preview}",
    )
    status, body = call("GET", "/invites/not-a-real-code")
    check("an unknown code is a 404", status == 404, f"{status} {body}")
    status, body = call("POST", f"/invites/{code}/accept")
    check("accepting needs an account (401)", status == 401, f"{status} {body}")

    status, body = call("POST", f"/invites/{code}/accept", token=il_a["token"])
    check(
        "anyone with the link can join",
        status == 200 and body == {"guild_id": ig, "already_member": False},
        f"{status} {body}",
    )
    _, il_channels = call("GET", "/channels/me", token=il_a["token"])
    check(
        "joining by link joins the channels",
        len([c for c in il_channels or [] if c.get("guild_id") == ig]) == 2,
        str(il_channels),
    )
    _, il_rows = call("GET", f"/guilds/{ig}/members", token=il_owner["token"])
    check(
        "they join as a plain member",
        {r["user_id"]: r["role"] for r in il_rows or []}.get(il_a["id"]) == "member",
        str(il_rows),
    )

    _, one_use = call(
        "POST", f"/guilds/{ig}/invite-links", {"max_uses": 1}, token=il_owner["token"]
    )
    status, body = call("POST", f"/invites/{one_use['code']}/accept", token=il_a["token"])
    check(
        "someone already in the guild is sent there without spending a use",
        status == 200 and (body or {}).get("already_member") is True,
        f"{status} {body}",
    )
    status, body = call("POST", f"/invites/{one_use['code']}/accept", token=il_b["token"])
    check("a one-use link works once", status == 200, f"{status} {body}")
    status, body = call("POST", f"/invites/{one_use['code']}/accept", token=il_c["token"])
    check("and not twice", status == 404, f"{status} {body}")
    status, body = call("GET", f"/invites/{one_use['code']}")
    check("a used-up link has no preview", status == 404, f"{status} {body}")

    _, expiring = call(
        "POST", f"/guilds/{ig}/invite-links", {"expires_in_hours": 1}, token=il_owner["token"]
    )
    check("an expiring link says when", bool(expiring.get("expires_at")), str(expiring))
    psql(
        f"UPDATE guild_invite_links SET expires_at = now() - interval '1 minute' WHERE code = '{expiring['code']}'"
    )
    status, body = call("POST", f"/invites/{expiring['code']}/accept", token=il_c["token"])
    check("an expired link is refused", status == 404, f"{status} {body}")

    # A pending personal invite would otherwise be left to fail when accepted
    _, personal = call(
        "POST", f"/guilds/{ig}/invite", {"user_id": il_c["id"]}, token=il_owner["token"]
    )
    _, third = call("POST", f"/guilds/{ig}/invite-links", {}, token=il_member["token"])
    status, body = call("POST", f"/invites/{third['code']}/accept", token=il_c["token"])
    check("a plain member's link works", status == 200, f"{status} {body}")
    _, pending = call("GET", "/guilds/invites/me", token=il_c["token"])
    check("joining by link uses up a pending invite", pending == [], str(pending))

    _, member_links = call("GET", f"/guilds/{ig}/invite-links", token=il_member["token"])
    check(
        "a member lists only their own links",
        [link["code"] for link in member_links or []] == [third["code"]],
        str(member_links),
    )
    _, owner_links = call("GET", f"/guilds/{ig}/invite-links", token=il_owner["token"])
    check(
        "an admin lists them all, and only live ones",
        code in [link["code"] for link in owner_links or []]
        and third["code"] in [link["code"] for link in owner_links or []]
        and one_use["code"] not in [link["code"] for link in owner_links or []]
        and expiring["code"] not in [link["code"] for link in owner_links or []],
        str(owner_links),
    )
    status, body = call("DELETE", f"/guilds/{ig}/invite-links/{code}", token=il_member["token"])
    check("a member cannot revoke someone else's link (403)", status == 403, f"{status} {body}")
    status, body = call(
        "DELETE", f"/guilds/{ig}/invite-links/{third['code']}", token=il_member["token"]
    )
    check("a member can revoke their own", status == 204, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{ig}/invite-links/{code}", token=il_owner["token"])
    check("an admin can revoke anyone's", status == 204, f"{status} {body}")
    status, body = call("GET", f"/invites/{code}")
    check("a revoked link stops working", status == 404, f"{status} {body}")

    _, parting = call("POST", f"/guilds/{ig}/invite-links", {}, token=il_a["token"])
    status, _ = call("DELETE", f"/guilds/{ig}/members/{il_a['id']}", token=il_owner["token"])
    status, body = call("POST", f"/invites/{parting['code']}/accept", token=il_a["token"])
    check("removing someone ends the links they made", status == 404, f"{status} {body}")


def bans(w):
    print("== bans ==")
    bn_owner, bn_mod, bn_admin, bn_member, bn_troll = (
        register("bn_owner"),
        register("bn_mod"),
        register("bn_admin"),
        register("bn_member"),
        register("bn_troll"),
    )
    _, bn_guild = call(
        "POST", "/guilds/", {"name": "Bans", "description": ""}, token=bn_owner["token"]
    )
    bg = bn_guild["id"]
    for person in (bn_mod, bn_admin, bn_member, bn_troll):
        join(person, bg, bn_owner)
    set_role(bn_owner, bn_mod, "moderator", bg)
    set_role(bn_owner, bn_admin, "admin", bg)
    _, bn_link = call("POST", f"/guilds/{bg}/invite-links", {}, token=bn_owner["token"])

    status, body = call("POST", f"/guilds/{bg}/bans/{bn_troll['id']}", token=bn_member["token"])
    check("a member cannot ban (403)", status == 403, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{bn_admin['id']}", token=bn_mod["token"])
    check("a moderator cannot ban an admin (403)", status == 403, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{bn_owner['id']}", token=bn_admin["token"])
    check("an admin cannot ban the owner (403)", status == 403, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{bn_mod['id']}", token=bn_mod["token"])
    check("nobody can ban themselves (403)", status == 403, f"{status} {body}")
    # Leaving is no way to dodge a ban (authz review 2026-12-09 M1): someone who
    # already left can be banned, and then cannot come back through a live link.
    bn_leaver = register("bn_leaver")
    join(bn_leaver, bg, bn_owner)
    status, body = call("DELETE", f"/guilds/{bg}/members/me", token=bn_leaver["token"])
    check("a member can leave", status in (200, 204), f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{bn_leaver['id']}", token=bn_mod["token"])
    check("someone who left can still be banned", status == 204, f"{status} {body}")
    status, body = call("POST", f"/invites/{bn_link['code']}/accept", token=bn_leaver["token"])
    check("and cannot come back by link (403)", status == 403, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{bn_leaver['id']}", token=bn_mod["token"])
    check("banning twice is a no-op (204)", status == 204, f"{status} {body}")
    status, body = call(
        "POST", f"/guilds/{bg}/bans/00000000-0000-4000-8000-000000000000", token=bn_owner["token"]
    )
    check("an id that is no account answers like a ban (204)", status == 204, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/not-a-uuid", token=bn_owner["token"])
    check("a malformed id is a 422", status == 422, f"{status} {body}")
    status, body = call("POST", f"/guilds/{bg}/bans/{w.outsider['id']}", token=bn_member["token"])
    check("banning a non-member still needs KICK (403)", status == 403, f"{status} {body}")
    # Lifted again, so the ban list below holds only the troll
    call("DELETE", f"/guilds/{bg}/bans/{bn_leaver['id']}", token=bn_owner["token"])

    status, body = call("POST", f"/guilds/{bg}/bans/{bn_troll['id']}", token=bn_mod["token"])
    check("a moderator can ban a member", status == 204, f"{status} {body}")
    _, troll_guilds = call("GET", "/guilds/me", token=bn_troll["token"])
    check("banning removes them", troll_guilds == [], str(troll_guilds))

    status, body = call("POST", f"/invites/{bn_link['code']}/accept", token=bn_troll["token"])
    check("a banned user cannot use a link (403)", status == 403, f"{status} {body}")
    _, live = call("GET", f"/guilds/{bg}/invite-links", token=bn_owner["token"])
    check("and the refusal does not spend a use", live[0]["uses"] == 0, str(live))
    status, body = call(
        "POST", f"/guilds/{bg}/invite", {"user_id": bn_troll["id"]}, token=bn_owner["token"]
    )
    check("a banned user cannot be invited (403)", status == 403, f"{status} {body}")

    status, body = call("GET", f"/guilds/{bg}/bans", token=bn_member["token"])
    check("a member cannot read the ban list (403)", status == 403, f"{status} {body}")
    status, bans = call("GET", f"/guilds/{bg}/bans", token=bn_mod["token"])
    check(
        "a moderator can, with names",
        status == 200 and [b["username"] for b in bans or []] == [bn_troll["username"]],
        f"{status} {bans}",
    )
    status, body = call("DELETE", f"/guilds/{bg}/bans/{bn_troll['id']}", token=bn_member["token"])
    check("a member cannot lift a ban (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{bg}/bans/{bn_troll['id']}", token=bn_mod["token"])
    check("a ban can be lifted", status == 204, f"{status} {body}")
    status, body = call("DELETE", f"/guilds/{bg}/bans/{bn_troll['id']}", token=bn_mod["token"])
    check("lifting it twice is a 404", status == 404, f"{status} {body}")
    _, troll_guilds = call("GET", "/guilds/me", token=bn_troll["token"])
    check("lifting a ban does not bring them back", troll_guilds == [], str(troll_guilds))
    status, body = call("POST", f"/invites/{bn_link['code']}/accept", token=bn_troll["token"])
    check("but they can come back by invite", status == 200, f"{status} {body}")

    status, body = call("GET", f"/guilds/{bg}/audit-log", token=bn_mod["token"])
    check("a moderator cannot read the audit log (403)", status == 403, f"{status} {body}")
    status, log = call("GET", f"/guilds/{bg}/audit-log", token=bn_owner["token"])
    check(
        "the audit log says who banned whom, once each, newest first",
        status == 200
        and [
            (e["action"], e["actor_username"], e["target_username"])
            for e in log or []
            if e["action"] in ("member_banned", "ban_lifted")
        ]
        == [
            ("ban_lifted", bn_mod["username"], bn_troll["username"]),
            ("member_banned", bn_mod["username"], bn_troll["username"]),
            ("ban_lifted", bn_owner["username"], bn_leaver["username"]),
            ("member_banned", bn_mod["username"], bn_leaver["username"]),
        ],
        f"{status} {log}",
    )
