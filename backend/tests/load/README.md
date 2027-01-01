# Load test: concurrent chat users

Nine files:

| File | Runs on | Does |
|---|---|---|
| `seed.py` | inside the rest_api container | creates `loadtest_*` accounts in rooms (guild + text channel) straight in the database, mints access tokens, and removes it all again |
| `ws_load.py` | any machine with `websockets` | holds N sockets, each sending a timestamped message every `--interval` s; every delivery to every room member is a latency sample |
| `connect_wave.py` | any machine with `websockets` | everyone connects within half a second, as after a gateway restart: how long until each has its `READY` |
| `reconnect_load.py` | inside the cluster, by `k8s/local/gateway_loss.py` | users who reconnect like the web app does, while a gateway is taken away: who misses what |
| `monitor.sh` | the server | host CPU busy, memory, load and per-container CPU/memory every few seconds |
| `cpusnap.sh` | the server | cumulative CPU per container, host Nginx and docker-proxy; diff two snapshots |
| `fanout_bench.py` | any Linux box | server CPU per delivered frame for four ways of fanning one event out |
| `mem_bench.py` | any Linux box | server memory per idle socket, uvicorn + Starlette vs the `websockets` server |
| `limits_bench.py` | inside the ws_gateway or rest_api container | messages/s Postgres saves, and events/s one relay sends, without any sockets |

## Running it against a deployed server

```sh
# on the droplet: back up first, then
BACKUP_DIR=$HOME/backups/project-rain bash ./backup.sh
docker exec -i -w /app project-rain-rest_api-1 python - seed 2000 20 < seed.py
docker exec -i -w /app project-rain-rest_api-1 python - tokens 2000 < seed.py 2>/dev/null > tokens.json  # valid 55 min
nohup sh monitor.sh 5 > monitor.log &

# on the client
python ws_load.py --tokens tokens.json --url wss://voice.eshanhs.dev/ws \
    --users 250 --ramp 25 --hold 90 --interval 30 --out u250.json

# afterwards, on the droplet
# Remove load-test rows, then clear the deleted users' and channels' Redis keys.
docker exec -i -w /app project-rain-rest_api-1 python - cleanup < seed.py
rm tokens.json
```

The accounts have an unusable password hash, so only the minted tokens reach
them. Registration is not used because it is rate limited per address. A user
sending once every 1.5 s or faster hits the websocket limit (20 per 10 s).

To get past host Nginx and measure the application itself, run the client
against `ws://127.0.0.1:PORT/ws` through `ssh -L PORT:127.0.0.1:8081`. One
Windows OpenSSH tunnel carries at most 250 channels, so pass several tunnel
URLs comma-separated in `--url`. Add roughly 60 ms to every latency for the
tunnel.

## In CI

`ws_load.py --check` exits 1 if anyone was refused or dropped, or if a message
sent while everyone was connected did not reach each member of its room exactly
once. CI runs it with 100 users and 50 messages a second against the dev stack
(`ci.yml`, "Light load"). It guards against loss. The limit on the median only
catches a stall: a shared runner's speed is not a measurement.

## Results, 2026-11-28 (droplet: 1 vCPU, 2 GB, no swap; the other project stopped)

Rooms of 20, client on a home connection (~55 ms round trip). Latency is send
to delivery for every room member, measured after the ramp. No message was
lost in any run.

**Concurrent users** (one message per user every 30 s):

| Users | Path | Connected | p50 | p95 | Gateway CPU avg | Host RAM free | Note |
|---|---|---|---|---|---|---|---|
| 100 | public | 100 | 56 ms | 100 ms | 15% | 1150 MB | |
| 250 | public | 250 | 56 ms | 123 ms | 23% | 1070 MB | short spikes while connections were arriving |
| 375 | public | **358** | 57 ms | 94 ms | 27% | 1020 MB | **17 refused: Nginx `worker_connections 768`** |
| 500 | tunnel | 500 | 126 ms | ~200 ms after the first seconds | 36% | 900 MB | |
| 750 | tunnel | 750 | 164 ms | 300 to 450 ms after the first seconds | 36% | 780 MB | load average 3.9: the CPU is full |
| 1000 | tunnel | 976 | **24 s** | 63 s | 50% | 645 MB | **gateway `Too many open files` (container limit 1024)**, 24 refused, 7 dropped |

