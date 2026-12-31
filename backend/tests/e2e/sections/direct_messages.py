"""Friends, direct messages, group DMs and their calls."""

from harness import call, check


def friend_requests(w):
    print("== friend requests ==")
    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.bob['username']}",
        token=w.alice["token"],
        expect=201,
    )
    check("alice -> bob request created", status == 201)

    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.bob['username']}",
        token=w.alice["token"],
    )
    check("duplicate request rejected", status == 409, f"got {status}")

    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.alice['username']}",
        token=w.bob["token"],
    )
    check("reverse duplicate rejected", status == 409, f"got {status}")

    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.alice['username']}",
        token=w.alice["token"],
    )
    check("self request rejected", status == 409, f"got {status}")

    status, bob_requests = call(
        "GET", "/friendship/friends/request/me", token=w.bob["token"], expect=200
    )
    check("bob sees one request", len(bob_requests or []) == 1, str(bob_requests))

    status, accepted = call(
        "POST",
        f"/friendship/friends/request/{bob_requests[0]['id']}/accept",
        token=w.bob["token"],
        expect=200,
    )
    check(
        "accept returns friend_id + dm_channel_id",
        isinstance(accepted, dict)
        and accepted.get("friend_id") == w.alice["id"]
        and "dm_channel_id" in accepted,
        str(accepted),
    )
    w.dm_channel_id = (accepted or {}).get("dm_channel_id")

    status, alice_channels = call("GET", "/channels/me", token=w.alice["token"], expect=200)
    check(
        "dm channel visible to alice",
        any(c["id"] == w.dm_channel_id for c in alice_channels or []),
        str(alice_channels),
    )

    status, friends = call("GET", "/friendship/friends/me", token=w.bob["token"], expect=200)
    check("bob has one friend", len(friends or []) == 1, str(friends))


def membership(w):
    print("== channel membership authz ==")
    status, _ = call("GET", f"/channels/{w.dm_channel_id}", token=w.alice["token"], expect=200)
    check("member can read channel", status == 200, f"got {status}")
    status, _ = call("GET", f"/channels/{w.dm_channel_id}", token=w.carol["token"])
    check("non-member cannot read channel", status == 404, f"got {status}")


