# Architecture

How the system works and why. The rules for editing each area are in [`.claude/rules/`](../.claude/rules).

## Map of the repository

```
frontend/src/        One folder per feature: auth, friends, guild, messages, voice, media, profile, demo, tour, landing
  shared/            Design system, HTTP client, and the state several features use
  realtime/          The websocket and the event bus
  generated/         Types written from the API contract. Never edited by hand
backend/
  rest_api/          HTTP: accounts, friends, servers, channels, history, uploads, call tokens. Owns the migrations
    src/worker.py    The `worker` service: sends saved events, runs the regular jobs. Same image as rest_api
  ws_gateway/        Websockets: takes messages in, saves them, delivers events
  libs/              Shared by all three: models, permissions, event format, Redis keys, rate limits
  tests/             End to end, load tests, and tests of the scripts in the root
blog/                Builds /blog from posts kept elsewhere
contract/            The API's description, generated from rest_api
k8s/, aws/           Kubernetes files, and an AWS setup that has not been run. Production is Docker Compose
```

## The path of a change

```
Browser
  HTTP  /api/*  -> Caddy -> rest_api    -> Postgres: the change and its event, in one transaction
  WS    /ws     -> Caddy -> ws_gateway  -> Postgres: the message and its event, in one transaction

worker       reads saved events in order  -> Redis PUBLISH  u:{user} or ch:{channel}
ws_gateway   subscribed for the people connected to it -> their browsers
```

**An event is saved with the change it describes** (the outbox pattern). If the change is rolled back, so is the event; if a service dies in
between, the event is still there. The worker is woken by Postgres `NOTIFY`, looks again every second in case one was missed, and
deletes an event after sending it. So an event may be sent twice, and never zero times. One worker sends at a time, held by an advisory lock, which
keeps the order. `session_revoked` is the one exception: it is published directly, after the list of ended sessions is written.

**Redis publish/subscribe keeps nothing**, so every loss has to be noticed:

- A new socket gets its first data only after Redis confirmed the subscriptions.
- A gateway that loses Redis knows it, and closes the sockets that may have missed something. Their browsers reconnect and ask for what they missed.
- A gateway too slow to read is cut off by Redis, which is the same case.
- Any number of gateways can run. Someone connected to two of them gets every event on both.

**Every message and every change to one has a number in its channel.** A browser that sees 7 after 5 knows 6 is missing and asks for it. After a
reconnect it says which number it has per channel and gets the rest. That is what makes a lost connection harmless, and why the live path can be simple.

## What a browser gets

1. **`READY`**, the first frame on every socket: channels, read positions, friends, servers, invites and who is in which call. The page does not
   have to ask for each list. The socket is registered first and its events held back until `READY` has gone, or old data could overwrite new.
2. **Events**, each with `target_type` and `target_id`: `message`, `message_update`, `call` and `voice_state` go to a channel; `notification` and
   `friend_request` to a user.
3. **`resumed`**, the answer to a reconnecting browser.

`Event.metadata` can say `channels_changed`: the person's channels are not what they were, so the gateway and the browser read them again. Without it,
someone who joins a server would get nothing from it until they reconnect.

The person who made a change gets the event too, for their other tabs. So every handler can safely run twice.

## State in the browser

- **Lists where the newest wins** (friends, servers, members, channels) live in TanStack Query. An event makes them read again.
- **Messages and unread counts** are kept exact, by number, in Zustand stores.
- Access is always decided by the server. The browser is told what it may do (`my_permissions`) and holds no copy of the rules.

## Calls

Sound and video go straight from the browser to LiveKit, never through our services. We hand out the token that lets someone in, and learn who is in a room
from LiveKit's webhook. See [`.claude/rules/voice.md`](../.claude/rules/voice.md).

## Redis keys

`backend/libs/libs/rediskeys.py`: a person's channels (cached for two minutes), who is in each call, ended sessions, and rate limits. None of it is the only
copy of something that matters.

## Decisions, and what was not chosen

| Decision | Instead of | Why |
|---|---|---|
| Outbox in Postgres | Publishing after the commit | A crash between the two loses the event |
| Redis publish/subscribe, repaired by numbers | Redis Streams with a consumer and gRPC, which this replaced | Two services fewer and 13% less CPU per delivery |
| Redis | Kafka or NATS | One small server. The numbers already give what a durable log would |
| LiveKit | Browsers connected to each other | That never worked across real networks |
| Docker Compose in production | Kubernetes | It is one server. The Kubernetes files are for load tests with many copies |
