---
paths:
  - "backend/libs/libs/event/**"
  - "backend/libs/libs/rediskeys.py"
  - "backend/ws_gateway/**"
  - "backend/rest_api/src/worker.py"
  - "backend/rest_api/src/realtime/**"
  - "frontend/src/realtime/EventBus.ts"
  - "frontend/src/realtime/WebsocketProvider.tsx"
  - "frontend/src/realtime/eventType.ts"
  - "frontend/src/shared/resync.ts"
---

# Realtime delivery

The path of an event, the contract and the Redis keys are in `docs/architecture.md`. Read it before changing the pipeline.

- **REST mutations save events** with `outbox.add` in their own transaction (the
  relay, `src/realtime/relay.py` in `worker`, sends them in id order), **to the actor too**, so their other tabs catch up. The
  tab that made the change still applies the response at once; the event is a
  second copy and must change nothing there. So **every handler is idempotent**
  (a refetch, or an apply keyed by id or number), and the actor's copy uses an
  action that reads right from their side: `friends_changed`, never
  `friend_request_accepted` to the accepter. A new mutation publishes to
  everyone affected, the actor included, and pins it in `test_actor_delivery.py`
  and `realtime_probe.py`. Exceptions: bio edits publish nothing (cards refetch
  on open); a guild invite reaches only the invitee (no outgoing list exists).
- A user may hold many sockets (`WebsocketManager.clients`: user to set). Only
  the last socket to close leaves the user's topics, and changes to what one user
  receives are serialised (`WebsocketManager._locks`).
- **The bus keeps nothing, so every loss must be noticed.** `FanoutBus` has zero
  retries (redis-py would reconnect without telling anyone), and `_start_over`
  runs the moment a connection is lost: topics confirmed by the dead one must not
  count for a socket that connects meanwhile.
- **Join and leave topics beside the mapping change, with no await in between**
  (`_join_topics`, `_leave_topics`). Then they always match who is here.
- The bus's reader never handles events: a handler may wait for a subscription,
  whose confirmation only the reader can read. `delivery_loop` handles them.
- `delivery_available` means the bus and the delivery loop are running. If either
  ends, the gateway stops itself (`watch_delivery`) and Docker restarts it.
- **The batch accumulator is swapped, never cleared after an await.**
  `enqueue_event` is bounded (`MAX_PENDING_EVENTS`) and waits, then raises; it
  never drops, because the event is not yet persisted.
- A batch whose commit fails sends nothing: the outbox rows commit with the messages. One bad row costs one message:
  `_insert_isolated` retries each event in its own savepoint.
- Channel creation must publish `channels_changed` to the new members, or a
  socket that predates the channel drops its first message.
- **`READY` is the first frame on every socket** (`ws_gateway/src/websocket/snapshot.py`): channels, read states, DM
  participants, call rosters, and `lists` (friends, requests, guilds, guild invites). The socket is registered first and its events
  are held until `READY` has gone, or an older snapshot would overwrite them.
  The queries are shared with rest_api (`libs.db.conversations`, `libs.db.people_guilds`); change them
  there. `snapshot: null` (error or 2 s timeout) sends the client to REST.
  On the client, stores fill from `onSnapshot` (`shared/snapshot.ts`), and
  their `onResync` handler returns early when told a snapshot was applied.
  A read asked for before a snapshot must not undo it: use `setFromSnapshot`
  (`shared/queryClient.ts`), which also cancels the running read. A list in the
  snapshot reads through `fromSnapshot`, so a page load waits for it.
  Anything reading a socket's first frame has to expect `READY`.
- **`asyncio.timeout` does not bound a database call.** The cancelled query
  still waits for its connection to close, over 25 s with Postgres paused. To
  answer on time, run it as a task and stop waiting for it: `read_in_time`
  (`ws_gateway/src/database/bounded.py`).
- **`resume` / `resumed`** (`websocket/resume.py`): the only client
  frame besides `message`, accepted once per socket. Keep the answer small: a
  socket that cannot take a frame in 2 s is closed, so a large answer on a slow
  link would reconnect and fail for ever.
- **Resync on reconnect** (`shared/resync.ts`): stores subscribe at module scope
  and refetch idempotently. Only for state with no change number. The socket retries forever with jittered backoff.

## Traps, each of which has bitten

- **Changes to what one user receives are serialized** (`WebsocketManager._locks`). A reload is a disconnect and a connect at once, and a kick can land during a connect: without the lock an older membership is applied over a newer one.
- **A user can hold several sockets at once** (reconnect, dev hot reload, second tab). `WebsocketManager.clients` is `user_id -> set[WebSocket]`. Anything that removes client state must remove *that* socket and only leave the topics when the set empties, or one closing tab silences a live client.
- **Do not spell a topic by hand.** Use `user_topic`, `channel_topic` and `topic_of` in `libs.event.bus`.
- **Anything that creates a channel must publish `channels_changed` to its new members**, or the first message there is persisted and dropped on the way out.
- **People connect through a line** (`_let_in`, `ws_gateway/src/api/routes.py`): four at a time, waiting before
  `accept`. Work added to a connect holds up everyone behind it; measure with `connect_wave.py`.