def group_dms(w):
    print("== group dms ==")
    # alice is friends with bob already; carol has to be a friend too, because you
    # can only put your own friends in a group.
    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.carol['username']}",
        token=w.alice["token"],
        expect=201,
    )
    status, carol_requests = call(
        "GET", "/friendship/friends/request/me", token=w.carol["token"], expect=200
    )
    call(
        "POST",
        f"/friendship/friends/request/{carol_requests[0]['id']}/accept",
        token=w.carol["token"],
        expect=200,
    )

    status, group = call(
        "POST",
        "/channels/group",
        {"user_ids": [w.bob["id"], w.carol["id"]], "name": "Smoke crew"},
        token=w.alice["token"],
        expect=201,
    )
    group_id = (group or {}).get("id")
    check("group dm created", status == 201, str(group))
    check("group dm has its own type", (group or {}).get("type") == "group_dm", str(group))
    check("the creator owns it", (group or {}).get("owner_id") == w.alice["id"], str(group))

    status, members = call("GET", f"/channels/{group_id}/members", token=w.bob["token"])
    member_ids = [m["user_id"] for m in (members or {}).get("members", [])]
    check(
        "everyone is in it",
        sorted(member_ids) == sorted([w.alice["id"], w.bob["id"], w.carol["id"]]),
        str(members),
    )
    check(
        "exactly one owner, and it is the creator",
        [m["user_id"] for m in (members or {}).get("members", []) if m["is_owner"]]
        == [w.alice["id"]],
        str(members),
    )

    status, carol_channels = call("GET", "/channels/me", token=w.carol["token"], expect=200)
    check(
        "a group dm shows up in its members' channels",
        any(c["id"] == group_id for c in carol_channels or []),
        str(carol_channels),
    )

    # The rule that keeps a group DM from being a way to corner strangers
    status, body = call(
        "POST",
        "/channels/group",
        {"user_ids": [w.dave["id"], w.bob["id"]]},
        token=w.alice["token"],
    )
    check("cannot open a group with a non-friend", status == 403, f"got {status} {body}")
    status, _ = call("POST", "/channels/group", {"user_ids": [w.bob["id"]]}, token=w.alice["token"])
    check("a group needs more than one other person", status == 422, f"got {status}")
    status, _ = call(
        "POST", "/channels/group", {"user_ids": [w.bob["id"], w.bob["id"]]}, token=w.alice["token"]
    )
    check("the same person twice is rejected", status == 422, f"got {status}")
    status, _ = call(
        "POST",
        "/channels/group",
        {"user_ids": [w.bob["id"], w.alice["id"]]},
        token=w.alice["token"],
    )
    check("you are already in your own group", status == 400, f"got {status}")

    status, body = call(
        "POST", f"/channels/{group_id}/members", {"user_id": w.dave["id"]}, token=w.alice["token"]
    )
    check("cannot add a non-friend later either", status == 403, f"got {status} {body}")

    # ...but anyone in the group may add one of *their* friends
    status, _ = call(
        "POST",
        f"/friendship/friends/request?to_username={w.dave['username']}",
        token=w.bob["token"],
        expect=201,
    )
    status, dave_requests = call(
        "GET", "/friendship/friends/request/me", token=w.dave["token"], expect=200
    )
    call(
        "POST",
        f"/friendship/friends/request/{dave_requests[0]['id']}/accept",
        token=w.dave["token"],
        expect=200,
    )
    status, roster = call(
        "POST", f"/channels/{group_id}/members", {"user_id": w.dave["id"]}, token=w.bob["token"]
    )
    check("any member can add their own friend", status == 201, f"got {status} {roster}")
    check("the new roster comes back", len((roster or {}).get("members", [])) == 4, str(roster))

    status, _ = call(
        "POST", f"/channels/{group_id}/members", {"user_id": w.dave["id"]}, token=w.bob["token"]
    )
    check("adding someone twice is 409", status == 409, f"got {status}")

    status, renamed = call(
        "PATCH", f"/channels/{group_id}", {"name": "Renamed crew"}, token=w.carol["token"]
    )
    check(
        "any member can rename the group",
        status == 200 and (renamed or {}).get("name") == "Renamed crew",
        f"{status} {renamed}",
    )

    # None of this applies to a two-person DM, which has no roster to manage
    status, _ = call(
        "PATCH", f"/channels/{w.dm_channel_id}", {"name": "no"}, token=w.alice["token"]
    )
    check("a two-person dm cannot be renamed", status == 403, f"got {status}")
    status, _ = call("DELETE", f"/channels/{w.dm_channel_id}/members/me", token=w.alice["token"])
    check("a two-person dm cannot be left", status == 403, f"got {status}")

    status, _ = call(
        "DELETE", f"/channels/{group_id}/members/me", token=w.alice["token"], expect=204
    )
    check("the owner can leave", status == 204, f"got {status}")
    status, members = call("GET", f"/channels/{group_id}/members", token=w.bob["token"])
    check(
        "ownership moves to the longest-standing member left",
        [m["user_id"] for m in (members or {}).get("members", []) if m["is_owner"]]
        == [w.bob["id"]],
        str(members),
    )
    status, _ = call("GET", f"/channels/{group_id}/members", token=w.alice["token"])
    check("leaving takes your access with it", status == 404, f"got {status}")

    for departing in (w.bob, w.carol, w.dave):
        call("DELETE", f"/channels/{group_id}/members/me", token=departing["token"])
    status, _ = call("GET", f"/channels/{group_id}", token=w.bob["token"])
    check("the last one out deletes the group", status == 404, f"got {status}")


def calls(w):
    print("== dm calls ==")
    status, session = call(
        "POST", f"/channels/{w.dm_channel_id}/voice/join", token=w.alice["token"]
    )
    check("a dm accepts a call", status == 200 and bool((session or {}).get("token")), str(status))
    check(
        "the call room is the dm channel",
        (session or {}).get("room") == w.dm_channel_id,
        str(session)[:120],
    )

    status, callable_group = call(
        "POST",
        "/channels/group",
        {"user_ids": [w.bob["id"], w.carol["id"]]},
        token=w.alice["token"],
        expect=201,
    )
    status, session = call(
        "POST",
        f"/channels/{(callable_group or {}).get('id')}/voice/join",
        token=w.carol["token"],
    )
    check(
        "a group dm accepts a call",
        status == 200 and bool((session or {}).get("token")),
        str(status),
    )

    status, roster = call(
        "GET", f"/channels/{w.dm_channel_id}/voice/participants", token=w.bob["token"]
    )
    check("the other side can read the call roster", status == 200, str(roster))

    status, _ = call("POST", f"/channels/{w.dm_channel_id}/voice/join", token=w.dave["token"])
    check("a non-member cannot call", status == 404, f"got {status}")
