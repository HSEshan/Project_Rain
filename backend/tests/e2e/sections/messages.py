"""Editing, deleting and reading messages, and what counts as unread."""

import uuid

from harness import (
    call,
    check,
    insert_messages,
    join,
    newest_page,
    one_message,
    psql,
    register,
    set_role,
)


def seed_message(w, author, text="hello", channel=None):
    message_id = str(uuid.uuid4())
    insert_messages(channel or w.edits_channel_id, author["id"], one_message(text, message_id))
    return message_id


def in_history(w, message_id, reader, channel=None):
    return next(
        (m for m in newest_page(reader, channel or w.edits_channel_id) if m["id"] == message_id),
        None,
    )


def walk_history(reader, channel, limit):
    """Every page, newest first, until the start. (ids oldest first, page sizes, status)"""
    pages, cursor, status = [], None, 200
    while status == 200 and len(pages) < 200:
        query = f"?limit={limit}" + (f"&before={cursor}" if cursor else "")
        status, body = call("GET", f"/channels/{channel}/messages{query}", token=reader["token"])
        pages.append([(m["id"], m["content"]) for m in (body or {}).get("messages", [])])
        cursor = (body or {}).get("next_cursor")
        if not cursor:
            break
    return [row for page in reversed(pages) for row in page], [len(p) for p in pages], status


def edit_and_delete(w):
    print("== message edit and delete ==")
    w.me_owner, w.me_admin, w.me_mod, w.me_mod2, w.me_member, w.me_out = (
        register("me_owner"),
        register("me_admin"),
        register("me_mod"),
        register("me_mod2"),
        register("me_member"),
        register("me_out"),
    )
    _, me_guild = call(
        "POST", "/guilds/", {"name": "Edits", "description": ""}, token=w.me_owner["token"]
    )
    w.edits_guild_id = me_guild["id"]
    for person in (w.me_admin, w.me_mod, w.me_mod2, w.me_member):
        join(person, w.edits_guild_id, w.me_owner)
    set_role(w.me_owner, w.me_admin, "admin", w.edits_guild_id)
    set_role(w.me_owner, w.me_mod, "moderator", w.edits_guild_id)
    set_role(w.me_owner, w.me_mod2, "moderator", w.edits_guild_id)
    _, me_channels = call("GET", "/channels/me", token=w.me_owner["token"])
    w.edits_channel_id = [
        c
        for c in me_channels
        if c.get("guild_id") == w.edits_guild_id and c["type"] == "guild_text"
    ][0]["id"]