**Message throughput** (300 users, public path):

| Messages/s | Deliveries/s | `BATCH_INTERVAL_MS=1` (prod) p50 / p95 | `=25` p50 / p95 |
|---|---|---|---|
| 30 | 600 | 72 ms / 217 ms | |
| 50 | 1000 | 95 ms / 769 ms | 117 ms / (cold start after restart) |
| 100 | 2000 | **5.7 s / 12.5 s** | **437 ms / 1.0 s** |

**Delivery path, 2026-12-25** (dev machine, 300 users in rooms of 20, 100 messages/s, two runs
each; comparable with each other, not with the table above):

| Path | Server CPU per delivery | p50 | p95 |
|---|---|---|---|
| Redis Streams, `event_consumer`, gRPC | 591 and 556 us | 13.1 and 15.0 ms | 22.6 and 66.5 ms |
| Redis publish/subscribe (current) | 505 and 489 us | 11.5 and 11.6 ms | 20.0 and 47.7 ms |

About 13% less CPU and one or two milliseconds faster. All of it came from the removed hop; writing
to sockets is still half the cost. Nothing was dropped in any run.

### What limits it, in order

1. **Host Nginx `worker_connections 768`** (1 worker on 1 vCPU). A proxied
   websocket holds two connections, so the whole box takes about 380 sockets,
   shared with the other project. This is today's ceiling.
2. **ws_gateway's open-file limit, 1024.** About 970 sockets. Past it the
   accept loop spins on `EMFILE` and latency collapses for everyone, not just
   the refused connections.
3. **One CPU.** At 750 sockets the load average is about 4 and latency starts to
   climb. Gateway memory is about 0.3 MB per socket, so memory is not the limit.
4. **`BATCH_INTERVAL_MS=1`** turns batching off: one transaction and one
   membership query per message, and about 10% of the CPU spent idle on the
   loop's 1 ms wake-ups. (The first A/B here overstated what 25 ms buys: part
   of it was the gateway's warm-up after each restart. See the tuning section.)

Not measured: voice and video (LiveKit), REST under load, multiple gateways.

## Tuning, 2026-11-28 (second pass)

Same droplet, the other project stopped, rooms of 20. Two changes of method:

- **CPU per delivery is the metric, not latency.** Near saturation one setting
  gave p95 360 ms and then 848 ms on a repeat. `cpusnap.sh` before and after a
  60 s hold, divided by the deliveries in it, is stable to a few percent.
- **The first 20 to 40 s after a gateway restart are left out** (`--warmup`).
  Every fresh gateway shows multi-second latency while 300 sockets register at
  once, whatever the batch setting. That is a real effect (see "connect storm"
  below) but it is not what a batch window changes.

### What each change bought

Gateway CPU per 1000 deliveries at 40 messages/s (800 deliveries/s), each row
on top of the one above:

| Change | Gateway ms | Whole box ms | Where |
|---|---|---|---|
| Original, `BATCH_INTERVAL_MS=1` | 617 | 1130 | prod as it was |
| `BATCH_INTERVAL_MS=5` | 559 | 1018 | `ws_gateway.env`, applied to prod |
| debug logs level-filtered, events serialised once | 536 | 1003 | `libs/logging.py`, `event/dispatcher.py` |
| `--ws-per-message-deflate false` | 477 | 923 | `Dockerfile.prod` CMD |
| uvloop | 446 | 875 | `requirements.txt` |
| `--ws websockets-sansio` | 428 | 854 | not adopted: within noise, and newer |

Message rate, 300 users (public path through Nginx):

| Messages/s | Original, batch 1 p50 / p95 | Original, batch 5 | Tuned stack (all adopted rows) |
|---|---|---|---|
| 75 | 163 ms / 419 ms | 121 ms / 348 ms | |
| 100 | 1.2 s / 4.6 s | 315 ms / 848 ms | 105 ms / 318 ms |
| 125 | | | 133 ms / 346 ms |
| 150 | | | 153 to 159 ms / 360 to 848 ms (saturated, noisy) |
| 190 | | | 228 ms / 842 ms |

Concurrent users, tuned stack plus `nofile` 65536 (tunnels, so no Nginx cap):

