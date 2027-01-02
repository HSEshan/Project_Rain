# Rain

A self-hosted chat platform in the shape of Discord: direct and group messages, servers with roles, text and voice
channels, video calls and screen sharing. It is live, and it runs on one small server.

**Try it: [voice.eshanhs.dev](https://voice.eshanhs.dev)**. "Try the demo" needs no account.

![A server's text channel, with its channels on the left and its members on the right](frontend/public/landing/app-desktop.webp)

## What is interesting about it

- **No message is lost when something breaks.** A change and the event announcing it are saved in one transaction
  (an outbox), every message is numbered, and a browser that was away asks for what came after its last number.
- **It scales sideways.** Any number of websocket gateways can run. Each subscribes in Redis only to the people and
  channels it holds.
- **Voice is a real SFU.** Calls go through a self-hosted [LiveKit](https://livekit.io), with optional noise reduction
  that runs in the browser, for your own microphone or for one noisy person.
- **It is measured.** Load tests with up to 2,000 simulated users, one of them 57 hours long, and gateways killed
  on purpose. The results are below.

## Architecture

```mermaid
flowchart TB
    B[Browser] <-- "/api, /ws" --> C[Caddy]
    B <-- "audio, video" --> L[LiveKit]
    C <--> R[rest_api]
    C <--> G[ws_gateway]
    R -- "change + event" --> P[(Postgres)]
    G -- "message + event" --> P
    P -- "saved events" --> W[worker]
    W -- "publish" --> Q[(Redis)]
    Q -- "subscribe" --> G
```

A message goes from the browser to a gateway, which saves it together with its event. The worker publishes the event,
and every gateway holding a recipient passes it on. Audio and video never touch that path.

| Folder | What it is |
|---|---|
| `frontend/` | React 19, TypeScript, Vite, Zustand, TanStack Query and Tailwind ([README](frontend/README.md)) |
| `backend/rest_api/` | FastAPI: accounts, friends, servers, history, uploads, voice tokens. Owns the database schema |
| `backend/ws_gateway/` | FastAPI websockets: receives messages, saves them and delivers every event |
| `backend/libs/` | Shared by both: database models, event format, permissions, rate limits |
| `backend/tests/` | End-to-end checks against a running stack, and the [load tests](backend/tests/load/README.md) |
| `blog/` | Builds the pages at `/blog` from Markdown posts kept elsewhere ([README](blog/README.md)) |
| `k8s/` | The same images on Kubernetes, with autoscaling ([README](k8s/README.md)) |
| `aws/` | A proof of concept on AWS with Terraform ([README](aws/README.md)) |

The `worker` runs `rest_api`'s code in its own container: it publishes the saved events and does the housekeeping.

## Measured

| What | Result | Where |
|---|---|---|
| 2,000 people, 10,000 deliveries a second | half arrive within 26 ms, 95% within 48 ms, none lost or doubled | Local Kubernetes cluster, 6 gateways |
| 800 people arriving at once | 2 gateways become 6 in about 25 s, nobody dropped | Local Kubernetes cluster |
| A gateway killed while 400 people chat | 0 of 5,854 messages lost | Local Kubernetes cluster |
| A 57-hour load test with 250 simulated users | 3.3 million deliveries, none missing, 2 arrived twice; half within 72 ms, 95% within 101 ms | One small server, over the internet |
| A server reboot during a load test with 194 simulated users | everyone back within 92 s | One small server, over the internet |
| A release during a real voice call | the call went on without a gap | Live server |

The small server has 1 vCPU and 2 GB of memory, shared with another project. Some of what the measurements led to:

| Change | Before | After |
|---|---|---|
| Unread counts read from an index | 68 ms per connect, growing with history | 0.9 ms |
| Every list sent in the first websocket message | 150 people returning wait 7.0 s | 0.23 s |
| More open database connections in the API | 38 requests a second in a burst | 52 |
| Only the newest messages drawn | page blocked for 1.2 s | 0.11 s |

## Run it

You need Docker and Python 3. The frontend talks to `/api` and `/ws` on the
same origin, and Caddy is what provides that origin.

```bash
python generate_env_files.py
```

Writes the gitignored `*.dev.env` files, including one `SECRET_KEY` shared by
`rest_api` and `ws_gateway` (they must agree or the websocket rejects every
token) and one LiveKit key/secret shared by `rest_api` and the SFU (`rest_api`
mints the join tokens). It prompts on stdin; for a non-interactive run use
`python -c "import generate_env_files as g; g.main()"`.

```bash
cp Caddyfile.dev.example Caddyfile
```

`Caddyfile` itself is gitignored. Use `Caddyfile.dev.example` for local work
(`:8080`, frontend proxied to Vite on `:5173`); `Caddyfile.example` is the
production edge and will not work with `docker-compose.yml`.

```bash
docker compose up --build
```

The app is on <http://localhost:8080>. Eight containers should come up:
postgres, redis, rest_api, worker, ws_gateway, livekit, frontend, edge.

## Tests

```bash
python backend/tests/e2e/smoke.py
```

The end-to-end check against the running stack: accounts, friends, messages, servers, realtime delivery, uploads, and
voice up to LiveKit accepting a connection. It needs only Python and the `docker` CLI, and writes rows to the dev
database.

```bash
docker compose run --rm --no-deps rest_api sh -c "pip install -q aiosqlite; python -m pytest tests -q"
docker compose run --rm --no-deps -w /app ws_gateway python -m unittest discover -s tests
python -m unittest discover -s backend/tests/unit
cd frontend && npm ci && npm run lint && npm test && npm run build
```

Unit tests for each part. Without `aiosqlite` the first one skips its service tests.
[CI](.github/workflows/ci.yml) runs all of it on every pull request and every push to `main`. A push to `main` then builds the images.

## Voice

Guild voice channels connect to a self-hosted LiveKit SFU. `rest_api` is the
gatekeeper - it mints a join token only for a member of a `guild_voice`
channel - and the LiveKit room name is the channel id.

To try it with two people, invite someone with "+ Invite people" in a guild's
channel bar; the invitation appears for them on `/guild`. Two browser windows
on one machine need **separate sessions** (a second browser, or a private
window) - the login token is a cookie, and LiveKit allows one connection per
identity per room, so two windows signed in as the same user would evict each
other.

Signalling is proxied at `/livekit` so the browser needs no second host, but
**media is UDP straight to port 7882** and cannot go through Caddy. In
production that port has to be open, or voice connects and then nobody can hear
anyone. `livekit.dev.yaml` is the development config; copy
`livekit.example.yaml` to `livekit.yaml` for production, where ICE has to
advertise a real external address rather than the dev config's loopback.

Who is in a voice channel comes from LiveKit, through signed webhooks to
`POST /voice/webhook` - the browser never reports its own presence, because one
that refreshes or crashes would never get to say it left. `webhook.urls` must
therefore be set in the LiveKit config, or the participant lists stay empty.

Keep `livekit-client` in `frontend/package.json` in step with the server image
in the compose files: a client newer than the server wastes a failed request on
every join.

## Database schema

Alembic owns the schema. `rest_api` runs `upgrade head` during startup and is
the only service that migrates; `ws_gateway` waits for it to become healthy.

```bash
docker compose exec rest_api alembic revision --autogenerate -m "what changed"
docker compose exec rest_api alembic current
```

Autogenerate compares `libs.db` against the connected database, so a new model
must be imported in `libs/libs/db/models/__init__.py` or it will be invisible.

A database created before Alembic existed (by the old `create_all` path) is
detected at startup, stamped with the initial revision, and then upgraded
normally - no manual step.

## Configuration

Env files are generated, never committed:

```bash
python generate_env_files.py
```

Several settings have to agree across files that no single service can see both
halves of. `check_config.py` compares them:

```bash
python check_config.py
```

It checks the JWT `SECRET_KEY` that rest_api signs with and ws_gateway
verifies, the Postgres credentials, the LiveKit API key pair and webhook key,
and the Redis coordinates. Values are compared, never printed, so the output is
safe to paste into an issue. It picks `*.env` when they exist and `*.dev.env`
otherwise; `--dev` and `--prod` force the choice. Stdlib only, so it runs on the
VPS with nothing installed.

### Sessions

Signing in returns two credentials. The **access token** is a JWT in an
`httpOnly` cookie, so no script on the page can read it; it lasts
`ACCESS_TOKEN_MINUTES` (60). The websocket authenticates with the same cookie,
accepted only from an origin in `CORS_ALLOWED_ORIGINS`, because a browser lets
any site open a socket and may attach the cookie. The **refresh token** is opaque, lives in an
`httpOnly` cookie scoped to `/api/auth`, and is exchanged at `POST /auth/refresh`
for a new access token. Each exchange rotates it: the presented token is
revoked and its successor is issued into the same family, so a token presented
twice means two parties hold one session and the whole family is revoked.

| Setting | Default | What it means |
|---------|---------|----------------|
| `ACCESS_TOKEN_MINUTES` | 60 | How long an access token works without a renewal. Signing out ends it at once: ended sessions are on a list in Redis that every request is checked against. While Redis is down, that check is skipped |
| `REFRESH_TOKEN_DAYS` | 30 | How long a sign-in lasts in total. A rotated token inherits its predecessor's expiry, so this is an absolute lifetime, not an idle timeout |
| `REFRESH_REUSE_GRACE_SECONDS` | 15 | A token replayed this soon after being spent is treated as a duplicate request (two tabs, a retry) rather than as theft |

A third cookie, `rain_session`, is readable and holds nothing but `1`. It tells
the client that a session exists at all, which it cannot otherwise know because
the refresh cookie is `httpOnly`; without it every anonymous visit to the
landing page would send a refresh request and be answered 401.

The refresh cookie is `Secure` in every environment but `development`, which is
served over plain http. `POST /auth/logout` revokes the family server-side.

## Working with AI agents

Much of this was built with coding agents, and the instructions they work from are in the repository.

- [How that works](docs/working-with-agents.md): how a change is made, and the mistakes that became rules
- [`AGENTS.md`](AGENTS.md): what an agent reads first
- [Architecture](docs/architecture.md): how the system works, and why each part was chosen
- [`.claude/`](.claude): a guide for each area of the code, step-by-step skills, a review agent and its permissions

## Backups

```bash
./backup.sh          # nightly via cron on the VPS; --dev for the dev stack
./restore.sh <dump>  # stops the writers, restores, restarts, prints the counts
```

`backup.sh` dumps Postgres, gzips it, refuses to keep a dump that is not valid
gzip or contains no tables, and prunes to the newest 30. `restore.sh` asks you
to type the database name rather than `y`. Set `OFFSITE_CMD` to copy each dump
off the box, which is the part a same-machine backup does not cover; the header
of `backup.sh` shows it and the cron line.

Run the restore against the dev stack before you need it in anger. A backup
nobody has restored is a hope.

## Deployment

CI builds an image of every service for each commit on `main`, and `docker-compose-prod.yml` runs them on the server.
Caddy is an internal router on `127.0.0.1:8081` (`Caddyfile.example`), behind an Nginx on the host that handles TLS
(`nginx.conf.example`). `python generate_env_files.py --prod` writes the production settings.

LiveKit needs **7882/udp** open (and 7881/tcp as a fallback) on the host firewall and at the provider. No reverse proxy
can carry it, and a closed port shows as "voice connects, then nobody can hear anyone".

Uploaded images live in the `media_data` volume, served by Caddy at `/media`. Back it up alongside the database.