def history_pages(w):
    print("== message history pages ==")
    # 120 rows a second apart, plus 3 stamped the same instant so a page boundary
    # can fall inside a tie. One statement; the e2e suite already writes the dev DB.
    insert_messages(
        w.edits_channel_id,
        w.me_member["id"],
        "SELECT gen_random_uuid() AS id, 'page ' || i AS content, "
        "timestamptz '2020-01-01' + i * interval '1 second' AS created_at "
        "FROM generate_series(1, 120) i "
        "UNION ALL SELECT gen_random_uuid(), 'tie ' || i, timestamptz '2020-01-01' "
        "FROM generate_series(1, 3) i",
    )
    walked, sizes, page_status = walk_history(w.me_member, w.edits_channel_id, 50)
    fixture = [content for _, content in walked if content.startswith(("page ", "tie "))]
    check(
        "history pages walk the whole channel, each message exactly once, in order",
        page_status == 200
        and len({mid for mid, _ in walked}) == len(walked)
        and sorted(fixture[:3]) == ["tie 1", "tie 2", "tie 3"]
        and fixture[3:] == [f"page {i}" for i in range(1, 121)],
        f"{page_status} pages={sizes} walked={len(walked)} fixture={len(fixture)}",
    )
    small, _, _ = walk_history(w.me_member, w.edits_channel_id, 7)
    check(
        "a different page size walks the same history",
        small == walked,
        f"{len(small)} vs {len(walked)}",
    )
    check("every page but the last is full", all(n == 50 for n in sizes[:-1]), str(sizes))
    status, _ = call("GET", f"/channels/{w.edits_channel_id}/messages", token=w.me_out["token"])
    check("a non-member's history page is 404", status == 404, str(status))
    status, _ = call(
        "GET",
        f"/channels/{w.edits_channel_id}/messages?before=bm90IGEgY3Vyc29y",
        token=w.me_member["token"],
    )
    check("a forged cursor is 400", status == 400, str(status))
    status, _ = call(
        "GET", f"/channels/{w.edits_channel_id}/messages?limit=101", token=w.me_member["token"]
    )
    check("a page over 100 is 422", status == 422, str(status))
    status, _ = call("GET", "/channels/not-a-uuid/messages", token=w.me_member["token"])
    check("a malformed channel id is 422", status == 422, str(status))
    psql(
        f"DELETE FROM messages WHERE channel_id = '{w.edits_channel_id}' AND created_at = timestamptz '2020-01-01' OR (channel_id = '{w.edits_channel_id}' AND content LIKE 'page %')"
    )

    mine = seed_message(w, w.me_member)
    status, body = call(
        "PATCH", f"/messages/{mine}", {"content": "edited"}, token=w.me_member["token"]
    )
    check(
        "an author can edit their message",
        status == 200 and (body or {}).get("content") == "edited" and (body or {}).get("edited_at"),
        f"{status} {body}",
    )
    row = in_history(w, mine, w.me_owner)
    check(
        "the edit is in history, marked",
        (row or {}).get("content") == "edited" and (row or {}).get("edited_at"),
        str(row),
    )
    status, body = call("PATCH", f"/messages/{mine}", {"content": "x"}, token=w.me_owner["token"])
    check(
        "not even the owner can edit someone else's words (403)", status == 403, f"{status} {body}"
    )
    status, body = call("PATCH", f"/messages/{mine}", {"content": "x"}, token=w.me_out["token"])
    check("a non-member cannot edit (404)", status == 404, f"{status} {body}")
    status, body = call("DELETE", f"/messages/{mine}", token=w.me_out["token"])
    check("a non-member cannot delete (404)", status == 404, f"{status} {body}")
    status, body = call(
        "PATCH", f"/messages/{mine}", {"content": "   "}, token=w.me_member["token"]
    )
    check("a text message cannot be edited empty (400)", status == 400, f"{status} {body}")
    status, body = call(
        "PATCH", f"/messages/{mine}", {"content": "x" * 4001}, token=w.me_member["token"]
    )
    check("an over-long edit is a 422", status == 422, f"{status} {body}")
    status, body = call(
        "PATCH",
        "/messages/00000000-0000-0000-0000-000000000000",
        {"content": "x"},
        token=w.me_member["token"],
    )
    check("an unknown message is a 404", status == 404, f"{status} {body}")

    status, body = call("DELETE", f"/messages/{mine}", token=w.me_member["token"])
    check("an author can delete their message", status == 204, f"{status} {body}")
    check("and it is gone", in_history(w, mine, w.me_owner) is None)
    status, body = call(
        "PATCH", f"/messages/{mine}", {"content": "back"}, token=w.me_member["token"]
    )
    check("a deleted message cannot be edited (404)", status == 404, f"{status} {body}")
    status, body = call("DELETE", f"/messages/{mine}", token=w.me_member["token"])
    check("or deleted again (404)", status == 404, f"{status} {body}")

    theirs = seed_message(w, w.me_member)
    other_member = register("me_other")
    join(other_member, w.edits_guild_id, w.me_owner)
    status, body = call("DELETE", f"/messages/{theirs}", token=other_member["token"])
    check("a member cannot delete another's message (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/messages/{theirs}", token=w.me_mod["token"])
    check("a moderator can delete a member's message", status == 204, f"{status} {body}")

    peer = seed_message(w, w.me_mod2)
    status, body = call("DELETE", f"/messages/{peer}", token=w.me_mod["token"])
    check("a moderator cannot delete a peer's (403)", status == 403, f"{status} {body}")
    above = seed_message(w, w.me_admin)
    status, body = call("DELETE", f"/messages/{above}", token=w.me_mod["token"])
    check("a moderator cannot delete an admin's (403)", status == 403, f"{status} {body}")
    owners = seed_message(w, w.me_owner)
    status, body = call("DELETE", f"/messages/{owners}", token=w.me_admin["token"])
    check("an admin cannot delete the owner's (403)", status == 403, f"{status} {body}")
    status, body = call("DELETE", f"/messages/{above}", token=w.me_owner["token"])
    check("the owner can delete an admin's", status == 204, f"{status} {body}")

    gone_author = seed_message(w, other_member)
    call("DELETE", f"/guilds/{w.edits_guild_id}/members/me", token=other_member["token"])
    status, body = call("DELETE", f"/messages/{gone_author}", token=w.me_mod["token"])
    check("a moderator can tidy up after someone who left", status == 204, f"{status} {body}")

    dm_message = seed_message(w, w.alice, channel=w.dm_channel_id)
    status, body = call("DELETE", f"/messages/{dm_message}", token=w.bob["token"])
    check("in a DM, the other person cannot delete it (403)", status == 403, f"{status} {body}")
    status, body = call("PATCH", f"/messages/{dm_message}", {"content": "x"}, token=w.bob["token"])
    check("or edit it (403)", status == 403, f"{status} {body}")