| Users | Pace | p50 | p95 | Note |
|---|---|---|---|---|
| 1000 | 1 msg / 30 s | 127 ms | 285 ms | was 24 s p50 and `EMFILE` before |
| 1250 | 1 msg / 30 s | 187 ms | 471 ms | host 96% busy |
| 1450 | 1 msg / 30 s | 397 ms | 8.3 s | saturated |
| 1450 | 1 msg / 2 min | 132 ms | 406 ms | connect p50 2.5 s, p95 13.7 s during the ramp |
| 1000 | idle | | | gateway about 7% CPU over its idle baseline |

Six SSH tunnels cost the droplet about 15% CPU in the concurrency runs, about
what Nginx would cost on the real path.

### Settings that did nothing

- `REDIS_XREAD_COUNT` 25 → 100: no difference at 150 messages/s. Left at 25.
- `BATCH_INTERVAL_MS` 2, 5, 15: indistinguishable at saturation. 5 kills the
  idle polling cost and adds at most 5 ms.
- `BATCH_SIZE` 100 is never reached at these rates.

### Where the time goes

py-spy (100 Hz, 200 s, original code, 40 messages/s), main thread only:

- **Writing frames, about half.** The socket `send` syscall per delivery is
  21% of all samples alone. Every delivery is also its own asyncio Task
  (`gather` over one `send_json` per socket), and loop overhead is another 20%.
  JSON encoding is under 2%.
- **Batch loop** (membership check, insert, xadd): 10%. **Ingest**: 6%.
  **Connects**: 4%, plus asyncpg SCRAM handshakes (2%) from the pool opening
  and discarding overflow connections (`pool_size=2`).
- **Per-frame compression**: 4% self in the profile, 11% measured end to end.
- Outside the gateway, at 150 messages/s: Caddy 10%, docker-proxy 8%, host
  Nginx 8%, event_consumer 10%, Postgres 5%, Redis 4%. **The three proxy hops
  together cost about as much as half the gateway.**

### Changes that would move the ceiling further

Written for the delivery path of the time. Since then 2 and 3 are done, and 7 no
longer needs routing: a gateway subscribes to what it holds.

In order of payoff per effort:

1. **Remove docker-proxy from the path.** Every byte between Nginx and Caddy
   goes through Docker's userland proxy (8% at 150 messages/s).
   `"userland-proxy": false` in `/etc/docker/daemon.json` (sudo; affects
   the other project too, needs a Docker restart), or Nginx proxying straight
   to the edge container's address.
2. **Per-socket send queue with one long-lived writer task.** Replaces a Task
   per delivery with a `put_nowait`, and gives a natural place to cut off a
   slow consumer (queue full → close 1013) instead of letting its backlog grow
   in the transport.
3. **Pipeline the Redis writes on connect and in `reassert_routes`**, and move
   the per-connect INFO lines (they print the whole channel list) to DEBUG.
   Today a connect is 2 + one round trip per channel, sequential, and the test
   users had one channel each: a real account with 40 DMs pays 40. This is what
   a deploy's reconnect storm is made of.
4. **Gateway pool**: `pool_size` 2 means every concurrent checkout beyond two
   opens and then discards a Postgres connection (a backend fork plus SCRAM).
   5 to 10 for the gateway.
5. **Event-driven batch loop**: wait on an `asyncio.Event` for the first event,
   then collect for N ms. No idle wake-ups at all and no latency floor.
6. **Drop the Caddy hop in prod** (Nginx routes `/api`, `/ws`, `/livekit`, `/`
   itself). Bigger change to the deploy shape; 10% at 150 messages/s.
7. **More cores.** One gateway per vCPU behind the existing gRPC routing,
   which is what it was built for. The known gap is one user with tabs on two
   gateways (the user route holds one endpoint). On one vCPU it gains nothing.

## Fan-out micro-benchmark and the 10,000 user question (2026-11-29)

### Fan-out methods

`fanout_bench.py`, WSL2 Ubuntu on a desktop CPU, the production library
versions, 500 sockets on loopback, 100,000 deliveries of a 400-byte event,
compression off. Server process CPU per delivery:

| Method | asyncio | uvloop |
|---|---|---|
| Today: `gather` of one Starlette `send_text` per socket (a Task each) | 19.8 us | 18.0 us |
| Sequential `await send_text`, no Tasks | 15.7 us | 13.7 us |
| `websockets.asyncio.server.broadcast()` | 9.9 us | 8.9 us |
| Frame built once, `transport.write` per socket | 7.8 us | 7.1 us |

