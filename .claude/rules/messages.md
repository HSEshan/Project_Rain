---
paths:
  - "backend/rest_api/src/message/**"
  - "backend/rest_api/src/channel/**"
  - "backend/ws_gateway/src/message/**"
  - "frontend/src/messages/**"
  - "frontend/src/shared/messageStore*"
  - "frontend/src/shared/readStore*"
  - "frontend/src/shared/channelQueries*"
---

# Messages, unread and read state

## Messages

- Written over the websocket only (no REST POST). `build_client_event` rebuilds a
  frame from its id, channel, text and `attachment_ids`; never `Event(**frame)`. Only
  `message` frames (and one `resume`, see `events.md`), only from members (checked per batch against Postgres, a
  refusal is dropped, never failed), at most 4000 characters, 20 per 10s
  (`RATE_LIMITED` back to that socket, and the composer restores text and images
  into the channel it came from).
- **The browser names the message and sends it again** until it sees it come back
  (`shared/unseenMessages.ts`): a socket accepts a frame while the other end is
  closing, and that frame is gone. The gateway drops an id it already has
  (`unsaved`), so sending again is always safe. Never store a client's id
  without that check.
- Edit is the author's alone; delete is the author's, or `MANAGE_MESSAGES` over
  someone you outrank in a guild. Both are REST and publish `MESSAGE_UPDATE`
  (never `message`, which means "append"). Deleting a message deletes its images
  at once.
- Sequence numbers, tombstones and the change feed: see
  `.claude/rules/database.md`. History
  is keyset-paged on `seq` behind an opaque cursor; `/changes` reports edits and
  deletes after a number; pages carry `head`.
- **Client** (`shared/messageStore.ts`): a per-channel `cursor` of applied
  changes, starting at a page's `head`. A live event at or below it is a copy; the
  next number is applied; past a gap it is applied and `/changes?after=cursor`
  fills in. Reconnect catches up the same way, from the gateway's `resumed`
  frame (`resumeChannels`), and over REST for any channel it leaves out. `reload`, or more than 200 changes,
  starts the channel over. Per message: a lower `change_seq` never overwrites, a
  message deleted this session never returns. `older[channelId]` is the cursor
  for the page before the oldest held; **anything counting over held messages
  asks `holdsAfter` first**, because a tab may hold only the newest page.
- The message list has `overflow-anchor: none`, and that is load-bearing:
  `MessageView` holds the reading position itself when an older page lands above,
  and Chrome's own anchoring would move it a second time. Test from part way
  down, not from `scrollTop = 0`. Anything drawn above the messages while
  loading takes no height, for the same reason (the spinner did, 40 px).
- The store holds everything read; the screen draws the newest 50 and 50 more
  each time the reader nears the top (`useShownMessages`). Unread, read marking
  and `holdsAfter` use the store's messages, never the drawn ones.

## Unread and read state

- `ChannelMember.last_read_seq`: every message numbered at or below it is read.
  **Build memberships with `ChannelMember.joining`**; the column has no default,
  so anything else fails its insert. Only moves forward (`greatest`), capped at
  the channel's counter. Unread counts other people's visible messages after it
  (not `last_seq - last_read_seq`: edits take numbers too).
- The client marks read up to the newest message shown (`{seq}`), first mark at
  once, later ones coalesced over 1.5s. Sending is reading, locally. A hidden tab
  does not read; coming back to it does.
- `readStore` keeps `newestSeq` per channel, so a duplicate or a message the
  server already counted changes nothing. A message in the channel on screen
  moves the position **only through `markRead`**: moving it first made
  `markRead` find it read and never tell the server.
- **An empty list is a statement.** Stores carry a status (`messageStore.status`,
  the channel, friends and guild queries (`isPending`, `isLoadingError`, and
  `data` for "known": a failed refresh clears `isSuccess` but keeps `data`)); views show a skeleton, then an error with a retry,
  and the empty copy only once the server answered. `getChannelMessages` and
  `getUserChannels` throw; do not turn them back into `return []`
  (`voiceStore` leaves rooms whose channel vanished, so a 502 would end calls).