def changes(w, reader, after, limit=100, channel=None):
    return call(
        "GET",
        f"/channels/{channel or w.edits_channel_id}/changes?after={after}&limit={limit}",
        token=reader["token"],
    )


def change_feed(w):
    print("== message change feed ==")
    # A cursor past the end is one this channel never gave out, so the answer is
    # "load it again", and its cursor is the channel's newest number
    status, body = changes(w, w.me_member, 10**12)
    head = (body or {}).get("cursor")
    check(
        "a cursor ahead of the channel is told to reload, with the head",
        status == 200
        and body.get("reload") is True
        and isinstance(head, int)
        and body["changes"] == [],
        f"{status} {body}",
    )
    kept = seed_message(w, w.me_member, "kept")
    dropped = seed_message(w, w.me_member, "dropped")
    call("PATCH", f"/messages/{kept}", {"content": "kept, edited"}, token=w.me_member["token"])
    call("DELETE", f"/messages/{dropped}", token=w.me_member["token"])
    status, body = changes(w, w.me_owner, head)
    feed = (body or {}).get("changes", [])
    check(
        "the feed lists each changed message once, at its latest change, in order",
        status == 200
        and [m["id"] for m in feed] == [kept, dropped]
        and [m["change_seq"] for m in feed] == [head + 3, head + 4]
        and [m["seq"] for m in feed] == [head + 1, head + 2]
        and body.get("cursor") == head + 4
        and body.get("has_more") is False
        and body.get("reload") is False,
        f"{status} {body}",
    )
    check(
        "an edit carries its text, a delete is a tombstone with none",
        feed[:1]
        and feed[0]["content"] == "kept, edited"
        and feed[0]["deleted_at"] is None
        and len(feed) == 2
        and feed[1]["content"] == ""
        and feed[1]["deleted_at"]
        and feed[1]["attachments"] == [],
        str(feed),
    )
    status, first = changes(w, w.me_owner, head, limit=1)
    status2, second = changes(w, w.me_owner, (first or {}).get("cursor", 0), limit=1)
    check(
        "a short page continues from its cursor",
        status == 200
        and status2 == 200
        and [m["id"] for m in first["changes"]] == [kept]
        and first["has_more"] is True
        and first["cursor"] == head + 3
        and [m["id"] for m in second["changes"]] == [dropped]
        and second["has_more"] is False,
        f"{first} {second}",
    )
    status, body = changes(w, w.me_owner, head + 4)
    check(
        "nothing after the newest change",
        status == 200 and body["changes"] == [],
        f"{status} {body}",
    )
    history_ids = [m["id"] for m in newest_page(w.me_owner, w.edits_channel_id)]
    check(
        "history shows the edit and not the tombstone",
        kept in history_ids and dropped not in history_ids,
    )
    status, _ = changes(w, w.me_out, 0)
    check("a non-member's feed is 404", status == 404, str(status))
    status, _ = changes(w, w.me_member, -1)
    check("a negative cursor is 422", status == 422, str(status))
    status, _ = call("GET", f"/channels/{w.edits_channel_id}/changes", token=w.me_member["token"])
    check("the cursor is required (422)", status == 422, str(status))