Idle memory, 2000 sockets (`mem_bench.py`, uvloop): uvicorn + Starlette
**35.6 KB per socket**, the `websockets` asyncio server **13.9 KB**.

A desktop core is two to three times a droplet vCPU, and loopback skips the
Docker bridge, so production costs are higher in absolute terms; the ratios are
the point. Sequential sends are faster but not usable as they are: one slow
client's `drain()` would stall delivery to everyone after it.

### Where a delivered frame goes today

Per recipient, in the gateway: Starlette `send_text` (state check) → exception
middleware wrapper → uvicorn `asgi_send` (awaits the handshake event) →
`websockets.legacy` `send` → `ensure_open` → `write_frame` → a new `Frame`,
serialised → `transport.write` → `drain()` under a lock, all inside a Task made
by `gather`. Then on the box: gateway → docker bridge → Caddy (read, write) →
docker-proxy (read, write) → host Nginx (read, TLS, write) → client. Seven
socket operations and three process wake-ups per delivered frame. On one vCPU
the gateway's `write` also shows the time it spends preempted by the proxies it
just woke, which is why it is 21% of the profile.

`websockets.legacy`, which uvicorn's default websocket protocol is built on, is
deprecated upstream since websockets 14.0.

### Memory per connected user, production, 1000 idle sockets

Gateway ~86 KB, **Caddy ~170 KB** (Go holds a 32 KB copy buffer each way plus
goroutine stacks for the life of a proxied websocket), docker-proxy ~27 KB,
plus kernel buffers and Nginx: about 0.5 MB per user for the whole box.

### 10,000 concurrent users

Assumed mix, to be argued with: 70% idle tabs, 25% casual (one message every
10 minutes), 5% power (one every 30 s), so ~21 messages/s on average and ~60 at
peak; ~40 online recipients per message on average (DMs 2, guild channels
around 100 online), so ~850 deliveries/s average and ~2,500 at peak; 30
channels per user; keepalive pings every 20 s (uvicorn default).

| | Today's stack | After the changes below |
|---|---|---|
| Memory | ~0.5 MB/user, **~5 GB** | ~0.1 MB/user, ~1 GB, plus ~0.8 GB of other services |
| CPU, deliveries at peak | ~0.3 ms each, ~0.75 core | ~0.08 ms each, ~0.2 core |
| CPU, idle connections | ~0.7 core measured (1 channel each), more with 30 | pings every 60 s, ~0.05 core |
| `reassert_routes` | ~310k sequential Redis calls every 30 s: **longer than its own interval, and it blocks the heartbeat** | pipelined, a few hundred round trips |
| Reconnect after a deploy | 33 sequential round trips per connect, then each client's resync fires ~10 to 15 REST calls: **~150k requests at one rest_api worker** | 2 round trips per connect, reconnects spread over 30 s, one resync request |

So: **yes for 10,000 with realistic pacing, on a dedicated 2 vCPU / 4 GB box,
after the changes; no on the current shared 1 vCPU / 2 GB droplet in any
configuration** (memory alone). Voice is a separate question: LiveKit on the
same vCPU will run out long before chat does.

### Changes, in the order they pay off

1. **Nginx sends `/ws` straight to the gateway.** Caddy keeps `/api`, `/media`,
   `/livekit` and the frontend, which are low volume. Removes Caddy's 10% CPU
   at load and its ~170 KB per socket, the largest single memory item.
2. **docker-proxy off the path** (`"userland-proxy": false`, kernel NAT
   instead). Needs sudo and a Docker restart, which restarts the other project.
3. **Pipeline Redis in `_register` and `reassert_routes`**, and take reassert
   out of the heartbeat loop. Without this, 10,000 users cannot work at all.
4. **Own the socket layer**: the `websockets` asyncio server instead of
   uvicorn + Starlette for `/ws`, frame-once fan-out, and an explicit slow
   consumer rule (write buffer over a limit → close 1013, the client resyncs).
   2.5x cheaper per delivery and per idle socket in the benchmark. The gRPC,
   batch, Postgres and Redis parts do not change.
5. **Reconnect storm**: on shutdown, close with 1012 and have the client wait
   a random 0 to 30 s for that code; one `/sync` request instead of ~12 on
   resync; more than one rest_api worker.