def read_state(person, channel):
    _, rows = call("GET", "/channels/me/read-states", token=person["token"])
    return next((r for r in rows or [] if r["channel_id"] == channel), None)


def read_states(w):
    print("== read state ==")
    rs_reader = register("rs_reader")
    join(rs_reader, w.edits_guild_id, w.me_owner)
    state = read_state(rs_reader, w.edits_channel_id)
    check(
        "a new member starts with nothing unread",
        state is not None and state["unread_count"] == 0,
        str(state),
    )
    check(
        "a new member has read up to the channel's newest change",
        state is not None and state["last_read_seq"] >= state["last_message_seq"],
        str(state),
    )
    first_unread = seed_message(w, w.me_member, "one")
    seed_message(w, w.me_member, "two")
    seed_message(w, rs_reader, "mine")
    state = read_state(rs_reader, w.edits_channel_id)
    check(
        "other people's messages are unread, your own are not",
        (state or {}).get("unread_count") == 2,
        str(state),
    )
    check(
        "last activity includes your own message",
        bool((state or {}).get("last_message_at")),
        str(state),
    )
    check(
        "a read state carries no time-based position",
        state is not None and "last_read_at" not in state,
        str(state),
    )
    one_seq = in_history(w, first_unread, rs_reader)["seq"]
    status, body = call(
        "POST", f"/channels/{w.edits_channel_id}/read", {"seq": one_seq}, token=rs_reader["token"]
    )
    check(
        "reading up to a message leaves the ones after it unread",
        status == 200
        and (body or {}).get("last_read_seq") == one_seq
        and (body or {}).get("unread_count") == 1,
        f"{status} {body}",
    )
    status, body = call(
        "POST", f"/channels/{w.edits_channel_id}/read", {"seq": 0}, token=rs_reader["token"]
    )
    check(
        "reading up to an older number moves nothing back",
        status == 200 and (body or {}).get("last_read_seq") == one_seq,
        f"{status} {body}",
    )
    status, body = call(
        "POST", f"/channels/{w.edits_channel_id}/read", {"seq": -1}, token=rs_reader["token"]
    )
    check("a negative number is a 422", status == 422, str(status))
    status, body = call("POST", f"/channels/{w.edits_channel_id}/read", token=rs_reader["token"])
    check(
        "reading now clears the count",
        status == 200
        and (body or {}).get("unread_count") == 0
        and (read_state(rs_reader, w.edits_channel_id) or {}).get("unread_count") == 0,
        f"{status} {body}",
    )
    state = read_state(rs_reader, w.edits_channel_id)
    status, body = call(
        "POST",
        f"/channels/{w.edits_channel_id}/read",
        {"seq": state["last_read_seq"] + 1000},
        token=rs_reader["token"],
    )
    seed_message(w, w.me_member, "after the cap")
    check(
        "a number past the channel's counter is capped, so the next message is unread",
        status == 200
        and (body or {}).get("last_read_seq") == state["last_read_seq"]
        and (read_state(rs_reader, w.edits_channel_id) or {}).get("unread_count") == 1,
        f"{status} {body} {read_state(rs_reader, w.edits_channel_id)}",
    )
    status, _ = call(
        "POST", f"/channels/{w.edits_channel_id}/read", token=register("rs_out")["token"]
    )
    check("a non-member cannot mark a channel read", status == 404, str(status))
    status, _ = call("POST", "/channels/not-a-uuid/read", token=rs_reader["token"])
    check("a malformed channel id is a 422", status == 422, str(status))