6. **Keepalive 20 s → 60 s.** **`pool_size` 2 → 5 to 10** for the gateway.
   Connect and disconnect log lines that print whole channel lists → DEBUG.
7. **One gateway per core**, which needs the user route to be a set (one user,
   tabs on two gateways), or the broadcast design below.

Not worth it at this size: dropping Docker (container overhead is near zero;
the cost was docker-proxy, which is a setting), replacing Nginx (it terminates
TLS for both projects on the box, and TLS is paid wherever it is terminated),
a compiled edge in Go (10,000 does not need it; 50,000+ per box would).

**Superseded:** gateways now subscribe to their own channels in Redis, and
neither the routing table nor `event_consumer` exists any more. The thinking at
the time: with fewer than about ten
gateways, sending every channel event to every gateway and letting each filter
by its in-memory mapping is cheaper than maintaining
`channel:{id}:grpc_endpoints`. It deletes the per-channel writes on connect,
the reassert loop and dead-gateway pruning, and it fixes one-user-two-gateways
for free. The routing table is the right design at hundreds of gateways; at
two to eight it costs more than it saves.

## The parts that exist only once (2026-12-25, `limits_bench.py`)

The next goal is 50,000 concurrent users: rooms of 20 and one message each per
30 s, so about 1,700 messages/s saved and as many events/s sent. Gateways can be
added; the relay and Postgres cannot. Measured on a 12-thread desktop running
everything in Docker Desktop, with 2,500 rooms and `synchronous_commit` on. That
says whether the design is far off, not what a rented server will do.

**One relay sends about 30,000 events/s**, using most of one core.

**Messages saved per second**, by gateway processes and messages per batch:

| Gateways | Batch | Before | After | Batch p50 / p95 after |
|---|---|---|---|---|
| 1 | 1 | 212 | 204 | 5 / 5 ms |
| 8 | 1 | 1,116 | 1,089 | 7 / 9 ms |
| 1 | 10 | 920 | 1,555 | 6 / 7 ms |
| 8 | 10 | 5,175 | 7,980 | 9 / 14 ms |
| 1 | 50 | 1,025 | 4,388 | 11 / 13 ms |
| 8 | 50 | 3,775 | 8,975 | 40 / 98 ms |

"After" numbers a whole batch with one lock and one `UPDATE`, instead of one
`UPDATE` per channel (`libs/db/sequence.py`). A gateway's batches grow with its
load, so it moves down the table by itself. More gateways with bigger batches
wait longer for each other's channel locks: 8 x 50 is where p95 starts to climb.

## Everyone at once (2026-12-25, `connect_wave.py`)

A restarted gateway gets all of its people back within about half a second. One
gateway with production's command, on the same desktop; each user is in one room.

| Arriving in 0.5 s | Before: last one in, without a snapshot | After: last one in, without a snapshot |
|---|---|---|
| 200 | 2.4 s, 0 | 1.3 s, 0 |
| 500 | 5.3 s, 0 | 2.4 s, 0 |
| 1,000 | 12.2 s, **867** | 4.3 s, 0 |
| 2,000 | 25.3 s, **1,879** | 9.0 s, 0 |

"Before" ran with the development log format, which costs more: with
production's, 800 people took 5.4 s, about 150 a second. After is 190 to 250 a
second. Someone without a snapshot asks rest_api for everything instead, so the
slowest moment also caused the most work.

What changed:

- **Four people are let in at a time, in order of arrival** (`_let_in` in the
  gateway's `router.py`). Served all together they all finished late, and most
  passed the two seconds a snapshot may take. The number hardly matters: 2, 4, 8
  and 16 at once took 3.9 to 4.5 s for 1,000.
- **Postgres connections stay open** (`pool_size` 6, was 2). A wave opened and
  closed the rest, and each login is CPU work in Python: 9% of the profile.
- **The three snapshot queries are built once**, not per person, and the channel
  cache takes fewer Redis calls.

It is now about 4 ms of gateway CPU per person, spread thinly over the framework.
While 1,500 people arrived, 200 others kept chatting at 100 messages/s: p95 went
from 95 to 278 ms, and no message was lost.

50,000 people on 40 gateways is 1,250 each, about 6 s if all of them reconnect
at once. Not measured: people in many channels, or a database across a network.
